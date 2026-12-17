import re
from typing import List, Dict, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from rank_bm25 import BM25Okapi
from app.services.embedder import embedder_service
from app.core.config import settings


def tokenize_code(text_input: str) -> List[str]:
    """Tokenize source code and queries across punctuation, snake_case, and camelCase."""
    raw_tokens = re.findall(r"[A-Za-z0-9_]+", text_input)
    tokens: List[str] = []
    for tok in raw_tokens:
        lower = tok.lower()
        tokens.append(lower)
        # Also emit split camelCase / snake_case sub-tokens for better identifier matching
        sub_parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\d|\b)|\d+", tok)
        if len(sub_parts) > 1:
            for part in sub_parts:
                p_low = part.lower()
                if p_low != lower:
                    tokens.append(p_low)
    return tokens


def build_fts_tsquery(query: str) -> str:
    """Build an OR-joined PostgreSQL simple tsquery from alphanumeric code terms."""
    terms = re.findall(r"[A-Za-z0-9_]+", query.lower())
    unique_terms = list(dict.fromkeys(t for t in terms if len(t) >= 2))
    if not unique_terms:
        unique_terms = list(dict.fromkeys(terms))
    return " | ".join(unique_terms)


class RetrievedChunk:
    def __init__(
        self,
        id: int,
        file_path: str,
        language: str,
        symbol_type: str,
        symbol_name: Optional[str],
        start_line: int,
        end_line: int,
        content: str,
        score: float,
        dense_rank: Optional[int] = None,
        bm25_rank: Optional[int] = None
    ):
        self.id = id
        self.file_path = file_path
        self.language = language
        self.symbol_type = symbol_type
        self.symbol_name = symbol_name
        self.start_line = start_line
        self.end_line = end_line
        self.content = content
        self.score = score
        self.dense_rank = dense_rank
        self.bm25_rank = bm25_rank

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "file_path": self.file_path,
            "language": self.language,
            "symbol_type": self.symbol_type,
            "symbol_name": self.symbol_name,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "content": self.content,
            "score": round(self.score, 4),
            "match_percent": int(min(100, max(0, round(self.score * 100)))),
            "dense_rank": self.dense_rank,
            "bm25_rank": self.bm25_rank,
            "citation": f"[{self.file_path}:L{self.start_line}-L{self.end_line}]"
        }


