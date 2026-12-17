import ast
import re
from typing import List, Dict, Any, Optional
from app.core.config import settings

try:
    import tiktoken
    _TOKEN_ENCODER = tiktoken.get_encoding("cl100k_base")
except Exception:
    _TOKEN_ENCODER = None


def count_tokens(text: str) -> int:
    """Count tokens using tiktoken cl100k_base with whitespace fallback."""
    if _TOKEN_ENCODER is not None:
        return len(_TOKEN_ENCODER.encode(text, disallowed_special=()))
    return len(text.split())


class CodeChunkResult:
    def __init__(
        self,
        file_path: str,
        language: str,
        content: str,
        start_line: int,
        end_line: int,
        symbol_type: str = "code_block",
        symbol_name: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ):
        self.file_path = file_path
        self.language = language
        self.content = content
        self.start_line = start_line
        self.end_line = end_line
        self.symbol_type = symbol_type
        self.symbol_name = symbol_name
        self.metadata = metadata or {}
        self.token_count = count_tokens(content)


def detect_language(file_path: str) -> str:
    ext = file_path.lower().split(".")[-1] if "." in file_path else ""
    mapping = {
        "py": "python",
        "js": "javascript",
        "jsx": "javascript",
        "ts": "typescript",
        "tsx": "typescript",
        "go": "go",
        "rs": "rust",
        "java": "java",
        "sql": "sql",
        "md": "markdown",
        "json": "json",
        "yaml": "yaml",
        "yml": "yaml",
        "html": "html",
        "css": "css",
        "sh": "bash"
    }
    return mapping.get(ext, "text")


