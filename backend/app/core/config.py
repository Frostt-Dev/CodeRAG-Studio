from typing import List, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Database (PostgreSQL + pgvector via Docker)
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/coderag"

    # LLM & Embeddings Provider (OpenRouter)
    LLM_PROVIDER: str = "openrouter"

    # OpenRouter API Configuration
    OPENROUTER_API_KEY: Optional[str] = None
    OPENROUTER_MODEL: str = "nvidia/nemotron-3-ultra-550b-a55b:free"
    OPENROUTER_EMBEDDING_MODEL: str = "text-embedding-3-small"
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    EMBEDDING_DIMENSION: int = 1536

    # Retrieval & Chunking Configuration
    TOP_K: int = 5
    MAX_CHUNK_LINES: int = 50
    OVERLAP_LINES: int = 10
    MAX_CHUNK_CHARS: int = 6000
    RRF_K: int = 60  # Reciprocal Rank Fusion constant

    # Ingestion Safety Limits
    MAX_GITHUB_ZIP_BYTES: int = 50 * 1024 * 1024  # 50 MB RAM cap
    ALLOWED_INGEST_ROOT: Optional[str] = None

    # App & CORS Settings
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8000
    DEBUG: bool = True
    CORS_ORIGINS: List[str] = [
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]

    @property
    def embedding_dimension(self) -> int:
        return self.EMBEDDING_DIMENSION

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )


settings = Settings()
