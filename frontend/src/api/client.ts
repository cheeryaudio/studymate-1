// Axios 实例与各模块 API（含 fetch SSE 流式对话）。
import axios, { type AxiosError } from 'axios';

import { toast } from '../stores/toastStore';
import type {
  ChatMode,
  Conversation,
  Message,
  PaginatedResponse,
  Paper,
  PaperStatus,
  ProvidersStatus,
  SearchResult,
  SystemStats,
  Task,
  TaskCreateResponse,
} from '../types';

function trimTrailingSlashes(s: string): string {
  return s.replace(/\/+$/, '');
}

/**
 * Axios baseURL 与 SSE fetch 的根地址。
 * - 完整 `http(s)://...`：跨域或独立 API 域名。
 * - 未设置：开发环境默认 `http://localhost:8000`；生产为空字符串，请求仍使用以 `/api` 开头的绝对路径，由同源或 nginx 反代。
 * - 相对路径（如 `/api`）会与现有 `/api/...` 拼成 `/api/api/...`，故生产忽略为空，开发回退到 localhost。
 */
export function getApiBaseUrl(): string {
  const raw = import.meta.env.VITE_API_URL;
  const v = typeof raw === 'string' ? raw.trim() : '';
  if (!v) {
    return import.meta.env.DEV ? 'http://localhost:8000' : '';
  }
  if (/^https?:\/\//i.test(v)) {
    return trimTrailingSlashes(v);
  }
  if (import.meta.env.DEV) {
    console.warn(
      '[ScholarMind] VITE_API_URL 为相对路径时无效，已使用 http://localhost:8000。生产构建请留空（同源）或设为完整后端 URL。',
    );
    return 'http://localhost:8000';
  }
  return '';
}

const API_BASE_URL = getApiBaseUrl();

export const axiosInstance = axios.create({
  baseURL: API_BASE_URL,
  timeout: 10_000,
  headers: { 'Content-Type': 'application/json' },
});

axiosInstance.interceptors.response.use(
  (res) => res,
  (err: AxiosError<{ detail?: unknown }>) => {
    if (!err.response) {
      const m = err.message || '';
      const net =
        /network error/i.test(m) ||
        /fetch failed/i.test(m) ||
        /ERR_NETWORK/i.test(m) ||
        /Failed to fetch/i.test(m);
      toast.error(
        net ? '无法连接到后端，请确认服务已启动' : m || '请求失败',
      );
      return Promise.reject(err);
    }
    const s = err.response.status;
    if (s === 401) {
      toast.error('API Key 无效，请检查配置');
    } else if (s === 429) {
      toast.error('请求频率超限，请稍后重试');
    } else if (s >= 500) {
      toast.error('服务器错误，请检查后端日志');
    }
    return Promise.reject(err);
  },
);

/** 后端 authors 可能是 JSON 字符串或逗号分隔，统一为 string[] */
export function parseAuthors(raw: string | string[] | null | undefined): string[] {
  if (raw == null || raw === '') return [];
  if (Array.isArray(raw)) return raw.filter(Boolean);
  const s = String(raw).trim();
  if (!s) return [];
  try {
    const j = JSON.parse(s) as unknown;
    if (Array.isArray(j)) return j.map(String).filter(Boolean);
  } catch {
    /* 非 JSON */
  }
  return s.split(/[,;，、]/).map((x) => x.trim()).filter(Boolean);
}

function normalizePaper(raw: Record<string, unknown>): Paper {
  const status = (raw.status as PaperStatus) || 'found';
  const created = raw.created_at != null ? String(raw.created_at) : '';
  const updated = raw.updated_at != null ? String(raw.updated_at) : created;
  return {
    id: String(raw.id),
    title: String(raw.title ?? ''),
    authors: parseAuthors(raw.authors as string | string[] | null),
    abstract: String(raw.abstract ?? ''),
    doi: raw.doi != null ? String(raw.doi) : undefined,
    arxiv_id: raw.arxiv_id != null ? String(raw.arxiv_id) : undefined,
    url: raw.url != null ? String(raw.url) : undefined,
    source: String(raw.source ?? ''),
    local_path: raw.local_path != null ? String(raw.local_path) : undefined,
    status,
    relevance_score:
      raw.relevance_score != null && raw.relevance_score !== ''
        ? Number(raw.relevance_score)
        : undefined,
    analysis_summary:
      raw.analysis_summary != null ? String(raw.analysis_summary) : undefined,
    created_at: created,
    updated_at: updated,
  };
}

