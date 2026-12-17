import asyncio
from typing import List, Dict, Optional, AsyncGenerator
from openai import AsyncOpenAI, APITimeoutError, APIConnectionError, RateLimitError, InternalServerError
from app.core.config import settings
from app.services.retriever import RetrievedChunk

SYSTEM_PROMPT = """You are CodeRAG Studio, an elite developer AI assistant for codebase intelligence and documentation retrieval.
Your task is to answer questions thoroughly and accurately using the provided code snippets.

Guidelines:
1. Answer using the provided context chunks. If information is not in the context, state that clearly.
2. ALWAYS include clickable citations in the format `[filepath:Lstart-Lend]` whenever referencing code, functions, classes, or configuration. Example: `[src/auth/jwt.py:L45-L62]`.
3. Include well-formatted code blocks with syntax highlighting tags (` ```python `, ` ```typescript `, etc.).
4. Be direct, clear, and technically precise.
"""


class LLMService:
    def __init__(self, max_attempts: int = 3, base_backoff_seconds: float = 1.0):
        self.max_attempts = max_attempts
        self.base_backoff_seconds = base_backoff_seconds
        self._client: Optional[AsyncOpenAI] = None
        self._client_key: Optional[str] = None
        self._client_base_url: Optional[str] = None

    @property
    def model_name(self) -> str:
        return settings.OPENROUTER_MODEL

    def _get_client(self) -> AsyncOpenAI:
        api_key = (settings.OPENROUTER_API_KEY or "").strip()
        if not api_key or api_key == "your_openrouter_api_key_here":
            raise RuntimeError("OPENROUTER_API_KEY is not configured.")
        base_url = settings.OPENROUTER_BASE_URL
        if (
            self._client is None
            or self._client_key != api_key
            or self._client_base_url != base_url
        ):
            self._client = AsyncOpenAI(
                api_key=api_key,
                base_url=base_url,
                default_headers={
                    "HTTP-Referer": "http://localhost:8000",
                    "X-Title": "CodeRAG Studio"
                }
            )
            self._client_key = api_key
            self._client_base_url = base_url
        return self._client

    def build_prompt(self, query: str, chunks: List[RetrievedChunk]) -> str:
        context_blocks = []
        for idx, c in enumerate(chunks, 1):
            context_blocks.append(
                f"--- SOURCE CHUNK #{idx}: {c.file_path} (Lines {c.start_line}-{c.end_line}) ---\n"
                f"Language: {c.language} | Symbol: {c.symbol_name or 'block'}\n"
                f"Code:\n```\n{c.content}\n```\n"
            )

        context_str = "\n".join(context_blocks) if context_blocks else "No matching code chunks retrieved."
        return (
            f"=== RETRIEVED CONTEXT CHUNKS ===\n"
            f"{context_str}\n\n"
            f"=== USER QUESTION ===\n"
            f"{query}\n\n"
            f"=== ANSWER (with [file:Lstart-Lend] citations) ==="
        )

    def build_messages(
        self,
        query: str,
        chunks: List[RetrievedChunk],
        history: Optional[List[Dict[str, str]]] = None,
    ) -> List[Dict[str, str]]:
        messages: List[Dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        if history:
            for item in history[-6:]:
                role = item.get("role")
                content = (item.get("content") or "").strip()
                if role in ("user", "assistant") and content:
                    messages.append({"role": role, "content": content[:4000]})
        messages.append({"role": "user", "content": self.build_prompt(query, chunks)})
        return messages

    async def generate_stream(
        self,
        query: str,
        chunks: List[RetrievedChunk],
        history: Optional[List[Dict[str, str]]] = None,
    ) -> AsyncGenerator[str, None]:
        client = self._get_client()
        messages = self.build_messages(query, chunks, history=history)

        stream = None
        last_err: Optional[Exception] = None
        for attempt in range(self.max_attempts):
            try:
                stream = await client.chat.completions.create(
                    model=self.model_name,
                    messages=messages,
                    max_tokens=2048,
                    temperature=0.2,
                    stream=True
                )
                break
            except (APITimeoutError, APIConnectionError, RateLimitError, InternalServerError) as e:
                last_err = e
                if attempt < self.max_attempts - 1:
                    await asyncio.sleep(self.base_backoff_seconds * (2 ** attempt))
            except Exception as e:
                raise RuntimeError(f"LLM request failed: {e}") from e

        if stream is None:
            raise RuntimeError(f"LLM request failed after {self.max_attempts} attempts: {last_err}")

        async for chunk in stream:
            if not chunk.choices:
                continue
            content = chunk.choices[0].delta.content or ""
            if content:
                yield content


llm_service = LLMService()
