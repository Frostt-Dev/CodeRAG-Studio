import datetime
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Index, JSON, text
from sqlalchemy.orm import relationship
from pgvector.sqlalchemy import Vector
from app.db.database import Base
from app.core.config import settings


def utc_now_naive() -> datetime.datetime:
    """Return current UTC timestamp without tzinfo to match naive DateTime columns."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


class Repository(Base):
    __tablename__ = "repositories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    path = Column(String(1024), unique=True, nullable=False)
    file_count = Column(Integer, default=0)
    chunk_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=utc_now_naive)
    indexed_at = Column(DateTime, default=utc_now_naive, onupdate=utc_now_naive)

    chunks = relationship("CodeChunk", back_populates="repository", cascade="all, delete-orphan")


class CodeChunk(Base):
    __tablename__ = "code_chunks"

    id = Column(Integer, primary_key=True, index=True)
    repo_id = Column(Integer, ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True)
    file_path = Column(String(1024), nullable=False, index=True)
    language = Column(String(50), nullable=False, index=True)
    symbol_type = Column(String(50), default="code_block")  # function, class, method, module_block, markdown_section, code_block
    symbol_name = Column(String(255), nullable=True)
    start_line = Column(Integer, nullable=False)
    end_line = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    content_hash = Column(String(64), nullable=False, index=True)

    # Vector embedding with configurable dimension (default 1536)
    embedding = Column(Vector(settings.embedding_dimension), nullable=False)

    token_count = Column(Integer, default=0)
    meta_info = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utc_now_naive)

    repository = relationship("Repository", back_populates="chunks")

    __table_args__ = (
        Index("ix_code_chunks_file_lines", "file_path", "start_line", "end_line"),
        Index(
            "ix_code_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_code_chunks_content_fts",
            text("to_tsvector('simple', coalesce(symbol_name, '') || ' ' || file_path || ' ' || content)"),
            postgresql_using="gin",
        ),
    )