class HybridRetriever:
    def __init__(self, rrf_k: Optional[int] = None):
        self._rrf_k_override = rrf_k

    @property
    def rrf_k(self) -> int:
        return self._rrf_k_override if self._rrf_k_override is not None else settings.RRF_K

    async def search(
        self,
        db: AsyncSession,
        query: str,
        repo_id: Optional[int] = None,
        top_k: int = 5,
        precomputed_vector: Optional[List[float]] = None,
    ) -> List[RetrievedChunk]:
        # 1. Dense retrieval via pgvector HNSW cosine distance (<=>)
        query_vector = precomputed_vector if precomputed_vector is not None else await embedder_service.get_embedding(query)

        filter_clause = "WHERE repo_id = :repo_id" if repo_id else ""
        dense_sql = text(f"""
            SELECT id, file_path, language, symbol_type, symbol_name,
                   start_line, end_line, content,
                   (embedding <=> :qvec) AS distance
            FROM code_chunks
            {filter_clause}
            ORDER BY distance ASC
            LIMIT :limit
        """)

        dense_params: Dict[str, Any] = {"qvec": str(query_vector), "limit": top_k * 3}
        if repo_id:
            dense_params["repo_id"] = repo_id

        dense_rows = (await db.execute(dense_sql, dense_params)).fetchall()

        # 2. Full-repository lexical retrieval via PostgreSQL GIN FTS index + BM25 reranking
        fts_rows = []
        tsq = build_fts_tsquery(query)
        if tsq:
            fts_where = (
                "WHERE repo_id = :repo_id AND to_tsvector('simple', coalesce(symbol_name, '') || ' ' || file_path || ' ' || content) @@ to_tsquery('simple', :tsq)"
                if repo_id
                else "WHERE to_tsvector('simple', coalesce(symbol_name, '') || ' ' || file_path || ' ' || content) @@ to_tsquery('simple', :tsq)"
            )
            fts_sql = text(f"""
                SELECT id, file_path, language, symbol_type, symbol_name,
                       start_line, end_line, content,
                       ts_rank_cd(
                           to_tsvector('simple', coalesce(symbol_name, '') || ' ' || file_path || ' ' || content),
                           to_tsquery('simple', :tsq)
                       ) AS fts_score
                FROM code_chunks
                {fts_where}
                ORDER BY fts_score DESC
                LIMIT :fts_limit
            """)
            fts_params: Dict[str, Any] = {"tsq": tsq, "fts_limit": max(200, top_k * 30)}
            if repo_id:
                fts_params["repo_id"] = repo_id
            fts_rows = (await db.execute(fts_sql, fts_params)).fetchall()

        dense_rankings: Dict[int, int] = {}
        row_lookup: Dict[int, Any] = {}
        for rank, row in enumerate(dense_rows, start=1):
            dense_rankings[row.id] = rank
            row_lookup[row.id] = row

        for row in fts_rows:
            if row.id not in row_lookup:
                row_lookup[row.id] = row

        # Run code-aware BM25 scoring over the merged dense + GIN-FTS candidate pool
        bm25_rankings: Dict[int, int] = {}
        candidate_rows = list(row_lookup.values())
        query_tokens = tokenize_code(query)

        if candidate_rows and query_tokens:
            corpus_tokens = [
                tokenize_code(f"{r.symbol_name or ''} {r.file_path} {r.content}")
                for r in candidate_rows
            ]
            bm25 = BM25Okapi(corpus_tokens)
            scores = bm25.get_scores(query_tokens)

            ranked_pairs = sorted(
                zip([r.id for r in candidate_rows], scores),
                key=lambda x: x[1],
                reverse=True,
            )
            for rank, (chunk_id, bm25_score) in enumerate(ranked_pairs[: top_k * 3], start=1):
                if bm25_score > 0:
                    bm25_rankings[chunk_id] = rank

        # 3. Reciprocal Rank Fusion (RRF)
        all_ids = set(dense_rankings.keys()) | set(bm25_rankings.keys())
        rrf_scores: Dict[int, float] = {}

        for cid in all_ids:
            score = 0.0
            if cid in dense_rankings:
                score += 1.0 / (self.rrf_k + dense_rankings[cid])
            if cid in bm25_rankings:
                score += 1.0 / (self.rrf_k + bm25_rankings[cid])
            rrf_scores[cid] = score

        sorted_ids = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)[:top_k]

        results: List[RetrievedChunk] = []
        max_possible = 2.0 / (self.rrf_k + 1)

        for cid, score in sorted_ids:
            row = row_lookup.get(cid)
            if row:
                normalized = min(1.0, score / max_possible)
                results.append(RetrievedChunk(
                    id=row.id,
                    file_path=row.file_path,
                    language=row.language,
                    symbol_type=row.symbol_type,
                    symbol_name=row.symbol_name,
                    start_line=row.start_line,
                    end_line=row.end_line,
                    content=row.content,
                    score=normalized,
                    dense_rank=dense_rankings.get(cid),
                    bm25_rank=bm25_rankings.get(cid)
                ))

        return results

    async def search_multi_query(
        self,
        db: AsyncSession,
        query: str,
        repo_id: Optional[int] = None,
        top_k: int = 5
    ) -> tuple[List[RetrievedChunk], List[str]]:
        """Decompose query into multiple angles, batch-embed, search, and fuse rankings via RRF."""
        from app.services.query_expander import query_expander

        expanded_queries = await query_expander.expand_query(query)
        if len(expanded_queries) == 1:
            single_results = await self.search(db, query, repo_id, top_k)
            return single_results, expanded_queries

        # Batch-embed all query variations in a single API call
        query_vectors = await embedder_service.get_embeddings_batch(expanded_queries)

        # Query PostgreSQL sequentially on the single AsyncSession
        query_runs: List[List[RetrievedChunk]] = []
        for q, qvec in zip(expanded_queries, query_vectors):
            run = await self.search(db, q, repo_id, top_k * 2, precomputed_vector=qvec)
            query_runs.append(run)

        fused_scores: Dict[int, float] = {}
        chunk_map: Dict[int, RetrievedChunk] = {}

        for run in query_runs:
            for rank, chunk in enumerate(run, start=1):
                fused_scores[chunk.id] = fused_scores.get(chunk.id, 0.0) + (1.0 / (self.rrf_k + rank))
                if chunk.id not in chunk_map:
                    chunk_map[chunk.id] = chunk
                else:
                    existing = chunk_map[chunk.id]
                    if chunk.dense_rank is not None and (
                        existing.dense_rank is None or chunk.dense_rank < existing.dense_rank
                    ):
                        existing.dense_rank = chunk.dense_rank
                    if chunk.bm25_rank is not None and (
                        existing.bm25_rank is None or chunk.bm25_rank < existing.bm25_rank
                    ):
                        existing.bm25_rank = chunk.bm25_rank

        sorted_items = sorted(fused_scores.items(), key=lambda x: x[1], reverse=True)[:top_k]
        final_chunks: List[RetrievedChunk] = []
        max_possible = len(expanded_queries) * (1.0 / (self.rrf_k + 1))

        for cid, score in sorted_items:
            chunk = chunk_map[cid]
            chunk.score = min(1.0, score / max_possible)
            final_chunks.append(chunk)

        return final_chunks, expanded_queries


retriever_service = HybridRetriever()
