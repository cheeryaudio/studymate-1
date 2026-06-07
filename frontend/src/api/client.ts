// Axios 实例与各模块 API（含 fetch SSE 流式对话）。
import axios, { type AxiosError } from 'axios';

import { toast } from '../stores/toastStore';
import { useAuthStore } from '../stores/authStore';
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
  PaperTranslation,
  Podcast,
  PaperArtifact,
  AnalysisRun,
  CitationGraph,
  ExtractionTable,
  ExtractionTableListItem,
  ProvidersStatus,
  LLMPreset,
  LLMPresetList,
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
  RagRerankSettings,
  RagSettings,
  AgentSettings,
  MemorySettings,
  WebSearchSettings,
  WebSearchSettingsUpdate,
  LiteratureSearchSettings,
  LiteratureSearchSettingsUpdate,
  Workspace,
  WorkspaceDetail,
  WorkspacePaper,
  WorkspacePaperRole,
  Annotation,
  AnnotationColor,
  CitationCandidate,
  DocumentSummary,
  PaperDocument,
  SectionKind,
  MediaAssetDetail,
  MediaAssetSummary,
  MultimodalSettings,
  MultimodalStatus,
  TtsSettings,
  ExperimentPlan,
  ExperimentPlanField,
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
      '[StudyMate] VITE_API_URL 为相对路径时无效，已使用 http://localhost:8000。生产构建请留空（同源）或设为完整后端 URL。',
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