function normalizeTask(raw: Record<string, unknown>): Task {
  return {
    id: String(raw.id),
    task_type: raw.task_type as Task['task_type'],
    status: raw.status as Task['status'],
    input_data: raw.input_data as Record<string, unknown> | undefined,
    output_data: raw.output_data as Record<string, unknown> | undefined,
    error_message: raw.error_message != null ? String(raw.error_message) : undefined,
    related_paper_id:
      raw.related_paper_id != null ? String(raw.related_paper_id) : undefined,
    created_at: String(raw.created_at ?? ''),
    started_at: raw.started_at != null ? String(raw.started_at) : undefined,
    finished_at: raw.finished_at != null ? String(raw.finished_at) : undefined,
  };
}

function parseSearchResult(x: unknown): SearchResult | null {
  if (!x || typeof x !== 'object') return null;
  const o = x as Record<string, unknown>;
  const paper_id = o.paper_id != null ? String(o.paper_id) : '';
  const text = o.text != null ? String(o.text) : '';
  const sc = o.score;
  const score = typeof sc === 'number' ? sc : Number(sc ?? 0);
  return {
    paper_id,
    text,
    score: Number.isFinite(score) ? score : 0,
  };
}

function normalizeMessage(raw: Record<string, unknown>): Message {
  const role = String(raw.role ?? 'user');
  const r =
    role === 'assistant' || role === 'system' || role === 'user'
      ? role
      : 'user';
  let sources: SearchResult[] | undefined;
  if (Array.isArray(raw.sources)) {
    const parsed = raw.sources
      .map((s) => parseSearchResult(s))
      .filter((x): x is SearchResult => x != null);
    if (parsed.length) sources = parsed;
  }
  return {
    id: String(raw.id),
    conversation_id: String(raw.conversation_id),
    role: r as Message['role'],
    content: String(raw.content ?? ''),
    created_at: String(raw.created_at ?? ''),
    sources,
  };
}

export type StreamHandlers = {
  onToken: (chunk: string) => void;
  onDone: () => void;
  onError: (msg: string) => void;
  onSources?: (items: SearchResult[]) => void;
};

