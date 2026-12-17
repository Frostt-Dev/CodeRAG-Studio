import asyncio
from typing import List
import httpx
from app.core.config import settings

RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


class EmbedderService:
    def __init__(self, max_attempts: int = 4, base_backoff_seconds: float = 1.0):
        self.max_attempts = max_attempts
        self.base_backoff_seconds = base_backoff_seconds

    @property
    def dimension(self) -> int:
        return settings.embedding_dimension

    @property
    def model_name(self) -> str:
        return settings.OPENROUTER_EMBEDDING_MODEL

    @property
    def api_key(self) -> str:
        key = (settings.OPENROUTER_API_KEY or "").strip()
        if not key or key == "your_openrouter_api_key_here":
            raise RuntimeError("OPENROUTER_API_KEY is not configured.")
        return key

    @property
    def base_url(self) -> str:
        return settings.OPENROUTER_BASE_URL

    async def get_embedding(self, text: str) -> List[float]:
        results = await self.get_embeddings_batch([text])
        return results[0] if results else [0.0] * self.dimension

    async def get_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []

        cleaned = [t[:8000].strip() or " " for t in texts]
        batch_size = 50
        all_embeddings: List[List[float]] = []

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "http://localhost:8000",
            "X-Title": "CodeRAG Studio",
            "Content-Type": "application/json"
        }

        async with httpx.AsyncClient(timeout=45.0) as client:
            for i in range(0, len(cleaned), batch_size):
                batch = cleaned[i : i + batch_size]
                payload = {
                    "model": self.model_name,
                    "input": batch
                }

                success = False
                last_err = None
                for attempt in range(self.max_attempts):
                    retryable = True
                    try:
                        resp = await client.post(
                            f"{self.base_url}/embeddings",
                            headers=headers,
                            json=payload
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            items = data.get("data", [])
                            items.sort(key=lambda x: x.get("index", 0))
                            batch_vectors = [item["embedding"] for item in items]
                            if len(batch_vectors) != len(batch):
                                raise RuntimeError(
                                    f"Embedding count mismatch: expected {len(batch)}, got {len(batch_vectors)}"
                                )
                            all_embeddings.extend(batch_vectors)
                            success = True
                            break
                        last_err = f"OpenRouter embedding failed ({resp.status_code}): {resp.text}"
                        retryable = resp.status_code in RETRYABLE_STATUS_CODES
                    except Exception as e:
                        last_err = str(e)

                    if not retryable:
                        break
                    if attempt < self.max_attempts - 1:
                        delay = self.base_backoff_seconds * (2 ** attempt)
                        await asyncio.sleep(delay)

                if not success:
                    raise RuntimeError(f"Embedding service error: {last_err}")

        return all_embeddings


embedder_service = EmbedderService()