// 每个请求自动带上登录 token。用专用头 X-Auth-Token，避开与 nginx Basic Auth
// 的 Authorization 头冲突（否则会被边界 Basic Auth 当成无效凭据挡掉 → 401）。
axiosInstance.interceptors.request.use((config) => {
  const t = localStorage.getItem('studymate.token');
  if (t) {
    config.headers = config.headers ?? {};
    (config.headers as Record<string, string>)['X-Auth-Token'] = t;
  }
  return config;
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
    const url = err.config?.url || '';
    // 登录态失效（非登录接口本身的 401）→ 软登出：清 token + 更新 store，
    // 让 React 路由守卫渲染登录页（Layout 卸载、轮询停止）。**不要**用
    // window.location 硬重载——并发轮询的 401 会把它变成无限刷新、连密码都输不进去。
    if (s === 401 && !url.includes('/api/auth/')) {
      const had = !!localStorage.getItem('studymate.token');
      useAuthStore.getState().logout();
      if (had) toast.error('登录已过期，请重新登录');
      return Promise.reject(err);
    }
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
    segments: Array.isArray(raw.segments)
      ? (raw.segments as Record<string, unknown>[]).map((s) => ({
          index: Number(s.index ?? 0),
          page: Number(s.page ?? 1),
          source: String(s.source ?? ''),
          translated: String(s.translated ?? ''),
        }))
      : undefined,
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
  const filename = o.filename != null ? String(o.filename) : undefined;
  const pageNum = o.page != null ? Number(o.page) : null;
  const page = pageNum != null && Number.isFinite(pageNum) ? pageNum : null;
  return {
    paper_id,
    text,
    score: Number.isFinite(score) ? score : 0,
    title,
    filename,
    page,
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
    top_k: o.top_k != null ? Number(o.top_k) : undefined,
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
  /** Agent 调工具前的简短思考（可解释性）。每步可能 0-1 条。 */
  onThinking?: (thought: { id: string; step: number; text: string }) => void;
  onConversationTitle?: (title: string) => void;
};

function createSsePostStream(path: string, body: unknown, handlers: StreamHandlers): AbortController {
  const abortController = new AbortController();
  void (async () => {
    try {
      const _t = localStorage.getItem('studymate.token');
      const response = await fetch(`${API_BASE_URL}${path}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(_t ? { 'X-Auth-Token': _t } : {}),
        },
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
          } else if (data.type === 'retry' && data.content && typeof data.content === 'object') {
            // 工具内外部调用正在退避重试——复用 thinking 解释行实时展示，避免误以为卡死。
            const o = data.content as Record<string, unknown>;
            const p = (o.payload && typeof o.payload === 'object'
              ? (o.payload as Record<string, unknown>)
              : {}) as Record<string, unknown>;
            const tool = String(p.tool_name ?? o.title ?? '外部调用');
            const attempt = typeof p.attempt === 'number' ? p.attempt : 0;
            const maxA = typeof p.max_attempts === 'number' ? p.max_attempts : 0;
            const delay = typeof p.delay === 'number' ? p.delay : 0;
            const reason = typeof p.reason === 'string' ? p.reason : '';
            const text =
              `🔄 ${tool} 限流/超时，正在重试（第 ${attempt}/${Math.max(0, maxA - 1)} 次` +
              `${delay ? `，约 ${Math.round(delay)}s 后` : ''}）` +
              `${reason ? `：${reason.slice(0, 80)}` : ''}`;
            handlers.onThinking?.({
              id: `retry-${String(p.tool_call_id ?? tool)}-${attempt}`,
              step: typeof p.step === 'number' ? p.step : 0,
              text,
            });
          } else if (
            data.type === 'thinking' &&
            data.content &&
            typeof data.content === 'object'
          ) {
            const o = data.content as Record<string, unknown>;
            const text = typeof o.text === 'string' ? o.text.trim() : '';
            if (text) {
              handlers.onThinking?.({
                id: String(o.id ?? ''),
                step: typeof o.step === 'number' ? o.step : 0,
                text,
              });
            }
          } else if (
            data.type === 'conversation_title' &&
            typeof data.content === 'string'
          ) {
            const t = data.content.trim();
            if (t) handlers.onConversationTitle?.(t);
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
    title: String(raw.title ?? '新对话'),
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
    /** 本轮附带的图片：base64 data URLs，形如 data:image/png;base64,xxx。最多 4 张，单张 ≤5MB。
     * 后端会保存到 /static/uploads/<conv>/<uuid>.<ext> 并把 markdown image 追加到用户消息正文，
     * 同时把原 data URL 透传给 vision LLM。 */
    images?: string[];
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

export const authApi = {
  async login(username: string, password: string): Promise<{ token: string; username: string }> {
    const { data } = await axiosInstance.post<{ token: string; username: string }>(
      '/api/auth/login',
      { username, password },
    );
    return data;
  },
  async me(): Promise<{ username: string }> {
    const { data } = await axiosInstance.get<{ username: string }>('/api/auth/me');
    return data;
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

export type ProviderKeyWarning = {
  id: string;
  label: string;
  env: string;
  detail: string;
  required: boolean;
};

export type ProviderStatus = {
  ok: boolean;
  all_configured: boolean;
  missing: ProviderKeyWarning[];
  missing_envs: string[];
};

export const configApi = {
  async getProviders(): Promise<ProvidersStatus> {
    const { data } = await axiosInstance.get<ProvidersStatus>(
      '/api/config/providers',
    );
    return data;
  },

  // 轻量「缺 API Key」状态（纯读配置、无外网探测），全站横幅用。
  async getProviderStatus(): Promise<ProviderStatus> {
    const { data } = await axiosInstance.get<ProviderStatus>(
      '/api/config/provider-status',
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

  async getRagSettings(): Promise<RagSettings> {
    const { data } = await axiosInstance.get<RagSettings>('/api/config/rag/settings');
    return data;
  },

  async updateRagSettings(patch: {
    use_rerank?: boolean;
    top_k?: number;
    min_score?: number;
  }): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/rag/settings/update',
      patch,
    );
    return data;
  },

  async getRagRerankSettings(): Promise<RagRerankSettings> {
    const s = await this.getRagSettings();
    return { use_rerank: s.use_rerank };
  },

  async updateRagRerankSettings(use_rerank: boolean): Promise<{ success: boolean; message: string }> {
    return this.updateRagSettings({ use_rerank });
  },

  // ----- Agent 行为 -----
  async getAgentSettings(): Promise<AgentSettings> {
    const { data } = await axiosInstance.get<AgentSettings>('/api/config/agent');
    return data;
  },
  async updateAgentSettings(patch: Partial<AgentSettings>): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/agent/update',
      patch,
    );
    return data;
  },

  // ----- 长期记忆注入 -----
  async getMemorySettings(): Promise<MemorySettings> {
    const { data } = await axiosInstance.get<MemorySettings>('/api/config/memory');
    return data;
  },
  async updateMemorySettings(patch: Partial<MemorySettings>): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/memory/update',
      patch,
    );
    return data;
  },

  // ----- 外搜配置 -----
  async getWebSearchSettings(): Promise<WebSearchSettings> {
    const { data } = await axiosInstance.get<WebSearchSettings>('/api/config/web-search');
    return data;
  },
  async updateWebSearchSettings(patch: WebSearchSettingsUpdate): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/web-search/update',
      patch,
    );
    return data;
  },

  // ----- 文献检索源（Google Scholar / SerpApi）-----
  async getLiteratureSearchSettings(): Promise<LiteratureSearchSettings> {
    const { data } = await axiosInstance.get<LiteratureSearchSettings>('/api/config/literature-search');
    return data;
  },
  async updateLiteratureSearchSettings(
    patch: LiteratureSearchSettingsUpdate,
  ): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/literature-search/update',
      patch,
    );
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

/** 已保存的 LLM 模型预设：增删改 + 激活（设为账户当前模型）+ 连通性测试 */
export const llmPresetsApi = {
  async list(): Promise<LLMPresetList> {
    const { data } = await axiosInstance.get<LLMPresetList>('/api/config/llm-presets');
    return data;
  },

  async create(payload: {
    name: string;
    provider: string;
    model: string;
    base_url?: string;
    api_key?: string;
    connection_mode?: 'official_api' | 'custom_gateway';
    activate?: boolean;
  }): Promise<LLMPreset> {
    const { data } = await axiosInstance.post<LLMPreset>('/api/config/llm-presets', payload);
    return data;
  },

  async update(
    id: string,
    patch: Partial<{
      name: string;
      provider: string;
      model: string;
      base_url: string;
      api_key: string;
      connection_mode: 'official_api' | 'custom_gateway';
    }>,
  ): Promise<LLMPreset> {
    const { data } = await axiosInstance.put<LLMPreset>(
      `/api/config/llm-presets/${encodeURIComponent(id)}`,
      patch,
    );
    return data;
  },

  async remove(id: string): Promise<void> {
    await axiosInstance.delete(`/api/config/llm-presets/${encodeURIComponent(id)}`);
  },

  async activate(id: string): Promise<LLMPresetList> {
    const { data } = await axiosInstance.post<LLMPresetList>(
      `/api/config/llm-presets/${encodeURIComponent(id)}/activate`,
      {},
    );
    return data;
  },

  async test(id: string): Promise<{ success: boolean; latency_ms: number; error?: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; latency_ms: number; error?: string }>(
      `/api/config/llm-presets/${encodeURIComponent(id)}/test`,
      {},
    );
    return data;
  },
};

function normalizeWorkspacePaper(raw: Record<string, unknown>): WorkspacePaper {
  return {
    paper_id: String(raw.paper_id ?? ''),
    title: String(raw.title ?? ''),
    status: String(raw.status ?? '') as WorkspacePaper['status'],
    role: (String(raw.role ?? 'reference') as WorkspacePaperRole),
    note: String(raw.note ?? ''),
    added_at: raw.added_at != null ? String(raw.added_at) : undefined,
  };
}

function normalizeWorkspace(raw: Record<string, unknown>): Workspace {
  return {
    id: String(raw.id ?? ''),
    name: String(raw.name ?? ''),
    description: String(raw.description ?? ''),
    research_question: String(raw.research_question ?? ''),
    chat_conversation_id:
      raw.chat_conversation_id != null && raw.chat_conversation_id !== ''
        ? String(raw.chat_conversation_id)
        : null,
    paper_count: Number(raw.paper_count ?? 0),
    created_at: raw.created_at != null ? String(raw.created_at) : undefined,
    updated_at: raw.updated_at != null ? String(raw.updated_at) : undefined,
  };
}

function normalizeWorkspaceDetail(raw: Record<string, unknown>): WorkspaceDetail {
  const base = normalizeWorkspace(raw);
  const papersRaw = Array.isArray(raw.papers) ? raw.papers : [];
  return {
    ...base,
    papers: papersRaw
      .filter((x): x is Record<string, unknown> => !!x && typeof x === 'object')
      .map((x) => normalizeWorkspacePaper(x)),
  };
}

export const workspacesApi = {
  async list(): Promise<Workspace[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      '/api/workspaces',
    );
    return (data.items || []).map((x) => normalizeWorkspace(x));
  },

  async get(id: string): Promise<WorkspaceDetail> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/workspaces/${encodeURIComponent(id)}`,
    );
    return normalizeWorkspaceDetail(data);
  },

  async create(body: {
    name: string;
    description?: string;
    research_question?: string;
  }): Promise<WorkspaceDetail> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/workspaces',
      body,
    );
    return normalizeWorkspaceDetail(data);
  },

  async update(
    id: string,
    body: { name?: string; description?: string; research_question?: string },
  ): Promise<WorkspaceDetail> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/workspaces/${encodeURIComponent(id)}`,
      body,
    );
    return normalizeWorkspaceDetail(data);
  },

  async remove(id: string): Promise<void> {
    await axiosInstance.delete(`/api/workspaces/${encodeURIComponent(id)}`);
  },

  async ensureChat(id: string): Promise<WorkspaceDetail> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/workspaces/${encodeURIComponent(id)}/ensure-chat`,
    );
    return normalizeWorkspaceDetail(data);
  },

  async attachPapers(
    id: string,
    body: { paper_ids: string[]; role?: WorkspacePaperRole; note?: string },
  ): Promise<WorkspaceDetail> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/workspaces/${encodeURIComponent(id)}/papers`,
      body,
    );
    return normalizeWorkspaceDetail(data);
  },

  async updatePaper(
    id: string,
    paperId: string,
    body: { role?: WorkspacePaperRole; note?: string },
  ): Promise<WorkspaceDetail> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/workspaces/${encodeURIComponent(id)}/papers/${encodeURIComponent(paperId)}`,
      body,
    );
    return normalizeWorkspaceDetail(data);
  },

  async detachPaper(id: string, paperId: string): Promise<WorkspaceDetail> {
    const { data } = await axiosInstance.delete<Record<string, unknown>>(
      `/api/workspaces/${encodeURIComponent(id)}/papers/${encodeURIComponent(paperId)}`,
    );
    return normalizeWorkspaceDetail(data);
  },
};

