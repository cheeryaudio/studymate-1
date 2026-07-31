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
  min_score: number;
}

// Agent 行为
export interface AgentSettings {
  max_steps: number;
  max_steps_deep: number;
  use_skills: boolean;
  skill_playbook: boolean;
  search_relevance_gate: boolean;
  search_relevance_threshold: number;
}

// 长期记忆注入
export interface MemorySettings {
  inject_top_k: number;
  inject_min_score: number;
}

// 外搜配置
export type WebSearchProvider = 'auto' | 'searxng' | 'ddg';
export interface WebSearchSettings {
  provider: WebSearchProvider;
  searxng_url: string;
  semantic_scholar_api_key_configured: boolean;
  semantic_scholar_api_key_preview?: string | null;
}
export interface WebSearchSettingsUpdate {
  provider?: WebSearchProvider;
  searxng_url?: string;
  semantic_scholar_api_key?: string;
}

// 文献检索源：Google Scholar（经 SerpApi，用户自带 key）
export interface LiteratureSearchSettings {
  google_scholar_enabled: boolean;
  serpapi_key_configured: boolean;
  serpapi_key_preview?: string | null;
}
export interface LiteratureSearchSettingsUpdate {
  google_scholar_enabled?: boolean;
  serpapi_key?: string;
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

export interface TranslationSegment {
  index: number;
  page: number;
  source: string;
  translated: string;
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
  segments?: TranslationSegment[] | null;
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
  status: 'pending' | 'running' | 'retrying' | 'success' | 'failed';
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
  retry_count?: number;
  next_retry_at?: string;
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
  /** 片段所在 PDF 页码（来自向量库 payload）；用于引用溯源跳转高亮，元数据回退时可能为空 */
  page?: number | null;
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

export interface GraphRagVotedPaper {
  paper_id: string;
  score: number;
  entities: string[];
}

export interface GraphRagInfo {
  strategy: 'vector' | 'graph' | 'hybrid' | string;
  used: boolean;
  extracted_terms?: string[];
  matched_entities?: string[];
  voted_papers?: GraphRagVotedPaper[];
  error?: string;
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
  graph_rag?: GraphRagInfo;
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

/** 已保存的 LLM 模型预设（按供应商区分，可一键切换为账户当前模型） */
export interface LLMPreset {
  id: string;
  name: string;
  provider: string;
  model: string;
  base_url?: string | null;
  connection_mode: ProviderConnectionMode;
  key_configured: boolean;
  api_key_preview?: string | null;
  is_active: boolean;
}

export interface LLMPresetList {
  items: LLMPreset[];
  active_id: string | null;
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

export type WorkspacePaperRole = 'reference' | 'baseline' | 'related' | 'cited';

export interface WorkspacePaper {
  paper_id: string;
  title: string;
  status: PaperStatus | string;
  role: WorkspacePaperRole;
  note: string;
  added_at?: string;
}

export interface Workspace {
  id: string;
  name: string;
  description: string;
  research_question: string;
  chat_conversation_id?: string | null;
  paper_count: number;
  created_at?: string;
  updated_at?: string;
}

export interface WorkspaceDetail extends Workspace {
  papers: WorkspacePaper[];
}

export type AnnotationColor =
  | 'yellow'
  | 'green'
  | 'blue'
  | 'red'
  | 'purple'
  | 'gray';

export type SectionKind =
  | 'abstract'
  | 'intro'
  | 'related'
  | 'body'
  | 'discussion'
  | 'acknowledgement'
  | 'references'
  | 'custom';

export interface DocumentSection {
  id: string;
  kind: SectionKind | string;
  title: string;
  order_index: number;
  content: string;
  updated_at?: string;
}

export interface DocumentCitation {
  id: string;
  paper_id: string;
  number: number;
  title: string;
  authors: string[];
  year?: number | null;
  arxiv_id?: string | null;
  doi?: string | null;
}

export interface PaperDocument {
  id: string;
  workspace_id: string;
  title: string;
  sections: DocumentSection[];
  citations: DocumentCitation[];
  created_at?: string;
  updated_at?: string;
}

export interface DocumentSummary {
  id: string;
  workspace_id: string;
  title: string;
  section_count: number;
  citation_count: number;
  updated_at?: string;
}

export interface CitationCandidate {
  paper_id: string;
  score: number;
  title: string;
  authors: string[];
  year?: number | null;
  arxiv_id?: string | null;
  doi?: string | null;
  matched_text: string;
  in_workspace: boolean;
}

export type ExperimentPlanField =
  | 'research_question'
  | 'hypothesis'
  | 'variables_independent'
  | 'variables_dependent'
  | 'variables_control'
  | 'method'
  | 'data_sources'
  | 'metrics'
  | 'baselines'
  | 'risks';

export interface ExperimentPlan {
  id: string;
  workspace_id: string;
  research_question: string;
  hypothesis: string;
  variables_independent: string;
  variables_dependent: string;
  variables_control: string;
  method: string;
  data_sources: string;
  metrics: string;
  baselines: string;
  risks: string;
  updated_at?: string;
}

export interface MediaVersion {
  id: string;
  asset_id: string;
  version_index: number;
  file_url: string;
  mime_type: string;
  source: 'generated' | 'edited' | 'uploaded' | 'analyzed' | string;
  prompt: string;
  analysis_text: string;
  model_id: string;
  created_at?: string;
}

export interface MediaAssetSummary {
  id: string;
  workspace_id: string;
  kind: 'image' | string;
  title: string;
  prompt: string;
  latest_version_index: number;
  version_count: number;
  created_at?: string;
  updated_at?: string;
}

export interface MediaAssetDetail extends MediaAssetSummary {
  versions: MediaVersion[];
}

export interface MultimodalStatus {
  ready: boolean;
  provider: string;
  image_model: string;
  vision_model: string;
  key_configured: boolean;
  base_url?: string | null;
  llm_fallback_available: boolean;
  using_fallback: boolean;
}

export interface MultimodalSettings {
  provider: string;
  image_model: string;
  vision_model: string;
  base_url: string;
  key_configured: boolean;
  api_key_preview?: string | null;
  ready: boolean;
}

export interface TtsSettings {
  provider: string;
  base_url: string;
  model: string;
  voice: string;
  key_configured: boolean;
  api_key_preview?: string | null;
  ready: boolean;
}

export interface Annotation {
  id: string;
  paper_id: string;
  workspace_id?: string | null;
  page: number;
  selection_text: string;
  occurrence_index: number;
  color: AnnotationColor;
  note: string;
  created_at?: string;
  updated_at?: string;
}

// ---------------- 学习产物（思维导图/闪卡/测验） ----------------

export type ArtifactKind = 'mindmap' | 'flashcards' | 'quiz';
export type ArtifactStatus = 'pending' | 'running' | 'done' | 'failed';

export interface MindmapNode {
  title: string;
  children?: MindmapNode[];
}
export interface Flashcard {
  front: string;
  back: string;
}
export interface QuizQuestion {
  question: string;
  options: string[];
  answer: number;
  explanation?: string;
}

export interface PaperArtifact {
  paper_id: string;
  kind: ArtifactKind;
  status: ArtifactStatus;
  content: MindmapNode | Flashcard[] | QuizQuestion[] | null;
  error_message?: string | null;
  updated_at?: string | null;
}

// ---------------- 研究分析（共识/空白） ----------------

export type AnalysisKind = 'consensus' | 'gap';
export type AnalysisStatus = 'pending' | 'running' | 'done' | 'failed';
export type Stance = 'support' | 'oppose' | 'neutral' | 'unclear';

export interface ConsensusResult {
  meter: { support: number; oppose: number; neutral: number; unclear: number };
  summary: string;
  papers: { paper_id: string; title: string; stance: Stance; reason: string }[];
}
export interface GapResult {
  summary: string;
  gaps: { title: string; detail: string }[];
}

export interface AnalysisRun {
  id: string;
  kind: AnalysisKind;
  query: string;
  status: AnalysisStatus;
  result: ConsensusResult | GapResult | null;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
}

// ---------------- 论文播客讲解 ----------------

export type PodcastStatus = 'pending' | 'running' | 'done' | 'failed';

export interface PodcastTurn {
  speaker: string;
  text: string;
}

export interface Podcast {
  paper_id: string;
  status: PodcastStatus;
  script: PodcastTurn[];
  has_audio: boolean;
  error_message?: string | null;
  updated_at?: string | null;
}

// ---------------- 引文网络图谱 ----------------

export type CitationRelation = 'seed' | 'reference' | 'citation' | 'related';

export interface CitationNode {
  openalex_id: string;
  title: string;
  year?: number | null;
  authors: string[];
  doi?: string | null;
  cited_by_count: number;
  /** 主关系；一个节点可能同时是 A 的参考、B 的被引，全部记在 relations */
  relation: CitationRelation;
  relations?: string[];
  in_library: boolean;
  paper_id?: string | null;
  /** 主种子或用户展开出来的种子 */
  is_seed?: boolean;
  venue?: string | null;
  abstract?: string | null;
  /** 开放获取全文/PDF 直链 */
  oa_url?: string | null;
  work_type?: string | null;
  ref_count?: number;
}

/** similar = 节点间内容相似（文献耦合 + 共被引），其余为真实引用关系 */
export type CitationEdgeType = 'reference' | 'citation' | 'related' | 'similar';

export interface CitationEdge {
  source: string;
  target: string;
  type: CitationEdgeType | string;
  weight?: number;
  coupling?: number | null;
  cocitation?: number | null;
}

export interface SeedCandidate {
  openalex_id: string;
  title: string;
  year?: number | null;
  authors: string[];
  doi?: string | null;
  cited_by_count: number;
  score: number;
}

export interface CitationGraph {
  seed_id: string;
  seed: CitationNode;
  seed_ids?: string[];
  nodes: CitationNode[];
  edges: CitationEdge[];
  /** 种子解析可信度：DOI 命中 = 1.0；标题回退为相似度 */
  seed_confidence?: number;
  seed_resolved_by?: 'explicit' | 'doi' | 'title' | 'none';
  seed_candidates?: SeedCandidate[];
}

export interface CitationBatchAddResult {
  openalex_id?: string | null;
  title: string;
  ok: boolean;
  paper_id?: string | null;
  task_id?: string | null;
  error?: string | null;
}

export interface CitationBatchAddOut {
  added: number;
  failed: number;
  results: CitationBatchAddResult[];
}

// ---------------- 结构化抽取表 ----------------

export type ExtractionStatus = 'pending' | 'running' | 'done' | 'failed' | 'partial';

export interface ExtractionColumn {
  key: string;
  name: string;
  prompt: string;
}

export interface ExtractionEvidence {
  text: string;
  paper_id: string;
  score: number;
}

export interface ExtractionCell {
  paper_id: string;
  column_key: string;
  value?: string | null;
  evidence?: ExtractionEvidence[] | null;
  status: ExtractionStatus;
  error_message?: string | null;
  updated_at?: string | null;
}

export interface ExtractionTableListItem {
  id: string;
  name: string;
  paper_count: number;
  column_count: number;
  status: ExtractionStatus;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExtractionTable {
  id: string;
  name: string;
  paper_ids: string[];
  columns: ExtractionColumn[];
  status: ExtractionStatus;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
  cells_total: number;
  cells_done: number;
  cells_failed: number;
  cells: ExtractionCell[];
}




/** 研究任务摘要：一次对话攒下来的论文 / 草稿 / 素材计数。 */
export interface ResearchTaskSummary {
  id: string;
  name: string;
  research_question: string;
  paper_count: number;
  document_count: number;
  media_count: number;
  updated_at: string | null;
}
