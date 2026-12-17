import io
import re
import time
import zipfile
from typing import Dict, Any, Optional, List, Tuple
import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import settings
from app.services.chunker import CodeChunker
from app.services.ingest import is_ignored_dir, is_supported_filename, index_file_entries


class GitHubIngestService:
    def __init__(self):
        self.chunker = CodeChunker()

    def parse_repo_url(self, url: str) -> tuple[str, str]:
        """Extract owner and repo name from GitHub URL."""
        cleaned = url.strip()
        match = re.search(r"github\.com[/:]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git|/)?$", cleaned)
        if not match:
            raise ValueError(f"Invalid GitHub URL format: '{url}'. Expected format: 'https://github.com/owner/repo'")
        return match.group(1), match.group(2)

    async def ingest_github_repo(
        self,
        db: AsyncSession,
        repo_url: str,
        branch: Optional[str] = None,
        token: Optional[str] = None
    ) -> Dict[str, Any]:
        """Download GitHub repository zipball into memory (zero disk writes) and index into PostgreSQL."""
        start_time = time.time()
        owner, repo_name = self.parse_repo_url(repo_url)
        full_repo_id = f"github.com/{owner}/{repo_name}"

        zip_url = f"https://api.github.com/repos/{owner}/{repo_name}/zipball/{branch or ''}"
        headers = {
            "User-Agent": "CodeRAG-Studio/2.5",
            "Accept": "application/vnd.github.v3+json"
        }
        if token and token.strip():
            headers["Authorization"] = f"Bearer {token.strip()}"

        max_bytes = settings.MAX_GITHUB_ZIP_BYTES
        buffer = io.BytesIO()

        async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
            async with client.stream("GET", zip_url, headers=headers) as resp:
                if resp.status_code == 404:
                    raise ValueError(
                        f"Repository '{owner}/{repo_name}' not found on GitHub. If private, please provide a Personal Access Token."
                    )
                if resp.status_code in (401, 403):
                    body = (await resp.aread()).decode("utf-8", errors="ignore")
                    raise ValueError(f"GitHub authentication error ({resp.status_code}): {body}")
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", errors="ignore")
                    raise ValueError(f"Failed to fetch repo from GitHub ({resp.status_code}): {body[:200]}")

                content_length = resp.headers.get("Content-Length")
                if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                    raise ValueError(f"Repository zipball exceeds {max_bytes // (1024 * 1024)} MB safety limit.")

                downloaded = 0
                async for chunk in resp.aiter_bytes(chunk_size=65536):
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise ValueError(f"Repository zipball exceeds {max_bytes // (1024 * 1024)} MB safety limit.")
                    buffer.write(chunk)

        buffer.seek(0)
        file_entries: List[Tuple[str, str, Dict[str, Any]]] = []
        meta_template = {"github_repo": f"{owner}/{repo_name}", "branch": branch or "default"}

        with zipfile.ZipFile(buffer) as zf:
            file_names = zf.namelist()
            if not file_names:
                raise ValueError("Repository archive is empty.")

            prefix = file_names[0].split("/")[0] + "/"

            for member in zf.infolist():
                if member.is_dir():
                    continue

                rel_path = member.filename
                if rel_path.startswith(prefix):
                    rel_path = rel_path[len(prefix):]
                if not rel_path:
                    continue

                parts = rel_path.split("/")
                if any(is_ignored_dir(p) for p in parts[:-1]):
                    continue

                filename = parts[-1]
                if not is_supported_filename(filename):
                    continue

                try:
                    with zf.open(member) as f:
                        content = f.read().decode("utf-8", errors="ignore")
                except Exception:
                    continue

                if content.strip():
                    file_entries.append((rel_path, content, meta_template))

        result = await index_file_entries(
            db=db,
            chunker=self.chunker,
            repo_name=f"{owner}/{repo_name}",
            repo_unique_path=full_repo_id,
            file_entries=file_entries,
        )
        result["repo_url"] = repo_url
        result["mode"] = "in_memory_zipball (zero disk)"
        result["duration_seconds"] = round(time.time() - start_time, 2)
        return result


github_ingest_service = GitHubIngestService()
