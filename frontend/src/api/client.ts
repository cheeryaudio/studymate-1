// Axios 实例与各模块 API（含 fetch SSE 流式对话）。
import axios, { type AxiosError } from 'axios';

import { toast } from '../stores/toastStore';
import type {
  AgentEvent,
  AgentPlan,
  AgentTodoItem,
  ChatMode,
  Conversation,
  Message,
  PaginatedResponse,
  Paper,
  PaperCandidate,
  PaperCandidateBatch,
  PaperStatus,
  PaperText,
  PaperTranslation,
  ProvidersStatus,
  RagMeta,
  SearchResult,
  SkillMatchInfo,
  ToolRouteInfo,
  ReadinessResponse,
  SystemStats,
  Task,
  TaskCreateResponse,
  TranslateMode,
  TranslationSettings,
  TranslateSelectionResult,
  FreeTranslateProvider,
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

/** 同源或完整 API 根下，已下载文献 PDF 预览地址（供 fetch / iframe） */
export function getPaperPdfUrl(paperId: string): string {
  const base = trimTrailingSlashes(getApiBaseUrl());
  const path = `/api/papers/${encodeURIComponent(paperId)}/pdf`;
  return base ? `${base}${path}` : path;
}

const API_BASE_URL = getApiBaseUrl();

export const axiosInstance = axios.create({
  baseURL: API_BASE_URL,
  timeout: 10_000,
  headers: { 'Content-Type': 'application/json' },
});

function extractApiErrorDetail(data: { detail?: unknown } | undefined): string | null {
  const d = data?.detail;
  if (typeof d === 'string' && d.trim()) return d.trim();
  if (Array.isArray(d)) {
    const parts = d
      .map((x) => {
        if (typeof x === 'string') return x;
        if (x && typeof x === 'object' && 'msg' in x) return String((x as { msg?: unknown }).msg);
        return '';
      })
      .filter(Boolean);
    if (parts.length) return parts.join('；');
  }
  return null;
}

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
    const detail = extractApiErrorDetail(err.response.data);
    if (detail) {
      toast.error(detail);
    } else if (s === 401) {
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

function normalizePaperText(raw: Record<string, unknown>): PaperText {
  return {
    paper_id: String(raw.paper_id ?? ''),
    title: String(raw.title ?? ''),
    content: String(raw.content ?? ''),
    char_count: Number(raw.char_count ?? 0),
    has_references_truncated: Boolean(raw.has_references_truncated),
  };
}

function normalizePaperTranslation(raw: Record<string, unknown>): PaperTranslation {
  return {
    paper_id: String(raw.paper_id ?? ''),
    status: raw.status as PaperTranslation['status'],
    source_lang: String(raw.source_lang ?? 'auto'),
    target_lang: String(raw.target_lang ?? 'zh'),
    mode: (raw.mode as TranslateMode) || 'free',
    content: raw.content != null ? String(raw.content) : undefined,
    char_count:
      raw.char_count != null && raw.char_count !== '' ? Number(raw.char_count) : undefined,
    error_message:
      raw.error_message != null ? String(raw.error_message) : undefined,
    updated_at: raw.updated_at != null ? String(raw.updated_at) : undefined,
  };
}

function normalizeTranslateSelection(raw: Record<string, unknown>): TranslateSelectionResult {
  return {
    source_text: String(raw.source_text ?? ''),
    translated_text: String(raw.translated_text ?? ''),
    source_lang: String(raw.source_lang ?? 'auto'),
    target_lang: String(raw.target_lang ?? 'zh'),
    mode: (raw.mode as TranslateMode) || 'free',
  };
}

function parseSearchResult(x: unknown): SearchResult | null {
  if (!x || typeof x !== 'object') return null;
  const o = x as Record<string, unknown>;
  const paper_id = o.paper_id != null ? String(o.paper_id) : '';
  const text = o.text != null ? String(o.text) : '';
  const sc = o.score;
  const score = typeof sc === 'number' ? sc : Number(sc ?? 0);
  const title = o.title != null ? String(o.title) : undefined;
  return {
    paper_id,
    text,
    score: Number.isFinite(score) ? score : 0,
    title,
  };
}

function parseRagMeta(x: unknown): RagMeta | null {
  if (!x || typeof x !== 'object') return null;
  const o = x as Record<string, unknown>;
  const hint = o.hint != null ? String(o.hint) : '';
  return {
    hits: Number(o.hits ?? 0),
    vectorized_papers: Number(o.vectorized_papers ?? 0),
    total_papers: Number(o.total_papers ?? 0),
    used_fallback: Boolean(o.used_fallback),
    embed_ok: o.embed_ok !== undefined ? Boolean(o.embed_ok) : undefined,
    search_ok: o.search_ok !== undefined ? Boolean(o.search_ok) : undefined,
    rerank_ok: o.rerank_ok !== undefined ? Boolean(o.rerank_ok) : undefined,
    hint,
    error: o.error != null ? String(o.error) : undefined,
  };
}

function normalizePaperCandidateBatch(raw: unknown): PaperCandidateBatch | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const o = raw as Record<string, unknown>;
  const candidatesRaw = Array.isArray(o.candidates) ? o.candidates : [];
  const candidates = candidatesRaw
    .filter((x): x is Record<string, unknown> => !!x && typeof x === 'object')
    .map((x): PaperCandidate => ({
      id: String(x.id),
      paper_id: String(x.paper_id),
      status: x.status as PaperCandidate['status'],
      task_id: x.task_id != null ? String(x.task_id) : undefined,
      title: String(x.title ?? ''),
      authors: parseAuthors(x.authors as string | string[] | null),
      abstract: x.abstract != null ? String(x.abstract) : undefined,
      doi: x.doi != null ? String(x.doi) : undefined,
      arxiv_id: x.arxiv_id != null ? String(x.arxiv_id) : undefined,
      url: x.url != null ? String(x.url) : undefined,
      source: x.source != null ? String(x.source) : undefined,
      relevance_score:
        x.relevance_score != null && x.relevance_score !== ''
          ? Number(x.relevance_score)
          : undefined,
    }));
  return {
    id: String(o.id),
    conversation_id: String(o.conversation_id),
    assistant_message_id: String(o.assistant_message_id),
    query: String(o.query ?? ''),
    status: o.status as PaperCandidateBatch['status'],
    candidates,
  };
}

function normalizeAgentPlan(raw: unknown): AgentPlan | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const o = raw as Record<string, unknown>;
  const stepsRaw = Array.isArray(o.steps) ? o.steps : [];
  const steps = stepsRaw
    .filter((x): x is Record<string, unknown> => !!x && typeof x === 'object')
    .map((x): AgentTodoItem => ({
      id: String(x.id),
      title: String(x.title ?? ''),
      detail: x.detail != null ? String(x.detail) : undefined,
      status: x.status as AgentTodoItem['status'],
      tool_name: x.tool_name != null ? String(x.tool_name) : undefined,
      requires_confirmation: Boolean(x.requires_confirmation),
    }));
  return {
    id: String(o.id),
    conversation_id: String(o.conversation_id),
    assistant_message_id: String(o.assistant_message_id),
    mode: 'plan',
    goal: String(o.goal ?? ''),
    status: o.status as AgentPlan['status'],
    steps,
  };
}