function normalizeAnnotation(raw: Record<string, unknown>): Annotation {
  return {
    id: String(raw.id ?? ''),
    paper_id: String(raw.paper_id ?? ''),
    workspace_id:
      raw.workspace_id != null && raw.workspace_id !== ''
        ? String(raw.workspace_id)
        : null,
    page: Number(raw.page ?? 1),
    selection_text: String(raw.selection_text ?? ''),
    occurrence_index: Number(raw.occurrence_index ?? 0),
    color: (String(raw.color ?? 'yellow') as AnnotationColor),
    note: String(raw.note ?? ''),
    created_at: raw.created_at != null ? String(raw.created_at) : undefined,
    updated_at: raw.updated_at != null ? String(raw.updated_at) : undefined,
  };
}

export const annotationsApi = {
  async list(paperId: string, workspaceId?: string | null): Promise<Annotation[]> {
    const params: Record<string, string> = { paper_id: paperId };
    if (workspaceId) params.workspace_id = workspaceId;
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      '/api/annotations',
      { params },
    );
    return (data.items || []).map((x) => normalizeAnnotation(x));
  },

  async create(body: {
    paper_id: string;
    workspace_id?: string | null;
    page: number;
    selection_text: string;
    occurrence_index?: number;
    color?: AnnotationColor;
    note?: string;
  }): Promise<Annotation> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/annotations',
      body,
    );
    return normalizeAnnotation(data);
  },

  async update(
    id: string,
    body: { color?: AnnotationColor; note?: string },
  ): Promise<Annotation> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/annotations/${encodeURIComponent(id)}`,
      body,
    );
    return normalizeAnnotation(data);
  },

  async remove(id: string): Promise<void> {
    await axiosInstance.delete(`/api/annotations/${encodeURIComponent(id)}`);
  },
};

function normalizeDocument(raw: Record<string, unknown>): PaperDocument {
  const secs = Array.isArray(raw.sections) ? raw.sections : [];
  const cits = Array.isArray(raw.citations) ? raw.citations : [];
  return {
    id: String(raw.id ?? ''),
    workspace_id: String(raw.workspace_id ?? ''),
    title: String(raw.title ?? ''),
    sections: secs
      .filter((x): x is Record<string, unknown> => !!x && typeof x === 'object')
      .map((x) => ({
        id: String(x.id ?? ''),
        kind: String(x.kind ?? 'custom'),
        title: String(x.title ?? ''),
        order_index: Number(x.order_index ?? 0),
        content: String(x.content ?? ''),
        updated_at: x.updated_at != null ? String(x.updated_at) : undefined,
      })),
    citations: cits
      .filter((x): x is Record<string, unknown> => !!x && typeof x === 'object')
      .map((x) => ({
        id: String(x.id ?? ''),
        paper_id: String(x.paper_id ?? ''),
        number: Number(x.number ?? 0),
        title: String(x.title ?? ''),
        authors: Array.isArray(x.authors) ? x.authors.map(String) : [],
        year: x.year != null ? Number(x.year) : null,
        arxiv_id: x.arxiv_id != null ? String(x.arxiv_id) : null,
        doi: x.doi != null ? String(x.doi) : null,
      })),
    created_at: raw.created_at != null ? String(raw.created_at) : undefined,
    updated_at: raw.updated_at != null ? String(raw.updated_at) : undefined,
  };
}

function normalizeDocumentSummary(raw: Record<string, unknown>): DocumentSummary {
  return {
    id: String(raw.id ?? ''),
    workspace_id: String(raw.workspace_id ?? ''),
    title: String(raw.title ?? ''),
    section_count: Number(raw.section_count ?? 0),
    citation_count: Number(raw.citation_count ?? 0),
    updated_at: raw.updated_at != null ? String(raw.updated_at) : undefined,
  };
}

function normalizeCitationCandidate(raw: Record<string, unknown>): CitationCandidate {
  return {
    paper_id: String(raw.paper_id ?? ''),
    score: Number(raw.score ?? 0),
    title: String(raw.title ?? ''),
    authors: Array.isArray(raw.authors) ? raw.authors.map(String) : [],
    year: raw.year != null ? Number(raw.year) : null,
    arxiv_id: raw.arxiv_id != null ? String(raw.arxiv_id) : null,
    doi: raw.doi != null ? String(raw.doi) : null,
    matched_text: String(raw.matched_text ?? ''),
    in_workspace: Boolean(raw.in_workspace),
  };
}

export const documentsApi = {
  async list(workspaceId: string): Promise<DocumentSummary[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      '/api/documents',
      { params: { workspace_id: workspaceId } },
    );
    return (data.items || []).map((x) => normalizeDocumentSummary(x));
  },

  async get(id: string): Promise<PaperDocument> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/documents/${encodeURIComponent(id)}`,
    );
    return normalizeDocument(data);
  },

  async create(body: {
    workspace_id: string;
    title: string;
    use_template: boolean;
  }): Promise<PaperDocument> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/documents',
      body,
    );
    return normalizeDocument(data);
  },

  async updateMeta(id: string, body: { title: string }): Promise<PaperDocument> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/documents/${encodeURIComponent(id)}`,
      body,
    );
    return normalizeDocument(data);
  },

  async remove(id: string): Promise<void> {
    await axiosInstance.delete(`/api/documents/${encodeURIComponent(id)}`);
  },

  async upload(workspaceId: string, file: File, title?: string): Promise<PaperDocument> {
    const form = new FormData();
    form.append('workspace_id', workspaceId);
    if (title) form.append('title', title);
    form.append('file', file);
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/documents/upload',
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return normalizeDocument(data);
  },

  async addSection(
    docId: string,
    body: { kind?: SectionKind | string; title?: string; content?: string },
  ): Promise<PaperDocument> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/documents/${encodeURIComponent(docId)}/sections`,
      body,
    );
    return normalizeDocument(data);
  },

  async updateSection(
    docId: string,
    sectionId: string,
    body: { title?: string; content?: string; order_index?: number },
  ): Promise<PaperDocument> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/documents/${encodeURIComponent(docId)}/sections/${encodeURIComponent(sectionId)}`,
      body,
    );
    return normalizeDocument(data);
  },

  async deleteSection(docId: string, sectionId: string): Promise<PaperDocument> {
    const { data } = await axiosInstance.delete<Record<string, unknown>>(
      `/api/documents/${encodeURIComponent(docId)}/sections/${encodeURIComponent(sectionId)}`,
    );
    return normalizeDocument(data);
  },

  async suggestCitations(
    docId: string,
    body: { selection_text: string; top_k?: number },
  ): Promise<CitationCandidate[]> {
    const { data } = await axiosInstance.post<{ candidates: Record<string, unknown>[] }>(
      `/api/documents/${encodeURIComponent(docId)}/suggest-citations`,
      body,
      { timeout: 60_000 },
    );
    return (data.candidates || []).map((x) => normalizeCitationCandidate(x));
  },

  async addCitation(docId: string, paperId: string): Promise<PaperDocument> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/documents/${encodeURIComponent(docId)}/citations`,
      { paper_id: paperId },
    );
    return normalizeDocument(data);
  },

  async removeCitation(docId: string, citationId: string): Promise<PaperDocument> {
    const { data } = await axiosInstance.delete<Record<string, unknown>>(
      `/api/documents/${encodeURIComponent(docId)}/citations/${encodeURIComponent(citationId)}`,
    );
    return normalizeDocument(data);
  },

  async polish(
    docId: string,
    body: { selection_text: string; instruction?: string },
  ): Promise<{ original: string; polished: string }> {
    const { data } = await axiosInstance.post<{ original: string; polished: string }>(
      `/api/documents/${encodeURIComponent(docId)}/polish`,
      body,
      { timeout: 120_000 },
    );
    return data;
  },
};

