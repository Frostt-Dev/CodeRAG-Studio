import asyncio
import os
import sys
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from app.db.database import AsyncSessionLocal
from app.services.github_ingest import github_ingest_service


@pytest.mark.skipif(not os.getenv("RUN_LIVE_TESTS"), reason="Requires RUN_LIVE_TESTS=1, PostgreSQL, and OpenRouter API key")
async def test_user_repo():
    async with AsyncSessionLocal() as session:
        result = await github_ingest_service.ingest_github_repo(session, "https://github.com/rounakkumarsah/Production-RAG-Agent")
        assert result["repo_id"] is not None


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(test_user_repo())
