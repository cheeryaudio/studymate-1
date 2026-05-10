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

export interface Task {
  id: string;
  task_type: 'search' | 'download' | 'analyze' | 'preprocess' | 'vectorize';
  status: 'pending' | 'running' | 'success' | 'failed';
  input_data?: Record<string, unknown>;
  output_data?: Record<string, unknown>;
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
}

export interface Message {
  id: string;
  conversation_id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  created_at: string;
  /** 仅来自流式 chat 的文献引用，历史接口无此字段 */
  sources?: SearchResult[];
}

export interface ResearchAngle {
  title: string;
  background: string;
  research_question: string;
  experiment_design: string;
}

export interface SSEEvent {
  type: 'token' | 'done' | 'error' | 'sources';
  content: string | SearchResult[];
}

export interface Conversation {
  id: string;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export type ChatMode = 'chat' | 'search' | 'analyze' | 'research';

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