function normalizeMediaSummary(raw: Record<string, unknown>): MediaAssetSummary {
  return {
    id: String(raw.id ?? ''),
    workspace_id: String(raw.workspace_id ?? ''),
    kind: String(raw.kind ?? 'image'),
    title: String(raw.title ?? ''),
    prompt: String(raw.prompt ?? ''),
    latest_version_index: Number(raw.latest_version_index ?? 0),
    version_count: Number(raw.version_count ?? 0),
    created_at: raw.created_at != null ? String(raw.created_at) : undefined,
    updated_at: raw.updated_at != null ? String(raw.updated_at) : undefined,
  };
}

function normalizeMediaDetail(raw: Record<string, unknown>): MediaAssetDetail {
  const base = normalizeMediaSummary(raw);
  const vs = Array.isArray(raw.versions) ? raw.versions : [];
  return {
    ...base,
    versions: vs
      .filter((x): x is Record<string, unknown> => !!x && typeof x === 'object')
      .map((x) => ({
        id: String(x.id ?? ''),
        asset_id: String(x.asset_id ?? ''),
        version_index: Number(x.version_index ?? 0),
        file_url: String(x.file_url ?? ''),
        mime_type: String(x.mime_type ?? 'image/png'),
        source: String(x.source ?? 'generated'),
        prompt: String(x.prompt ?? ''),
        analysis_text: String(x.analysis_text ?? ''),
        model_id: String(x.model_id ?? ''),
        created_at: x.created_at != null ? String(x.created_at) : undefined,
      })),
  };
}

