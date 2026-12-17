import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from app.services.chunker import CodeChunker


def test_python_ast_chunking():
    chunker = CodeChunker()
    code = """
import os

API_PREFIX = "/api"

@staticmethod
def calculate_hash(data: str) -> str:
    \"\"\"Calculate sha256 hash.\"\"\"
    return "hash123"

class AuthService:
    \"\"\"Handles authentication.\"\"\"
    def __init__(self, secret: str):
        self.secret = secret

    def verify(self, token: str) -> bool:
        return token == self.secret

service = AuthService("dev")
"""
    chunks = chunker.chunk_file("test_auth.py", code)
    assert len(chunks) >= 3

    # Check module-level code is preserved
    module_chunks = [c for c in chunks if c.symbol_type == "module_block"]
    assert any("API_PREFIX" in c.content for c in module_chunks)
    assert any("service = AuthService" in c.content for c in module_chunks)

    # Check function chunk includes decorator
    func_chunk = next((c for c in chunks if c.symbol_name == "calculate_hash"), None)
    assert func_chunk is not None
    assert func_chunk.symbol_type == "function"
    assert "@staticmethod" in func_chunk.content
    assert "calculate_hash" in func_chunk.content

    # Check class chunk
    class_chunk = next((c for c in chunks if "AuthService" in (c.symbol_name or "")), None)
    assert class_chunk is not None


def test_markdown_chunking():
    chunker = CodeChunker()
    md = """
# Overview
This is the system overview.

## Architecture
The system uses pgvector and GIN FTS.

### Database
PostgreSQL 16 with pgvector extension.
"""
    chunks = chunker.chunk_file("docs/architecture.md", md)
    assert len(chunks) == 3
    assert chunks[0].symbol_name == "Overview"
    assert chunks[1].symbol_name == "Architecture"
    assert chunks[2].symbol_name == "Database"


def test_sliding_window_fallback_for_typescript():
    chunker = CodeChunker(max_chunk_lines=10, overlap_lines=2)
    lines = [f"export const line{i} = {i};" for i in range(1, 26)]
    chunks = chunker.chunk_file("src/constants.ts", "\n".join(lines))
    assert len(chunks) >= 3
    assert all(c.language == "typescript" for c in chunks)
    assert all(c.symbol_type == "code_block" for c in chunks)
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 10
    assert chunks[1].start_line == 9  # 10 - 2 overlap + 1
