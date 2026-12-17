import { HealthStatus, SystemStats, Repository, FileItem, CodeChunk } from '../types';

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch('/api/health');
  if (!res.ok) throw new Error('Health check failed');
  return res.json();
}

export async function fetchStats(): Promise<SystemStats> {
  const res = await fetch('/api/stats');
  if (!res.ok) throw new Error('Stats fetch failed');
  return res.json();
}

export async function fetchRepositories(): Promise<Repository[]> {
  const res = await fetch('/api/repositories');
  if (!res.ok) throw new Error('Failed to load repositories');
  return res.json();
}

export async function fetchRepoFiles(repoId: number): Promise<FileItem[]> {
  const res = await fetch(`/api/repository/${repoId}/files`);
  if (!res.ok) throw new Error('Failed to load repository files');
  return res.json();
}

export async function ingestLocalRepo(repoPath: string, repoName: string) {
  const res = await fetch('/api/ingest', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ repo_path: repoPath, repo_name: repoName })
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || 'Ingestion failed');
  return data;
}

export async function ingestGithubRepo(repoUrl: string, branch?: string, token?: string) {
  const res = await fetch('/api/ingest/github', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ repo_url: repoUrl, branch: branch || null, token: token || null })
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || 'GitHub Ingestion failed');
  return data;
}

export interface ChatHistoryItem {
  role: 'user' | 'assistant';
  content: string;
}

export interface StreamChatOptions {
  query: string;
  repoId: number | null;
  history?: ChatHistoryItem[];
  signal?: AbortSignal;
  onRetrieval?: (event: { count: number; retrieval_latency_ms: number; expanded_queries?: string[]; chunks: CodeChunk[] }) => void;
  onToken?: (token: string) => void;
  onDone?: () => void;
  onError?: (err: Error) => void;
}

export async function streamChatQuery({
  query,
  repoId,
  history,
  signal,
  onRetrieval,
  onToken,
  onDone,
  onError,
}: StreamChatOptions) {
  let completed = false;
  const finish = () => {
    if (!completed) {
      completed = true;
      onDone?.();
    }
  };

  try {
    const response = await fetch('/api/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, repo_id: repoId, top_k: 5, history }),
      signal,
    });

    if (!response.ok) {
      let detail = response.statusText;
      try {
        const errBody = await response.json();
        if (errBody?.detail) detail = errBody.detail;
      } catch {
        // ignore JSON parse failure
      }
      throw new Error(`Streaming failed: ${detail}`);
    }

    const reader = response.body?.getReader();
    if (!reader) throw new Error('Readable stream not supported in this browser');

    const decoder = new TextDecoder();
    let buffer = '';

    const processEventBlock = (block: string) => {
      const dataLines = block
        .split(/\r?\n/)
        .filter((l) => l.startsWith('data:'))
        .map((l) => l.slice(5).trimStart());

      if (dataLines.length === 0) return;
      const jsonStr = dataLines.join('\n').trim();
      if (!jsonStr) return;

      try {
        const event = JSON.parse(jsonStr);
        if (event.type === 'retrieval' && onRetrieval) {
          onRetrieval(event);
        } else if (event.type === 'token' && onToken) {
          onToken(event.content);
        } else if (event.type === 'error') {
          completed = true;
          onError?.(new Error(event.content || 'Generation failed'));
        } else if (event.type === 'done') {
          finish();
        }
      } catch (e) {
        console.error('SSE JSON parse error:', e);
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || '';

      for (const block of blocks) {
        processEventBlock(block);
      }
    }

    if (buffer.trim()) {
      processEventBlock(buffer);
    }

    finish();
  } catch (err: any) {
    if (err?.name === 'AbortError') {
      finish();
      return;
    }
    completed = true;
    if (onError) onError(err instanceof Error ? err : new Error(String(err)));
  }
}