export const mediaApi = {
  async status(): Promise<MultimodalStatus> {
    const { data } = await axiosInstance.get<MultimodalStatus>('/api/media/status');
    return data;
  },

  async list(workspaceId: string): Promise<MediaAssetSummary[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      '/api/media/assets',
      { params: { workspace_id: workspaceId } },
    );
    return (data.items || []).map((x) => normalizeMediaSummary(x));
  },

  async get(assetId: string): Promise<MediaAssetDetail> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/media/assets/${encodeURIComponent(assetId)}`,
    );
    return normalizeMediaDetail(data);
  },

  async remove(assetId: string): Promise<void> {
    await axiosInstance.delete(`/api/media/assets/${encodeURIComponent(assetId)}`);
  },

  async generate(body: {
    workspace_id: string;
    prompt: string;
    asset_id?: string;
    title?: string;
    size?: string;
  }): Promise<MediaAssetDetail> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/media/generate',
      body,
      { timeout: 180_000 },
    );
    return normalizeMediaDetail(data);
  },

  async analyze(body: {
    asset_id: string;
    prompt: string;
    version_index?: number;
  }): Promise<MediaAssetDetail> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/media/analyze',
      body,
      { timeout: 120_000 },
    );
    return normalizeMediaDetail(data);
  },

  async upload(workspaceId: string, file: File, title?: string): Promise<MediaAssetDetail> {
    const form = new FormData();
    form.append('workspace_id', workspaceId);
    if (title) form.append('title', title);
    form.append('file', file);
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/media/upload',
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    );
    return normalizeMediaDetail(data);
  },
};

function normalizeExperimentPlan(raw: Record<string, unknown>): ExperimentPlan {
  return {
    id: String(raw.id ?? ''),
    workspace_id: String(raw.workspace_id ?? ''),
    research_question: String(raw.research_question ?? ''),
    hypothesis: String(raw.hypothesis ?? ''),
    variables_independent: String(raw.variables_independent ?? ''),
    variables_dependent: String(raw.variables_dependent ?? ''),
    variables_control: String(raw.variables_control ?? ''),
    method: String(raw.method ?? ''),
    data_sources: String(raw.data_sources ?? ''),
    metrics: String(raw.metrics ?? ''),
    baselines: String(raw.baselines ?? ''),
    risks: String(raw.risks ?? ''),
    updated_at: raw.updated_at != null ? String(raw.updated_at) : undefined,
  };
}

export const experimentsApi = {
  async get(workspaceId: string): Promise<ExperimentPlan> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      '/api/experiments',
      { params: { workspace_id: workspaceId } },
    );
    return normalizeExperimentPlan(data);
  },

  async update(
    planId: string,
    patch: Partial<Omit<ExperimentPlan, 'id' | 'workspace_id' | 'updated_at'>>,
  ): Promise<ExperimentPlan> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/experiments/${encodeURIComponent(planId)}`,
      patch,
    );
    return normalizeExperimentPlan(data);
  },

  async aiFill(
    planId: string,
    field: ExperimentPlanField,
    extraInstruction?: string,
  ): Promise<{ field: ExperimentPlanField; suggestion: string }> {
    const { data } = await axiosInstance.post<{ field: ExperimentPlanField; suggestion: string }>(
      `/api/experiments/${encodeURIComponent(planId)}/ai-fill`,
      { field, extra_instruction: extraInstruction },
      { timeout: 180_000 },
    );
    return data;
  },

  async exportToDocument(
    planId: string,
    body: { title?: string; target_doc_id?: string },
  ): Promise<{ doc_id: string; section_id: string; created_doc: boolean }> {
    const { data } = await axiosInstance.post<{
      doc_id: string;
      section_id: string;
      created_doc: boolean;
    }>(`/api/experiments/${encodeURIComponent(planId)}/export-to-document`, body);
    return data;
  },
};

