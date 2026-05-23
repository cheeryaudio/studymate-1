// 与后端对齐的领域类型与 API 响应（部分字段在前端做规范化）。

export type PaperStatus =
  | 'found'
  | 'downloading'
  | 'downloaded'
  | 'analyzing'
  | 'pending_review'
  | 'rejected'
  | 'preprocessing'
  | 'pending_vectorize'
  | 'vectorized';

export interface Paper {
  id: string;
  title: string;
  authors: string[];
  abstract: string;
  doi?: string;
  arxiv_id?: string;
  url?: string;
  source: string;
  local_path?: string;
  status: PaperStatus;
  relevance_score?: number;
  analysis_summary?: string;
  created_at: string;
  updated_at: string;
}

export type TranslateMode = 'free' | 'llm';

export type FreeTranslateProvider = 'google' | 'bing' | 'baidu' | 'libretranslate';

export interface RagRerankSettings {
  use_rerank: boolean;
}

export interface RagSettings {
  use_rerank: boolean;
  top_k: number;
  top_k_min: number;
  top_k_max: number;
}

export interface TranslationSettings {
  provider: FreeTranslateProvider;
  libretranslate_base_url: string;
  libretranslate_api_key_configured: boolean;
  libretranslate_api_key_preview?: string;
  baidu_app_id_configured: boolean;
  baidu_app_id_preview?: string;
  baidu_secret_configured: boolean;
}

export interface PaperText {
  paper_id: string;
  title: string;
  content: string;
  char_count: number;
  has_references_truncated: boolean;
}

export interface PaperTranslation {
  paper_id: string;
  status: 'pending' | 'running' | 'done' | 'failed';
  source_lang: string;
  target_lang: string;
  mode: TranslateMode;
  content?: string;
  char_count?: number;
  error_message?: string;
  updated_at?: string;
}

export interface TranslateSelectionResult {
  source_text: string;
  translated_text: string;
  source_lang: string;
  target_lang: string;
  mode: TranslateMode;
}

export interface Task {
  id: string;
  task_type: 'search' | 'download' | 'analyze' | 'preprocess' | 'vectorize' | 'graph';
  status: 'pending' | 'running' | 'success' | 'failed';
  input_data?: Record<string, unknown>;
  output_data?: {
    download?: {
      phase?: string;
      downloaded_bytes?: number;
      total_bytes?: number | null;
      percent?: number | null;
    };
  } & Record<string, unknown>;
  error_message?: string;
  related_paper_id?: string;
  created_at: string;
  started_at?: string;
  finished_at?: string;
}

export interface SearchResult {
  paper_id: string;
  text: string;
  score: number;
  title?: string;
  /** 文献库本地 PDF 文件名（无标题时用于引用展示） */
  filename?: string;
}

/** 对话 RAG 检索状态（SSE rag_meta） */
export interface ToolRouteInfo {
  tool: string;
  method: 'llm' | 'keyword' | 'keyword_fallback' | string;
  reason?: string;
  confidence?: number;
}

/** 预设技能匹配（SSE skill_match） */
export interface SkillMatchInfo {
  skill_id: string;
  name: string;
  description?: string;
  mode: 'playbook' | 'guide' | string;
  matched_triggers?: string[];
  steps?: string[];
}

export interface RagMeta {
  hits: number;
  vectorized_papers: number;
  total_papers: number;
  used_fallback: boolean;
  embed_ok?: boolean;
  search_ok?: boolean;
  rerank_ok?: boolean;
  top_k?: number;
  hint: string;
  error?: string;
}

export interface PaperCandidate {
  id: string;
  paper_id: string;
  status: 'pending' | 'cancelled' | 'queued';
  task_id?: string;
  title: string;
  authors: string[];
  abstract?: string;
  doi?: string;
  arxiv_id?: string;
  url?: string;
  source?: string;
  relevance_score?: number;
}

export interface PaperCandidateBatch {
  id: string;
  conversation_id: string;
  assistant_message_id: string;
  query: string;
  status: 'pending' | 'queued' | 'empty';
  candidates: PaperCandidate[];
}

export type AgentMode = 'ask' | 'plan' | 'agent';

export interface AgentTodoItem {
  id: string;
  title: string;
  detail?: string;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
  tool_name?: string;
  requires_confirmation: boolean;
}

export interface AgentPlan {
  id: string;
  conversation_id: string;
  assistant_message_id: string;
  mode: 'plan';
  goal: string;
  status: 'pending' | 'approved' | 'completed' | 'failed';
  steps: AgentTodoItem[];
}

export interface AgentEvent {
  id: string;
  event_type: 'tool_call' | 'tool_result' | 'confirmation_required';
  title: string;
  status: 'pending' | 'running' | 'success' | 'failed';
  payload: Record<string, unknown>;
  created_at?: string;
}

export interface Message {
  id: string;
  conversation_id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  created_at: string;
  /** 仅来自流式 chat 的文献引用，历史接口无此字段 */
  sources?: SearchResult[];
  candidate_batch?: PaperCandidateBatch;
  agent_plan?: AgentPlan;
  agent_events?: AgentEvent[];
}

export interface ResearchAngle {
  title: string;
  background: string;
  research_question: string;
  experiment_design: string;
}

export interface SSEEvent {
  type:
    | 'token'
    | 'done'
    | 'error'
    | 'sources'
    | 'paper_candidates'
    | 'agent_plan'
    | 'todo_update'
    | 'tool_call'
    | 'tool_result'
    | 'confirmation_required';
  content: string | SearchResult[] | PaperCandidateBatch | AgentPlan | AgentEvent;
}

export interface Conversation {
  id: string;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export type ChatMode = AgentMode;

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface TaskCreateResponse {
  task_id: string;
  status: string;
}

export type ProviderConnectionMode = 'official_api' | 'custom_gateway';

export interface ProviderConfig {
  provider: string;
  model: string;
  base_url: string | null;
  key_configured: boolean;
  api_key_preview?: string | null;
  /** 后端实际发起请求使用的 Base URL（含 DeepSeek/OpenAI 等默认值） */
  effective_api_base?: string | null;
  connection_mode?: ProviderConnectionMode;
}

export interface ProvidersStatus {
  llm: ProviderConfig;
  embed: ProviderConfig;
  rerank: ProviderConfig;
}

export interface SystemStats {
  papers: {
    total: number;
    by_status: Record<string, number>;
  };
  tasks: {
    total: number;
    pending: number;
    running: number;
    success: number;
    failed: number;
  };
  vector_store: {
    available: boolean;
    collection: string;
    points_count: number;
  };
  conversations: {
    total: number;
  };
}

export interface ReadinessCheckItem {
  id: string;
  label: string;
  ok: boolean;
  required?: boolean;
  detail?: string | null;
  latency_ms?: number | null;
}

export interface ReadinessResponse {
  ready: boolean;
  checks: ReadinessCheckItem[];
}

export type { EntityDetail, GraphData, GraphEntityType, GraphLink, GraphNode } from './graph';
