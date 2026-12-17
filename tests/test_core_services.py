import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from app.core.config import settings
from app.services.embedder import EmbedderService
from app.services.ingest import is_ignored_dir, is_supported_filename, validate_local_repo_path
from app.services.llm import LLMService, SYSTEM_PROMPT
from app.services.retriever import HybridRetriever, RetrievedChunk, build_fts_tsquery, tokenize_code


def test_tokenize_code_splits_punctuation_and_casing():
    tokens = tokenize_code("def get_db(): return HybridRetriever.searchMultiQuery()")
    assert "get_db" in tokens
    assert "hybridretriever" in tokens
    assert "searchmultiquery" in tokens
    assert "search" in tokens
    assert "multi" in tokens
    assert "query" in tokens


def test_build_fts_tsquery():
    tsq = build_fts_tsquery("How does get_db() work?")
    assert tsq == "how | does | get_db | work"


def test_ingest_filters_and_path_validation(tmp_path):
    assert is_supported_filename(".env.example") is True
    assert is_supported_filename("Dockerfile") is True
    assert is_supported_filename("main.py") is True
    assert is_supported_filename("logo.png") is False

    assert is_ignored_dir(".github") is False
    assert is_ignored_dir(".git") is True
    assert is_ignored_dir(".venv") is True
    assert is_ignored_dir("node_modules") is True

    valid_dir = validate_local_repo_path(str(tmp_path))
    assert os.path.isdir(valid_dir)

    with pytest.raises(ValueError):
        validate_local_repo_path(os.path.abspath(os.sep))


def test_llm_build_messages_does_not_duplicate_system_prompt():
    svc = LLMService()
    chunk = RetrievedChunk(
        id=1,
        file_path="backend/app/main.py",
        language="python",
        symbol_type="function",
        symbol_name="serve_index",
        start_line=48,
        end_line=52,
        content="async def serve_index():\n    return FileResponse('index.html')",
        score=0.9,
    )
    history = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}]
    messages = svc.build_messages("Explain serve_index", [chunk], history=history)

    assert messages[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert messages[1] == {"role": "user", "content": "Hi"}
    assert messages[2] == {"role": "assistant", "content": "Hello"}
    assert messages[3]["role"] == "user"
    assert SYSTEM_PROMPT not in messages[3]["content"]


def test_dynamic_settings_reflected_by_services():
    orig_model = settings.OPENROUTER_MODEL
    orig_rrf = settings.RRF_K
    try:
        llm = LLMService()
        retriever = HybridRetriever()
        settings.OPENROUTER_MODEL = "custom/test-model"
        settings.RRF_K = 42
        assert llm.model_name == "custom/test-model"
        assert retriever.rrf_k == 42
    finally:
        settings.OPENROUTER_MODEL = orig_model
        settings.RRF_K = orig_rrf


def test_embedder_exponential_backoff():
    orig_key = settings.OPENROUTER_API_KEY
    settings.OPENROUTER_API_KEY = "sk-test-key"
    try:
        embedder = EmbedderService(max_attempts=4, base_backoff_seconds=1.0)
        sleep_calls = []

        async def fake_sleep(delay: float):
            sleep_calls.append(delay)

        fail_resp = MagicMock(status_code=503, text="Service Unavailable")
        ok_resp = MagicMock(
            status_code=200,
            json=lambda: {"data": [{"index": 0, "embedding": [0.1, 0.2]}]},
        )

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=[fail_resp, fail_resp, fail_resp, ok_resp])
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        async def run():
            with patch("app.services.embedder.httpx.AsyncClient", return_value=mock_client), \
                 patch("app.services.embedder.asyncio.sleep", side_effect=fake_sleep):
                return await embedder.get_embeddings_batch(["hello"])

        vectors = asyncio.run(run())
        assert vectors == [[0.1, 0.2]]
        assert sleep_calls == [1.0, 2.0, 4.0]
    finally:
        settings.OPENROUTER_API_KEY = orig_key