export const multimodalConfigApi = {
  async get(): Promise<MultimodalSettings> {
    const { data } = await axiosInstance.get<MultimodalSettings>('/api/config/multimodal');
    return data;
  },

  async update(payload: {
    provider: string;
    base_url?: string;
    api_key?: string;
    image_model?: string;
    vision_model?: string;
  }): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/multimodal/update',
      payload,
    );
    return data;
  },
};

export const ttsConfigApi = {
  async get(): Promise<TtsSettings> {
    const { data } = await axiosInstance.get<TtsSettings>('/api/config/tts');
    return data;
  },
  async update(payload: {
    provider: string;
    base_url?: string;
    api_key?: string;
    model?: string;
    voice?: string;
  }): Promise<{ success: boolean; message: string }> {
    const { data } = await axiosInstance.post<{ success: boolean; message: string }>(
      '/api/config/tts/update',
      payload,
    );
    return data;
  },
};

export const voiceApi = {
  /** TTS：把文字合成成音频，返回可直接 <audio src> 的 blob URL（mp3 / wav）。 */
  async synthesize(text: string, opts?: { voice?: string; format?: 'mp3' | 'wav' }): Promise<string> {
    const resp = await axiosInstance.post<Blob>(
      '/api/voice/synthesize',
      { text, voice: opts?.voice, format: opts?.format ?? 'mp3' },
      { responseType: 'blob' },
    );
    return URL.createObjectURL(resp.data);
  },
};

