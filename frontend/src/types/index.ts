export interface Repository {
  id: number;
  name: string;
  path: string;
  file_count: number;
  chunk_count: number;
  indexed_at: string;
}

export interface FileItem {
  file_path: string;
  language?: string;
  chunk_count: number;
  lines?: string;
}

export interface CodeChunk {
  id?: number;
  file_path: string;
  language?: string;
  start_line: number;
  end_line: number;
  content: string;
  symbol_name?: string;
  symbol_type?: string;
  score?: number;
  match_percent?: number;
  dense_rank?: number | null;
  bm25_rank?: number | null;
  citation?: string;
}

export interface HealthStatus {
  status: string;
  database: string;
  db_latency_ms?: number | null;
  pgvector: string;
  provider: string;
  chat_model?: string;
  openrouter_configured?: boolean;
}

export interface SystemStats {
  total_repositories: number;
  total_chunks: number;
  provider?: string;
  database: string;
  vector_extension?: string;
  vector_dimensions?: number;
  embedding_dimension?: number;
  hybrid_search?: string;
  chat_model: string;
  embedding_model: string;
}

export interface ChatMessage {
  id: string;
  sender: 'user' | 'assistant';
  text: string;
  retrievalEvent?: {
    count: number;
    retrieval_latency_ms: number;
    expanded_queries?: string[];
    chunks: CodeChunk[];
  };
}