class CodeChunker:
    """AST-based chunker for Python, heading splitter for Markdown, and sliding-window fallback for other languages."""

    def __init__(
        self,
        max_chunk_lines: Optional[int] = None,
        overlap_lines: Optional[int] = None,
        max_chunk_chars: Optional[int] = None,
    ):
        self.max_chunk_lines = max_chunk_lines or settings.MAX_CHUNK_LINES
        self.overlap_lines = overlap_lines if overlap_lines is not None else settings.OVERLAP_LINES
        self.max_chunk_chars = max_chunk_chars or settings.MAX_CHUNK_CHARS

    def chunk_file(self, file_path: str, content: str) -> List[CodeChunkResult]:
        language = detect_language(file_path)

        if not content.strip():
            return []

        if language == "python":
            chunks = self._chunk_python(file_path, content)
            if chunks:
                return self._enforce_char_limit(chunks)

        if language == "markdown":
            chunks = self._chunk_markdown(file_path, content)
            if chunks:
                return self._enforce_char_limit(chunks)

        # Sliding line-window fallback for JS, TS, Go, Java, JSON, YAML, etc.
        return self._chunk_line_window(file_path, content, language)

    def _enforce_char_limit(self, chunks: List[CodeChunkResult]) -> List[CodeChunkResult]:
        """Split any oversized AST or Markdown chunk that exceeds max_chunk_chars."""
        bounded: List[CodeChunkResult] = []
        for c in chunks:
            if len(c.content) <= self.max_chunk_chars:
                bounded.append(c)
            else:
                sub_chunks = self._chunk_line_window(
                    c.file_path,
                    c.content,
                    c.language,
                    base_line_offset=c.start_line - 1,
                    default_symbol_type=c.symbol_type,
                    default_symbol_name=c.symbol_name,
                )
                bounded.extend(sub_chunks)
        return bounded

    @staticmethod
    def _node_start_line(node: ast.AST) -> int:
        decorators = getattr(node, "decorator_list", None)
        if decorators:
            return min(d.lineno for d in decorators)
        return node.lineno

    def _emit_module_gap(
        self,
        chunks: List[CodeChunkResult],
        file_path: str,
        lines: List[str],
        gap_start: int,
        gap_end: int,
    ) -> None:
        if gap_start > gap_end:
            return
        segment = "\n".join(lines[gap_start - 1 : gap_end])
        if not segment.strip():
            return
        chunks.extend(
            self._chunk_line_window(
                file_path,
                segment,
                "python",
                base_line_offset=gap_start - 1,
                default_symbol_type="module_block",
                default_symbol_name=None,
            )
        )

    def _chunk_python(self, file_path: str, content: str) -> List[CodeChunkResult]:
        lines = content.splitlines()
        chunks: List[CodeChunkResult] = []

        try:
            tree = ast.parse(content)
        except Exception:
            return self._chunk_line_window(file_path, content, "python")

        cursor_line = 1

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = self._node_start_line(node)
                end = getattr(node, "end_lineno", min(start + 30, len(lines)))
                self._emit_module_gap(chunks, file_path, lines, cursor_line, start - 1)
                chunks.append(CodeChunkResult(
                    file_path=file_path,
                    language="python",
                    content="\n".join(lines[start - 1 : end]),
                    start_line=start,
                    end_line=end,
                    symbol_type="function",
                    symbol_name=node.name
                ))
                cursor_line = end + 1
            elif isinstance(node, ast.ClassDef):
                start = self._node_start_line(node)
                end = getattr(node, "end_lineno", min(start + 50, len(lines)))
                self._emit_module_gap(chunks, file_path, lines, cursor_line, start - 1)

                if end - start > self.max_chunk_lines:
                    methods = [
                        item for item in node.body
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ]
                    if methods:
                        first_method_start = self._node_start_line(methods[0])
                        header_end = max(start, first_method_start - 1)
                        header_code = "\n".join(lines[start - 1 : header_end])
                        if header_code.strip():
                            chunks.append(CodeChunkResult(
                                file_path=file_path,
                                language="python",
                                content=header_code,
                                start_line=start,
                                end_line=header_end,
                                symbol_type="class_header",
                                symbol_name=node.name
                            ))
                        for item in methods:
                            m_start = self._node_start_line(item)
                            m_end = getattr(item, "end_lineno", min(m_start + 30, len(lines)))
                            chunks.append(CodeChunkResult(
                                file_path=file_path,
                                language="python",
                                content="\n".join(lines[m_start - 1 : m_end]),
                                start_line=m_start,
                                end_line=m_end,
                                symbol_type="method",
                                symbol_name=f"{node.name}.{item.name}"
                            ))
                    else:
                        chunks.extend(self._chunk_line_window(
                            file_path,
                            "\n".join(lines[start - 1 : end]),
                            "python",
                            base_line_offset=start - 1,
                            default_symbol_type="class",
                            default_symbol_name=node.name,
                        ))
                else:
                    chunks.append(CodeChunkResult(
                        file_path=file_path,
                        language="python",
                        content="\n".join(lines[start - 1 : end]),
                        start_line=start,
                        end_line=end,
                        symbol_type="class",
                        symbol_name=node.name
                    ))
                cursor_line = end + 1

        # Capture any trailing module-level code (e.g. singletons, if __name__ == "__main__")
        self._emit_module_gap(chunks, file_path, lines, cursor_line, len(lines))

        if not chunks:
            return self._chunk_line_window(file_path, content, "python")

        return chunks

    def _chunk_markdown(self, file_path: str, content: str) -> List[CodeChunkResult]:
        lines = content.splitlines()
        chunks = []
        current_section = []
        section_title = None
        start_line = 1

        for idx, line in enumerate(lines, start=1):
            if re.match(r"^#{1,3}\s+", line):
                if current_section and "\n".join(current_section).strip():
                    chunks.append(CodeChunkResult(
                        file_path=file_path,
                        language="markdown",
                        content="\n".join(current_section),
                        start_line=start_line,
                        end_line=idx - 1,
                        symbol_type="markdown_section",
                        symbol_name=section_title
                    ))
                    current_section = []
                section_title = line.lstrip("#").strip()
                start_line = idx
            current_section.append(line)

        if current_section and "\n".join(current_section).strip():
            chunks.append(CodeChunkResult(
                file_path=file_path,
                language="markdown",
                content="\n".join(current_section),
                start_line=start_line,
                end_line=len(lines),
                symbol_type="markdown_section",
                symbol_name=section_title
            ))

        return chunks

    def _chunk_line_window(
        self,
        file_path: str,
        content: str,
        language: str,
        base_line_offset: int = 0,
        default_symbol_type: str = "code_block",
        default_symbol_name: Optional[str] = None,
    ) -> List[CodeChunkResult]:
        lines = content.splitlines()
        chunks = []
        total_lines = len(lines)
        step = max(1, self.max_chunk_lines - self.overlap_lines)

        for i in range(0, total_lines, step):
            chunk_lines = lines[i : i + self.max_chunk_lines]
            chunk_text = "\n".join(chunk_lines)
            if not chunk_text.strip():
                if i + self.max_chunk_lines >= total_lines:
                    break
                continue

            start_line = base_line_offset + i + 1
            end_line = base_line_offset + min(i + len(chunk_lines), total_lines)

            symbol_name = default_symbol_name
            if symbol_name is None:
                first_few = "\n".join(chunk_lines[:5])
                match = re.search(r"(?:function|class|interface|type|const|def|func)\s+([A-Za-z0-9_]+)", first_few)
                symbol_name = match.group(1) if match else None

            chunks.append(CodeChunkResult(
                file_path=file_path,
                language=language,
                content=chunk_text,
                start_line=start_line,
                end_line=end_line,
                symbol_type=default_symbol_type,
                symbol_name=symbol_name
            ))

            if i + self.max_chunk_lines >= total_lines:
                break

        return chunks