export const artifactApi = {
  async get(paperId: string, kind: string): Promise<PaperArtifact | null> {
    try {
      const { data } = await axiosInstance.get<PaperArtifact>(
        `/api/artifacts/papers/${encodeURIComponent(paperId)}/${kind}`,
      );
      return data;
    } catch (e) {
      if ((e as { response?: { status?: number } })?.response?.status === 404) return null;
      throw e;
    }
  },
  async create(paperId: string, kind: string, force = false): Promise<PaperArtifact> {
    const { data } = await axiosInstance.post<PaperArtifact>(
      `/api/artifacts/papers/${encodeURIComponent(paperId)}/${kind}`,
      null,
      { params: { force } },
    );
    return data;
  },
};

export const analysisApi = {
  async create(body: { kind: string; query?: string; topic_id?: string }): Promise<AnalysisRun> {
    const { data } = await axiosInstance.post<AnalysisRun>('/api/analysis', body);
    return data;
  },
  async get(runId: string): Promise<AnalysisRun> {
    const { data } = await axiosInstance.get<AnalysisRun>(`/api/analysis/${runId}`);
    return data;
  },
  async list(kind?: string): Promise<AnalysisRun[]> {
    const { data } = await axiosInstance.get<AnalysisRun[]>('/api/analysis', { params: { kind } });
    return data;
  },
};