function normalizeAgentEvent(raw: unknown): AgentEvent | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const o = raw as Record<string, unknown>;
  const payload = o.payload && typeof o.payload === 'object' ? o.payload as Record<string, unknown> : {};
  return {
    id: String(o.id),
    event_type: o.event_type as AgentEvent['event_type'],
    title: String(o.title ?? ''),
    status: o.status as AgentEvent['status'],
    payload,
    created_at: o.created_at != null ? String(o.created_at) : undefined,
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
    candidate_batch: normalizePaperCandidateBatch(raw.candidate_batch),
    agent_plan: normalizeAgentPlan(raw.agent_plan),
    agent_events: Array.isArray(raw.agent_events)
      ? raw.agent_events.map((x) => normalizeAgentEvent(x)).filter((x): x is AgentEvent => !!x)
      : undefined,
  };
}

export type StreamHandlers = {
  onToken: (chunk: string) => void;
  onDone: () => void;
  onError: (msg: string) => void;
  onSources?: (items: SearchResult[]) => void;
  onRagMeta?: (meta: RagMeta) => void;
  onToolRoute?: (info: ToolRouteInfo) => void;
  onSkillMatch?: (info: SkillMatchInfo) => void;
  onPaperCandidates?: (batch: PaperCandidateBatch) => void;
  onAgentPlan?: (plan: AgentPlan) => void;
  onAgentEvent?: (event: AgentEvent) => void;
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
          } else if (data.type === 'rag_meta') {
            const meta = parseRagMeta(data.content);
            if (meta) handlers.onRagMeta?.(meta);
          } else if (data.type === 'skill_match' && data.content && typeof data.content === 'object') {
            const o = data.content as Record<string, unknown>;
            handlers.onSkillMatch?.({
              skill_id: String(o.skill_id ?? ''),
              name: String(o.name ?? ''),
              description: o.description != null ? String(o.description) : undefined,
              mode: String(o.mode ?? 'playbook'),
              matched_triggers: Array.isArray(o.matched_triggers)
                ? o.matched_triggers.map((t) => String(t))
                : undefined,
              steps: Array.isArray(o.steps) ? o.steps.map((t) => String(t)) : undefined,
            });
          } else if (data.type === 'tool_route' && data.content && typeof data.content === 'object') {
            const o = data.content as Record<string, unknown>;
            const method = String(o.method ?? 'keyword');
            if (
              method === 'llm' ||
              method === 'keyword' ||
              method === 'keyword_fallback'
            ) {
              handlers.onToolRoute?.({
                tool: String(o.tool ?? ''),
                method,
                reason: o.reason != null ? String(o.reason) : undefined,
                confidence: typeof o.confidence === 'number' ? o.confidence : undefined,
              });
            }
          } else if (data.type === 'paper_candidates') {
            const batch = normalizePaperCandidateBatch(data.content);
            if (batch) handlers.onPaperCandidates?.(batch);
          } else if (data.type === 'agent_plan' || data.type === 'todo_update') {
            const plan = normalizeAgentPlan(data.content);
            if (plan) handlers.onAgentPlan?.(plan);
          } else if (
            data.type === 'tool_call' ||
            data.type === 'tool_result' ||
            data.type === 'confirmation_required'
          ) {
            const event = normalizeAgentEvent(data.content);
            if (event) handlers.onAgentEvent?.(event);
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
    /** 仅 mode=search 时有效，与后端 SearchAgent sources 一致 */
    sources?: string[];
  }): (handlers: StreamHandlers) => AbortController {
    return (handlers) =>
      createSsePostStream('/api/chat/stream', params, handlers);
  },

  async cancelCandidateDownload(batchId: string, paperId: string): Promise<PaperCandidateBatch> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/chat/candidate-batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(paperId)}/cancel`,
      {},
    );
    const batch = normalizePaperCandidateBatch(data);
    if (!batch) throw new Error('候选批次响应无效');
    return batch;
  },

  async confirmCandidateDownloads(batchId: string): Promise<PaperCandidateBatch> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/chat/candidate-batches/${encodeURIComponent(batchId)}/confirm`,
      {},
    );
    const batch = normalizePaperCandidateBatch(data);
    if (!batch) throw new Error('候选批次响应无效');
    return batch;
  },

  async confirmAgentPlan(planId: string): Promise<Message> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/chat/plans/${encodeURIComponent(planId)}/confirm`,
      {},
    );
    return normalizeMessage(data);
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

  async getPaperTasks(paperId: string, limit = 15): Promise<Task[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      `/api/papers/${encodeURIComponent(paperId)}/tasks`,
      { params: { limit } },
    );
    return (data.items || []).map((x) => normalizeTask(x));
  },

  async getPaperText(id: string): Promise<PaperText> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/papers/${encodeURIComponent(id)}/text`,
      { timeout: 60_000 },
    );
    return normalizePaperText(data);
  },

  async getPaperTranslation(id: string, target_lang = 'zh'): Promise<PaperTranslation> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/papers/${encodeURIComponent(id)}/translation`,
      { params: { target_lang } },
    );
    return normalizePaperTranslation(data);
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

  async importPapers(files: File[]): Promise<Paper[]> {
    const form = new FormData();
    files.forEach((file) => form.append('files', file));
    const { data } = await axiosInstance.post<{ items: Record<string, unknown>[] }>(
      '/api/papers/import',
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return (data.items || []).map((x) => normalizePaper(x));
  },

  async fixStuckPapers(): Promise<{ triggered: number; paper_ids: string[] }> {
    const { data } = await axiosInstance.post<{ triggered: number; paper_ids: string[] }>(
      '/api/papers/admin/fix-stuck',
      {},
    );
    return data;
  },

  async triggerPreprocess(paper_id: string): Promise<TaskCreateResponse> {
    const { data } = await axiosInstance.post<TaskCreateResponse>('/api/tasks/preprocess', {
      paper_id,
    });
    return data;
  },
};

export const translateApi = {
  async translateSelection(params: {
    text: string;
    source_lang?: string;
    target_lang?: string;
    mode?: TranslateMode;
  }): Promise<TranslateSelectionResult> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/translate/selection',
      {
        text: params.text,
        source_lang: params.source_lang ?? 'auto',
        target_lang: params.target_lang ?? 'zh',
        mode: params.mode ?? 'free',
      },
      { timeout: 60_000 },
    );
    return normalizeTranslateSelection(data);
  },

  async translateFullText(params: {
    paper_id: string;
    source_lang?: string;
    target_lang?: string;
    mode?: TranslateMode;
    force?: boolean;
  }): Promise<PaperTranslation> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/translate/full',
      {
        paper_id: params.paper_id,
        source_lang: params.source_lang ?? 'auto',
        target_lang: params.target_lang ?? 'zh',
        mode: params.mode ?? 'free',
        force: params.force ?? false,
      },
      { timeout: 180_000 },
    );
    return normalizePaperTranslation(data);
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

  async triggerDownload(paper_id: string): Promise<TaskCreateResponse> {
    const { data } = await axiosInstance.post<TaskCreateResponse>('/api/tasks/download', {
      paper_id,
    });
    return data;
  },

  async triggerAnalyze(paper_id: string): Promise<TaskCreateResponse> {
    const { data } = await axiosInstance.post<TaskCreateResponse>('/api/tasks/analyze', {
      paper_id,
    });
    return data;
  },

  async triggerVectorize(paper_id: string): Promise<TaskCreateResponse> {
    const { data } = await axiosInstance.post<TaskCreateResponse>(
      `/api/tasks/vectorize/${encodeURIComponent(paper_id)}`,
    );
    return data;
  },

  async triggerPreprocess(paper_id: string): Promise<TaskCreateResponse> {
    const { data } = await axiosInstance.post<TaskCreateResponse>('/api/tasks/preprocess', {
      paper_id,
    });
    return data;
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

  async deleteTask(id: string): Promise<{ success: boolean }> {
    const { data } = await axiosInstance.delete<{ success: boolean }>(
      `/api/tasks/${encodeURIComponent(id)}`,
    );
    return data;
  },

  async retryTask(id: string): Promise<{ task_id: string; message: string }> {
    const { data } = await axiosInstance.post<{ task_id: string; message: string }>(
      `/api/tasks/${encodeURIComponent(id)}/retry`,
    );
    return data;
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

  async getTranslationSettings(): Promise<TranslationSettings> {
    const { data } = await axiosInstance.get<TranslationSettings>('/api/config/translation');
    return data;
  },

  async updateTranslationSettings(payload: {
    provider: FreeTranslateProvider;
    libretranslate_base_url?: string;
    libretranslate_api_key?: string;
    baidu_app_id?: string;
    baidu_secret_key?: string;
  }): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/translation/update',
      payload,
    );
    return data;
  },

  async testTranslation(provider?: FreeTranslateProvider): Promise<{
    success: boolean;
    translated_text?: string;
    error?: string;
  }> {
    const { data } = await axiosInstance.post<{
      success: boolean;
      translated_text?: string;
      error?: string;
    }>('/api/config/translation/test', {
      text: 'Hello world',
      provider: provider ?? undefined,
    });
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

  async getReadiness(): Promise<ReadinessResponse> {
    const { data } = await axiosInstance.get<ReadinessResponse>(
      '/api/config/readiness',
      { timeout: 120_000 },
    );
    return data;
  },
};
