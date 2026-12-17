import asyncio
import hashlib
import os
import time
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, func
from app.core.config import settings
from app.db.models import Repository, CodeChunk
from app.services.chunker import CodeChunker
from app.services.embedder import embedder_service

IGNORE_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv",
    "dist", "build", ".gemini", "pgvector_data", "coverage",
    ".idea", ".vscode", "egg-info", ".pytest_cache"
}

ALLOWED_DOT_DIRS = {".github"}

IGNORE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg",
    ".zip", ".tar", ".gz", ".rar", ".7z",
    ".exe", ".dll", ".so", ".dylib", ".bin",
    ".pyc", ".pyo", ".pyd", ".whl",
    ".mp4", ".mp3", ".wav", ".pdf", ".lock"
}

SUPPORTED_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java",
    ".sql", ".md", ".json", ".yaml", ".yml", ".html", ".css",
    ".sh", ".txt", ".toml"
}

SUPPORTED_FILENAMES = {
    ".env.example", "dockerfile", "makefile", "procfile", "gemfile", "rakefile"
}


def hash_content(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def is_ignored_dir(dirname: str) -> bool:
    if dirname in IGNORE_DIRS:
        return True
    if dirname.startswith(".") and dirname not in ALLOWED_DOT_DIRS:
        return True
    return False


def is_supported_filename(filename: str) -> bool:
    lower = filename.lower()
    if lower in SUPPORTED_FILENAMES:
        return True
    ext = os.path.splitext(lower)[1]
    if ext in IGNORE_EXTENSIONS:
        return False
    return ext in SUPPORTED_EXTENSIONS or lower.endswith("file")


def validate_local_repo_path(repo_path: str) -> str:
    """Resolve and validate local repository path against system roots and optional ALLOWED_INGEST_ROOT."""
    real_path = os.path.realpath(os.path.abspath(repo_path))
    if not os.path.exists(real_path) or not os.path.isdir(real_path):
        raise ValueError(f"Directory not found: {repo_path}")

    # Prevent indexing filesystem roots (e.g. "/" or "C:\\")
    drive_or_root = os.path.splitdrive(real_path)[1]
    if drive_or_root in ("", "/", "\\"):
        raise ValueError("Refusing to ingest filesystem root directory.")

    if settings.ALLOWED_INGEST_ROOT:
        allowed_root = os.path.realpath(os.path.abspath(settings.ALLOWED_INGEST_ROOT))
        if os.path.commonpath([allowed_root, real_path]) != allowed_root:
            raise ValueError(f"Repository path must be inside ALLOWED_INGEST_ROOT ({allowed_root}).")

    return real_path


def _scan_local_directory(abs_path: str) -> List[Tuple[str, str, str]]:
    """Read supported non-empty files from disk (runs in worker thread)."""
    collected: List[Tuple[str, str, str]] = []
    for root, dirs, files in os.walk(abs_path):
        dirs[:] = [d for d in dirs if not is_ignored_dir(d)]
        for file in files:
            if not is_supported_filename(file):
                continue
            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, abs_path).replace("\\", "/")
            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except Exception:
                continue
            if content.strip():
                collected.append((rel_path, content, full_path))
    return collected


async def index_file_entries(
    db: AsyncSession,
    chunker: CodeChunker,
    repo_name: str,
    repo_unique_path: str,
    file_entries: List[Tuple[str, str, Dict[str, Any]]],
) -> Dict[str, Any]:
    """
    Shared transactional indexer for local and GitHub repositories:
    - Reuses unchanged files by SHA-256 hash
    - Removes stale chunks for deleted or modified files
    - Generates embeddings before committing so failures roll back cleanly
    """
    res = await db.execute(select(Repository).where(Repository.path == repo_unique_path))
    repo = res.scalar_one_or_none()
    if not repo:
        repo = Repository(name=repo_name, path=repo_unique_path)
        db.add(repo)
        await db.flush()
    else:
        repo.name = repo_name

    # Fetch existing file hashes for this repo in a single query
    existing_rows = (await db.execute(
        select(CodeChunk.file_path, CodeChunk.content_hash)
        .where(CodeChunk.repo_id == repo.id)
        .distinct()
    )).all()
    existing_hashes: Dict[str, str] = {row.file_path: row.content_hash for row in existing_rows}

    seen_paths = set()
    skipped_files = 0
    changed_paths: List[str] = []
    files_to_index = []

    for rel_path, content, meta_template in file_entries:
        seen_paths.add(rel_path)
        content_hash = hash_content(content)

        if existing_hashes.get(rel_path) == content_hash:
            skipped_files += 1
            continue

        if rel_path in existing_hashes:
            changed_paths.append(rel_path)

        raw_chunks = chunker.chunk_file(rel_path, content)
        if raw_chunks:
            files_to_index.append((rel_path, content_hash, meta_template, raw_chunks))

    deleted_paths = [p for p in existing_hashes if p not in seen_paths]
    paths_to_delete = changed_paths + deleted_paths
    if paths_to_delete:
        await db.execute(
            delete(CodeChunk).where(
                CodeChunk.repo_id == repo.id,
                CodeChunk.file_path.in_(paths_to_delete),
            )
        )

    all_raw_chunks = [c for _, _, _, chunks in files_to_index for c in chunks]
    new_chunks_count = len(all_raw_chunks)
    indexed_files = 0

    if all_raw_chunks:
        all_texts = [c.content for c in all_raw_chunks]
        all_embeddings = await embedder_service.get_embeddings_batch(all_texts)

        idx = 0
        for rel_path, content_hash, meta_template, chunks in files_to_index:
            for c in chunks:
                emb = all_embeddings[idx]
                idx += 1
                db.add(CodeChunk(
                    repo_id=repo.id,
                    file_path=c.file_path,
                    language=c.language,
                    symbol_type=c.symbol_type,
                    symbol_name=c.symbol_name,
                    start_line=c.start_line,
                    end_line=c.end_line,
                    content=c.content,
                    content_hash=content_hash,
                    embedding=emb,
                    token_count=c.token_count,
                    meta_info=dict(meta_template),
                ))
            indexed_files += 1

    await db.flush()

    total_chunks = (await db.execute(
        select(func.count(CodeChunk.id)).where(CodeChunk.repo_id == repo.id)
    )).scalar_one()

    repo.file_count = indexed_files + skipped_files
    repo.chunk_count = total_chunks
    await db.commit()

    return {
        "repo_id": repo.id,
        "repo_name": repo.name,
        "repo_path": repo.path,
        "indexed_files": indexed_files,
        "skipped_files": skipped_files,
        "deleted_files": len(deleted_paths),
        "total_files": repo.file_count,
        "new_chunks": new_chunks_count,
        "total_chunks": total_chunks,
    }


class IngestionService:
    def __init__(self):
        self.chunker = CodeChunker()

    async def ingest_repository(
        self,
        db: AsyncSession,
        repo_path: str,
        repo_name: Optional[str] = None
    ) -> Dict[str, Any]:
        start_time = time.time()
        abs_path = validate_local_repo_path(repo_path)
        name = repo_name or os.path.basename(abs_path) or "root_repo"

        scanned = await asyncio.to_thread(_scan_local_directory, abs_path)
        file_entries = [
            (rel_path, content, {"full_path": full_path})
            for rel_path, content, full_path in scanned
        ]

        result = await index_file_entries(
            db=db,
            chunker=self.chunker,
            repo_name=name,
            repo_unique_path=abs_path,
            file_entries=file_entries,
        )
        result["duration_seconds"] = round(time.time() - start_time, 2)
        return result


ingestion_service = IngestionService()
