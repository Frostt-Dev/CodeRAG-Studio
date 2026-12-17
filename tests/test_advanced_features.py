import asyncio
import os
import sys
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from app.services.query_expander import query_expander
from app.services.github_ingest import github_ingest_service


@pytest.mark.skipif(not os.getenv("RUN_LIVE_TESTS"), reason="Requires RUN_LIVE_TESTS=1 and OpenRouter API key")
async def test_query_expansion():
    print("--- 1. Testing Multi-Query Expansion ---")
    question = "How does the AST chunker handle python functions and classes?"
    queries = await query_expander.expand_query(question)
    assert len(queries) >= 2, "Expected at least 2 expanded queries"


def test_github_url_parsing():
    urls = [
        "https://github.com/fastapi/fastapi",
        "https://github.com/psf/requests.git",
        "github.com/pallets/flask"
    ]
    for u in urls:
        owner, repo = github_ingest_service.parse_repo_url(u)
        assert owner and repo


async def main():
    test_github_url_parsing()
    await test_query_expansion()


if __name__ == "__main__":
    asyncio.run(main())