export const podcastApi = {
  async get(paperId: string): Promise<Podcast | null> {
    try {
      const { data } = await axiosInstance.get<Podcast>(
        `/api/podcasts/papers/${encodeURIComponent(paperId)}`,
      );
      return data;
    } catch (e) {
      if ((e as { response?: { status?: number } })?.response?.status === 404) return null;
      throw e;
    }
  },
  async create(paperId: string, force = false): Promise<Podcast> {
    const { data } = await axiosInstance.post<Podcast>(
      `/api/podcasts/papers/${encodeURIComponent(paperId)}`,
      null,
      { params: { force } },
    );
    return data;
  },
  // 音频走鉴权，<audio src> 无法带 header → 取 blob 再转 object URL（同 voiceApi）
  async audioObjectUrl(paperId: string): Promise<string> {
    const resp = await axiosInstance.get<Blob>(
      `/api/podcasts/papers/${encodeURIComponent(paperId)}/audio`,
      { responseType: 'blob' },
    );
    return URL.createObjectURL(resp.data);
  },
};

export const citationGraphApi = {
  async get(
    paperId: string,
    opts?: { ref_limit?: number; cite_limit?: number; rel_limit?: number },
  ): Promise<CitationGraph> {
    const { data } = await axiosInstance.get<CitationGraph>(
      `/api/citation-graph/${encodeURIComponent(paperId)}`,
      { params: opts, timeout: 90_000 },
    );
    return data;
  },
  async add(node: {
    title: string;
    doi?: string | null;
    openalex_id?: string;
    year?: number | null;
    authors?: string[];
  }): Promise<{ paper_id: string; task_id: string; status: string }> {
    const { data } = await axiosInstance.post('/api/citation-graph/add', node);
    return data;
  },
};

export const extractionsApi = {
  async list(): Promise<ExtractionTableListItem[]> {
    const { data } = await axiosInstance.get<ExtractionTableListItem[]>('/api/extractions');
    return data;
  },
  async get(id: string): Promise<ExtractionTable> {
    const { data } = await axiosInstance.get<ExtractionTable>(`/api/extractions/${id}`);
    return data;
  },
  async create(payload: {
    name: string;
    paper_ids: string[];
    columns: { name: string; prompt: string }[];
  }): Promise<ExtractionTable> {
    const { data } = await axiosInstance.post<ExtractionTable>('/api/extractions', payload);
    return data;
  },
  async addColumn(id: string, column: { name: string; prompt: string }): Promise<ExtractionTable> {
    const { data } = await axiosInstance.post<ExtractionTable>(
      `/api/extractions/${id}/columns`,
      column,
    );
    return data;
  },
  async rerun(id: string): Promise<ExtractionTable> {
    const { data } = await axiosInstance.post<ExtractionTable>(`/api/extractions/${id}/rerun`, {});
    return data;
  },
  async remove(id: string): Promise<void> {
    await axiosInstance.delete(`/api/extractions/${id}`);
  },
};
