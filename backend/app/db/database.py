from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import declarative_base
from sqlalchemy import text
from app.core.config import settings

Base = declarative_base()

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False
)


async def init_db():
    """Ensure pgvector extension, tables, HNSW vector index, and GIN FTS index exist."""
    from app.db.models import Repository, CodeChunk  # noqa: F401
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm;"))
        await conn.run_sync(Base.metadata.create_all)
        # Ensure indexes exist even when migrating an already-created table
        await conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_code_chunks_embedding_hnsw
            ON code_chunks USING hnsw (embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64);
        """))
        await conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_code_chunks_content_fts
            ON code_chunks USING gin (
                to_tsvector('simple', coalesce(symbol_name, '') || ' ' || file_path || ' ' || content)
            );
        """))


async def get_db():
    """FastAPI dependency for DB session with automatic rollback on failure."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