function createSsePostStream(path: string, body: unknown, handlers: StreamHandlers): AbortController {
  const abortController = new AbortController();
  void (async () => {
    try {
      const response = await fetch(`${API_BASE_URL}${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: abortController.signal,
      });
      if (!response.ok) {
        const t = await response.text().catch(() => response.statusText);
        handlers.onError(t || `HTTP ${response.status}`);
        return;
      }
      const reader = response.body!.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let sawDone = false;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() ?? '';
        for (const rawLine of lines) {
          const line = rawLine.replace(/\r$/, '');
          if (!line.startsWith('data: ')) continue;
          const payload = line.slice(6).trim();
          if (!payload) continue;
          let data: { type?: string; content?: unknown };
          try {
            data = JSON.parse(payload) as { type?: string; content?: unknown };
          } catch {
            continue;
          }
          if (data.type === 'token' && typeof data.content === 'string') {
            handlers.onToken(data.content);
          } else if (data.type === 'sources' && Array.isArray(data.content)) {
            const items = data.content
              .map((s) => parseSearchResult(s))
              .filter((x): x is SearchResult => x != null);
            handlers.onSources?.(items);
          } else if (data.type === 'done') {
            sawDone = true;
            handlers.onDone();
          } else if (data.type === 'error') {
            handlers.onError(String(data.content ?? '未知错误'));
            return;
          }
        }
      }
      if (!sawDone) handlers.onDone();
    } catch (e: unknown) {
      if (e instanceof DOMException && e.name === 'AbortError') return;
      handlers.onError(e instanceof Error ? e.message : String(e));
    }
  })();
  return abortController;
}

function normalizeConversation(raw: Record<string, unknown>): Conversation {
  const created = raw.created_at != null ? String(raw.created_at) : '';
  const updated =
    raw.updated_at != null ? String(raw.updated_at) : created;
  return {
    id: String(raw.id),
    title: String(raw.title ?? '新会话'),
    message_count: Number(raw.message_count ?? 0),
    created_at: created,
    updated_at: updated,
  };
}

export const chatApi = {
  async createConversation(title?: string): Promise<{
    conversation_id: string;
    created_at: string;
  }> {
    const { data } = await axiosInstance.post<{
      conversation_id: string;
      created_at: string;
    }>('/api/chat/conversations', { title: title ?? undefined });
    return data;
  },

  async getConversations(): Promise<Conversation[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      '/api/chat/conversations',
    );
    return (data.items || []).map((x) => normalizeConversation(x));
  },

  async getMessages(conversationId: string): Promise<Message[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      `/api/chat/conversations/${conversationId}/messages`,
    );
    return (data.items || []).map((x) => normalizeMessage(x));
  },

  async updateConversationTitle(id: string, title: string): Promise<void> {
    await axiosInstance.patch(`/api/chat/conversations/${encodeURIComponent(id)}`, {
      title: title.trim(),
    });
  },

  async deleteConversation(id: string): Promise<void> {
    await axiosInstance.delete(`/api/chat/conversations/${encodeURIComponent(id)}`);
  },

  /**
   * 返回启动函数：(onToken, onDone, onError) => AbortController
   * 内部使用 fetch + ReadableStream 解析 SSE。
   */
  streamChat(params: {
    conversation_id: string;
    message: string;
    mode: ChatMode;
  }): (handlers: StreamHandlers) => AbortController {
    return (handlers) =>
      createSsePostStream('/api/chat/stream', params, handlers);
  },
};

export const researchApi = {
  suggestAngles(
    topic: string,
    onToken: (chunk: string) => void,
    onDone: () => void,
    onError: (msg: string) => void,
    context?: string,
  ): AbortController {
    return createSsePostStream(
      '/api/research/suggest-angles',
      { topic, context: context ?? undefined },
      { onToken, onDone, onError },
    );
  },

  summarizeLibrary(
    focus: string | undefined,
    onToken: (chunk: string) => void,
    onDone: () => void,
    onError: (msg: string) => void,
  ): AbortController {
    return createSsePostStream(
      '/api/research/summarize-library',
      { focus: focus?.trim() || undefined },
      { onToken, onDone, onError },
    );
  },

  designExperiment(
    hypothesis: string,
    constraints: string | undefined,
    onToken: (chunk: string) => void,
    onDone: () => void,
    onError: (msg: string) => void,
  ): AbortController {
    return createSsePostStream(
      '/api/research/design-experiment',
      { hypothesis, constraints: constraints?.trim() || undefined },
      { onToken, onDone, onError },
    );
  },
};

export const papersApi = {
  async getPapers(params?: {
    status?: PaperStatus;
    page?: number;
    page_size?: number;
  }): Promise<PaginatedResponse<Paper>> {
    const { data } = await axiosInstance.get<{
      items: Record<string, unknown>[];
      total: number;
      page: number;
      page_size: number;
    }>('/api/papers', { params });
    return {
      items: (data.items || []).map((x) => normalizePaper(x)),
      total: data.total ?? 0,
      page: data.page ?? 1,
      page_size: data.page_size ?? 20,
    };
  },

  async getPendingPapers(): Promise<Paper[]> {
    const { data } = await axiosInstance.get<Record<string, unknown>[]>(
      '/api/papers/pending',
    );
    const arr = Array.isArray(data) ? data : [];
    return arr.map((x) => normalizePaper(x as Record<string, unknown>));
  },

  async getPaper(id: string): Promise<Paper> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/papers/${id}`,
    );
    return normalizePaper(data);
  },

  async updatePaperStatus(
    id: string,
    status: PaperStatus,
    reason?: string,
  ): Promise<Paper> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/papers/${id}/status`,
      { status, reason },
    );
    return normalizePaper(data);
  },

  async deletePaper(id: string): Promise<{ success: boolean }> {
    const { data } = await axiosInstance.delete<{ success: boolean }>(
      `/api/papers/${id}`,
    );
    return data;
  },
};

export const tasksApi = {
  async getTasks(params?: {
    task_type?: string;
    status?: string;
    limit?: number;
  }): Promise<Task[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      '/api/tasks',
      { params },
    );
    return (data.items || []).map((x) => normalizeTask(x));
  },

  async createSearchTask(
    query: string,
    sources: string[],
    max_results = 10,
  ): Promise<TaskCreateResponse> {
    const { data } = await axiosInstance.post<TaskCreateResponse>(
      '/api/tasks/search',
      { query, sources, max_results },
    );
    return data;
  },

  async getTask(id: string): Promise<Task> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/tasks/${id}`,
    );
    return normalizeTask(data);
  },
};

export const configApi = {
  async getProviders(): Promise<ProvidersStatus> {
    const { data } = await axiosInstance.get<ProvidersStatus>(
      '/api/config/providers',
    );
    return data;
  },

  async updateProvider(payload: {
    provider_type: 'llm' | 'embed' | 'rerank';
    provider: string;
    api_key: string;
    model: string;
    base_url: string;
    connection_mode?: 'official_api' | 'custom_gateway';
  }): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/providers/update',
      payload,
    );
    return data;
  },

  async getStats(): Promise<SystemStats> {
    const { data } = await axiosInstance.get<SystemStats>('/api/config/stats');
    return data;
  },

  async testProvider(
    provider_type: 'llm' | 'embed' | 'rerank',
  ): Promise<{ success: boolean; latency_ms: number; error?: string }> {
    const { data } = await axiosInstance.post<{
      success: boolean;
      latency_ms: number;
      error?: string;
    }>('/api/config/test', { provider_type });
    return data;
  },
};
