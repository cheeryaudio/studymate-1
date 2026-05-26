// 对话主界面：消息列表、Markdown、模式切换、流式输入与侧栏联动。
import React, { useEffect, useMemo, useRef, useState } from 'react';

import { ChatConversationHeader } from '../components/ChatConversationHeader';
import { StreamOutput } from '../components/StreamOutput';
import { useChatStore } from '../stores/chatStore';
import { toast } from '../stores/toastStore';
import type {
  AgentEvent,
  AgentMode,
  AgentPlan,
  Conversation,
  PaperCandidateBatch,
  RagMeta,
  SearchResult,
  SkillMatchInfo,
  ToolRouteInfo,
} from '../types';
import { C } from '../theme/colors';
import { renderMarkdown } from '../utils/renderMarkdown';

const ASSISTANT_NAME = 'Allen';

const MODE_META: Record<AgentMode, { label: string; desc: string; placeholder: string }> = {
  ask: {
    label: 'Ask',
    desc: `${ASSISTANT_NAME}：科研馆员助手，自动选工具查库、入库、外搜、分析（多步）`,
    placeholder: `跟 ${ASSISTANT_NAME} 说：库里有没有 attention 的论文？帮我把它们向量化…`,
  },
  plan: {
    label: 'Plan',
    desc: `${ASSISTANT_NAME} 先列计划，确认后再执行敏感步骤`,
    placeholder: '描述目标，我先拆成 To-do 再等你确认…',
  },
  agent: {
    label: 'Agent',
    desc: `${ASSISTANT_NAME} 驱动整套系统：下载、分析、RAG、图谱、任务队列`,
    placeholder: '用自然语言说你想做什么，例如：搜 3 篇 RL 论文下载并分析…',
  },
};

const TOOL_LABELS: Record<string, string> = {
  agent_loop: 'Agent 多步编排',
  get_library_overview: '文献库概览',
  list_papers: '列出文献',
  search_local_library: '搜索本地库',
  query_library_rag: 'RAG 语义检索',
  set_rag_top_k: '设置 RAG Top-K',
  search_external_papers: '外网检索候选',
  confirm_pending_downloads: '确认下载',
  queue_paper_download: '排队下载',
  analyze_paper: '分析论文',
  ingest_paper: '入库向量化',
  list_tasks: '查看任务',
  summarize_library: '总结文献库',
  suggest_research_angles: '研究切入点',
  extract_knowledge_graph: '知识图谱抽取',
  run_fulltext_search_pipeline: '检索+流水线',
  ask_rag: '检索本地文献库',
  prepare_download_candidates: '外网检索候选论文',
  general_chat: '一般对话',
};

function SkillMatchBanner({ skill }: { skill: SkillMatchInfo }) {
  const modeLabel = skill.mode === 'playbook' ? '预设流程（免逐步规划）' : '技能指引';
  const steps =
    skill.steps?.length ? skill.steps.join(' → ') : null;
  return (
    <div
      style={{
        marginBottom: 8,
        fontSize: 11,
        color: C.muted,
        lineHeight: 1.45,
      }}
    >
      <span style={{ color: C.ok }}>{modeLabel}</span>
      {' · '}
      <span style={{ color: C.text }}>{skill.name}</span>
      {steps ? <span style={{ display: 'block', marginTop: 2 }}>{steps}</span> : null}
      {skill.description ? (
        <span style={{ display: 'block', marginTop: 2 }}>{skill.description}</span>
      ) : null}
    </div>
  );
}

function ToolRouteBanner({ route }: { route: ToolRouteInfo }) {
  const label = TOOL_LABELS[route.tool] ?? route.tool;
  const via = route.method === 'llm' ? 'LLM 路由' : '关键词回退';
  return (
    <div
      style={{
        marginBottom: 8,
        fontSize: 11,
        color: C.muted,
        lineHeight: 1.45,
      }}
    >
      <span style={{ color: C.accent }}>{via}</span>
      {' → '}
      <span style={{ color: C.text }}>{label}</span>
      {route.reason ? <span style={{ display: 'block', marginTop: 2 }}>{route.reason}</span> : null}
    </div>
  );
}

function RagMetaBanner({ meta }: { meta: RagMeta }) {
  const warn = meta.hits === 0 || meta.vectorized_papers === 0;
  return (
    <div
      style={{
        marginBottom: 10,
        padding: '8px 10px',
        borderRadius: 8,
        fontSize: 12,
        lineHeight: 1.5,
        color: warn ? C.warn : C.muted,
        background: warn ? 'rgba(255, 255, 255, 0.06)' : 'rgba(255, 255, 255, 0.04)',
        border: `1px solid ${warn ? 'rgba(255, 255, 255, 0.22)' : 'rgba(255, 255, 255, 0.12)'}`,
      }}
    >
      {meta.hint}
      {meta.top_k != null ? (
        <div style={{ marginTop: 4, fontSize: 11, color: C.placeholder }}>本次检索 Top-K：{meta.top_k}</div>
      ) : null}
      {meta.error ? <div style={{ marginTop: 4, color: C.err }}>{meta.error}</div> : null}
      {meta.graph_rag ? <GraphRagPanel info={meta.graph_rag} /> : null}
    </div>
  );
}

function GraphRagPanel({ info }: { info: NonNullable<RagMeta['graph_rag']> }) {
  if (!info.used) return null;
  const extracted = info.extracted_terms || [];
  const matched = new Set(info.matched_entities || []);
  const voted = info.voted_papers || [];
  const strategy = info.strategy || 'hybrid';
  const noHit = matched.size === 0 || voted.length === 0;
  return (
    <details
      style={{
        marginTop: 8,
        padding: '8px 10px',
        borderRadius: 8,
        background: 'rgba(80, 120, 200, 0.08)',
        border: '1px solid rgba(120, 160, 220, 0.25)',
        color: C.muted,
      }}
    >
      <summary
        style={{
          cursor: 'pointer',
          fontSize: 12,
          color: C.text,
          listStyle: 'none',
          display: 'flex',
          alignItems: 'center',
          gap: 8,
        }}
      >
        <span style={{ fontSize: 13 }}>🕸️</span>
        <span style={{ fontWeight: 600 }}>GraphRAG 路径</span>
        <span style={{ color: C.muted, fontSize: 11 }}>
          策略 {strategy}
          {noHit
            ? ` · 图谱 0 命中（已降级纯向量）`
            : ` · 抽 ${extracted.length} 词、命中 ${matched.size} 实体、投出 ${voted.length} 篇`}
        </span>
      </summary>
      <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
        {extracted.length > 0 && (
          <div style={{ fontSize: 11, lineHeight: 1.6 }}>
            <span style={{ color: C.placeholder }}>问题里抽出的实体词：</span>
            {extracted.map((t) => {
              const hit = matched.has(t);
              return (
                <span
                  key={t}
                  style={{
                    display: 'inline-block',
                    padding: '1px 8px',
                    margin: '0 4px 2px 0',
                    borderRadius: 999,
                    fontSize: 11,
                    border: `1px solid ${hit ? 'rgba(120,200,150,0.5)' : C.border}`,
                    background: hit ? 'rgba(80,180,120,0.15)' : 'transparent',
                    color: hit ? C.text : C.placeholder,
                  }}
                  title={hit ? '在图谱里命中了' : '没匹配到图谱实体'}
                >
                  {t}
                  {hit ? ' ✓' : ''}
                </span>
              );
            })}
          </div>
        )}
        {voted.length > 0 && (
          <div style={{ fontSize: 11, lineHeight: 1.6 }}>
            <div style={{ color: C.placeholder, marginBottom: 4 }}>
              图谱投票出的论文（多个实体共指 = 强信号）：
            </div>
            {voted.slice(0, 6).map((p, i) => (
              <div
                key={p.paper_id}
                style={{
                  display: 'flex',
                  alignItems: 'baseline',
                  gap: 6,
                  paddingLeft: 8,
                  color: C.text,
                }}
              >
                <span style={{ color: C.muted, minWidth: 14 }}>{i + 1}.</span>
                <span
                  style={{
                    minWidth: 36,
                    color: C.accent,
                    fontFamily: 'ui-monospace, Menlo, monospace',
                    fontSize: 10,
                  }}
                >
                  {p.score.toFixed(2)}
                </span>
                <span style={{ flex: 1, fontSize: 11, color: C.text }}>
                  paper_id={p.paper_id.slice(0, 8)}
                </span>
                <span style={{ color: C.placeholder, fontSize: 10 }}>
                  ← {(p.entities || []).slice(0, 3).join(', ')}
                </span>
              </div>
            ))}
          </div>
        )}
        {info.error && (
          <div style={{ fontSize: 11, color: C.err }}>graph 阶段错误：{info.error}</div>
        )}
      </div>
    </details>
  );
}

const AGENT_EVENTS_PREVIEW = 2;

function sourceCitationLabel(s: SearchResult): string {
  const title = s.title?.trim();
  if (title) return title;
  const filename = s.filename?.trim();
  if (filename) return filename;
  return s.paper_id || '未知文献';
}

function uniqueSourceCitations(sources: SearchResult[]): SearchResult[] {
  const seen = new Set<string>();
  const out: SearchResult[] = [];
  for (const s of sources) {
    const key = s.paper_id || sourceCitationLabel(s);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(s);
  }
  return out;
}

function SourcesBlock({ sources }: { sources: SearchResult[] }) {
  const [showChunks, setShowChunks] = useState(false);
  const citations = useMemo(() => uniqueSourceCitations(sources), [sources]);
  if (!citations.length) return null;

  return (
    <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>检索来源</div>
      <ol
        style={{
          margin: 0,
          paddingLeft: 20,
          display: 'flex',
          flexDirection: 'column',
          gap: 6,
        }}
      >
        {citations.map((s, i) => (
          <li key={`${s.paper_id}-${i}`} style={{ fontSize: 13, color: C.text, lineHeight: 1.45 }}>
            {sourceCitationLabel(s)}
          </li>
        ))}
      </ol>
      {sources.some((s) => s.text.trim()) ? (
        <button
          type="button"
          onClick={() => setShowChunks((v) => !v)}
          style={{
            marginTop: 10,
            border: 'none',
            background: 'transparent',
            color: C.muted,
            cursor: 'pointer',
            fontSize: 12,
            padding: 0,
          }}
        >
          {showChunks ? '收起引用片段' : '查看引用片段'}
        </button>
      ) : null}
      {showChunks ? (
        <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 12 }}>
          {sources.map((s, i) => (
            <div key={`${s.paper_id}-chunk-${i}`}>
              <div style={{ fontSize: 12, color: C.textSecondary, fontWeight: 600, marginBottom: 4 }}>
                {sourceCitationLabel(s)}
              </div>
              <div style={{ fontSize: 12, color: C.muted, lineHeight: 1.5 }}>
                {s.text.slice(0, 200)}
                {s.text.length > 200 ? '…' : ''}
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function ChatModeSelector({
  mode,
  disabled,
  onChange,
}: {
  mode: AgentMode;
  disabled: boolean;
  onChange: (mode: AgentMode) => void;
}) {
  return (
    <div style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap', alignItems: 'center' }}>
      {(Object.keys(MODE_META) as AgentMode[]).map((m) => (
        <button
          key={m}
          type="button"
          disabled={disabled}
          onClick={() => onChange(m)}
          title={MODE_META[m].desc}
          style={{
            padding: '6px 12px',
            borderRadius: 999,
            border: `1px solid ${mode === m ? C.accent : C.border}`,
            background: mode === m ? C.card : 'transparent',
            color: mode === m ? C.text : C.muted,
            cursor: disabled ? 'not-allowed' : 'pointer',
            fontSize: 13,
            fontWeight: mode === m ? 600 : 400,
          }}
        >
          {MODE_META[m].label}
        </button>
      ))}
      <span style={{ color: C.placeholder, fontSize: 12 }}>{MODE_META[mode].desc}</span>
    </div>
  );
}

function ToolCallBlock({ events }: { events: AgentEvent[] }) {
  const [showAll, setShowAll] = useState(false);
  if (!events.length) return null;

  const hasMore = events.length > AGENT_EVENTS_PREVIEW;
  const visible = showAll ? events : events.slice(0, AGENT_EVENTS_PREVIEW);

  return (
    <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {visible.map((e) => (
          <div
            key={e.id}
            style={{
              padding: 9,
              borderRadius: 8,
              border: `1px solid ${C.border}`,
              background: C.card,
              fontSize: 12,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
              <span style={{ color: C.text }}>{e.title || e.event_type}</span>
              <span style={{ color: e.status === 'failed' ? C.err : e.status === 'success' ? C.ok : C.warn }}>
                {e.status}
              </span>
            </div>
            {e.payload?.tool_name ? (
              <div style={{ color: C.muted, marginTop: 4 }}>工具：{String(e.payload.tool_name)}</div>
            ) : null}
          </div>
        ))}
      </div>
      {hasMore ? (
        <button
          type="button"
          onClick={() => setShowAll((v) => !v)}
          style={{
            marginTop: 8,
            border: 'none',
            background: 'transparent',
            color: C.muted,
            cursor: 'pointer',
            fontSize: 12,
            padding: 0,
          }}
        >
          {showAll ? '收起' : `展示全部（${events.length}）`}
        </button>
      ) : null}
    </div>
  );
}

function AgentPlanBlock({
  plan,
  busy,
  onConfirm,
}: {
  plan: AgentPlan;
  busy: boolean;
  onConfirm: () => void;
}) {
  const pending = plan.status === 'pending';
  return (
    <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <div style={{ color: C.text, fontWeight: 600, marginBottom: 8 }}>执行计划</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {plan.steps.map((step, idx) => (
          <div key={step.id} style={{ display: 'flex', gap: 8, color: C.muted, fontSize: 13 }}>
            <span style={{ color: step.status === 'completed' ? C.ok : C.placeholder }}>{idx + 1}.</span>
            <div>
              <div style={{ color: C.text }}>
                {step.title}
                {step.requires_confirmation ? <span style={{ color: C.warn }}>（需确认）</span> : null}
              </div>
              {step.detail ? <div style={{ marginTop: 2 }}>{step.detail}</div> : null}
            </div>
          </div>
        ))}
      </div>
      <button
        type="button"
        disabled={busy || !pending}
        onClick={onConfirm}
        style={{
          marginTop: 10,
          width: '100%',
          border: 'none',
          borderRadius: 10,
          padding: '9px 12px',
          background: pending ? C.accentBtn : C.border,
          color: pending ? C.accentBtnText : C.muted,
          cursor: busy || !pending ? 'not-allowed' : 'pointer',
          fontWeight: 600,
        }}
      >
        {pending ? '确认计划并执行安全步骤' : `计划状态：${plan.status}`}
      </button>
    </div>
  );
}

function PaperCandidateBlock({
  batch,
  busy,
  onCancel,
  onConfirm,
}: {
  batch: PaperCandidateBatch;
  busy: boolean;
  onCancel: (paperId: string) => void;
  onConfirm: () => void;
}) {
  const activeCount = batch.candidates.filter((c) => c.status === 'pending').length;
  return (
    <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <div style={{ color: C.text, fontWeight: 600, marginBottom: 8 }}>
        候选论文（{activeCount}/{batch.candidates.length} 篇待下载）
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {batch.candidates.map((p) => {
          const cancelled = p.status === 'cancelled';
          const queued = p.status === 'queued';
          return (
            <div
              key={p.paper_id}
              style={{
                padding: 10,
                borderRadius: 10,
                border: `1px solid ${C.border}`,
                background: C.card,
                opacity: cancelled ? 0.55 : 1,
              }}
            >
              <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ color: C.text, fontSize: 13, fontWeight: 600, lineHeight: 1.45 }}>
                    {p.title || '(无标题)'}
                  </div>
                  <div style={{ color: C.muted, fontSize: 12, marginTop: 4 }}>
                    {p.authors.length ? p.authors.slice(0, 4).join(', ') : '作者未知'}
                    {p.authors.length > 4 ? ' 等' : ''}
                  </div>
                  <div style={{ color: C.placeholder, fontSize: 11, marginTop: 4 }}>
                    {[p.source, p.arxiv_id ? `arXiv: ${p.arxiv_id}` : null, p.doi ? `DOI: ${p.doi}` : null]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                  {p.abstract ? (
                    <div style={{ color: C.muted, fontSize: 12, marginTop: 6, lineHeight: 1.45 }}>
                      {p.abstract.slice(0, 180)}
                      {p.abstract.length > 180 ? '…' : ''}
                    </div>
                  ) : null}
                  {p.url ? (
                    <a
                      href={p.url}
                      target="_blank"
                      rel="noreferrer"
                      style={{ display: 'inline-block', color: C.accent, fontSize: 12, marginTop: 6 }}
                    >
                      打开来源
                    </a>
                  ) : null}
                </div>
                <button
                  type="button"
                  disabled={busy || cancelled || queued}
                  onClick={() => onCancel(p.paper_id)}
                  style={{
                    border: `1px solid ${C.border}`,
                    background: 'transparent',
                    color: cancelled ? C.placeholder : queued ? C.ok : C.muted,
                    borderRadius: 8,
                    padding: '6px 8px',
                    cursor: busy || cancelled || queued ? 'not-allowed' : 'pointer',
                    whiteSpace: 'nowrap',
                    fontSize: 12,
                  }}
                >
                  {cancelled ? '已取消' : queued ? '已排队' : '取消下载'}
                </button>
              </div>
            </div>
          );
        })}
      </div>
      <button
        type="button"
        disabled={busy || activeCount === 0 || batch.status !== 'pending'}
        onClick={onConfirm}
        style={{
          marginTop: 10,
          width: '100%',
          border: 'none',
          borderRadius: 10,
          padding: '9px 12px',
          background: activeCount > 0 && batch.status === 'pending' ? C.accentBtn : C.border,
          color: activeCount > 0 && batch.status === 'pending' ? C.accentBtnText : C.muted,
          cursor: busy || activeCount === 0 || batch.status !== 'pending' ? 'not-allowed' : 'pointer',
          fontWeight: 600,
        }}
      >
        {batch.status === 'queued' ? '已确认下载' : `确认下载剩余 ${activeCount} 篇文章`}
      </button>
    </div>
  );
}

// 用户消息正文渲染：从末尾抽出连续的 markdown image syntax 单独渲染为缩略图，
// 文字部分用 pre-wrap 保留原样（不走 markdown，避免用户输入的 **xxx** 被误格式化）。
function UserMessageBody({ content }: { content: string }) {
  // 匹配末尾连续多行的 ![any](url)；url 可以是 /static/uploads/... 或 data:image/...
  const re = /(?:\n!\[[^\]]*\]\(([^)]+)\))+$/m;
  const match = content.match(re);
  let textPart = content;
  const urls: string[] = [];
  if (match) {
    textPart = content.slice(0, match.index).trimEnd();
    const all = match[0].matchAll(/!\[[^\]]*\]\(([^)]+)\)/g);
    for (const m of all) {
      if (m[1]) urls.push(m[1]);
    }
  }
  return (
    <>
      {textPart && (
        <span style={{ whiteSpace: 'pre-wrap' }}>{textPart}</span>
      )}
      {urls.length > 0 && (
        <div
          style={{
            display: 'flex',
            gap: 6,
            flexWrap: 'wrap',
            marginTop: textPart ? 8 : 0,
          }}
        >
          {urls.map((u, i) => (
            <a
              key={i}
              href={u}
              target="_blank"
              rel="noopener noreferrer"
              title="点击查看原图"
            >
              <img
                src={u}
                alt={`附图 ${i + 1}`}
                style={{
                  maxWidth: 220,
                  maxHeight: 220,
                  objectFit: 'cover',
                  borderRadius: 6,
                  border: `1px solid ${C.border}`,
                  cursor: 'zoom-in',
                  display: 'block',
                }}
              />
            </a>
          ))}
        </div>
      )}
    </>
  );
}

export function ChatPage() {
  const messages = useChatStore((s) => s.messages);
  const streamingContent = useChatStore((s) => s.streamingContent);
  const streamingSources = useChatStore((s) => s.streamingSources);
  const streamingRagMeta = useChatStore((s) => s.streamingRagMeta);
  const streamingToolRoute = useChatStore((s) => s.streamingToolRoute);
  const streamingSkillMatch = useChatStore((s) => s.streamingSkillMatch);
  const streamingCandidateBatch = useChatStore((s) => s.streamingCandidateBatch);
  const streamingAgentPlan = useChatStore((s) => s.streamingAgentPlan);
  const streamingAgentEvents = useChatStore((s) => s.streamingAgentEvents);
  const streamingThoughts = useChatStore((s) => s.streamingThoughts);
  const isStreaming = useChatStore((s) => s.isStreaming);
  const currentMode = useChatStore((s) => s.currentMode);
  const setMode = useChatStore((s) => s.setMode);
  const takeChatIntent = useChatStore((s) => s.takeChatIntent);
  const sendMessage = useChatStore((s) => s.sendMessage);
  const abortStream = useChatStore((s) => s.abortStream);
  const cancelCandidateDownload = useChatStore((s) => s.cancelCandidateDownload);
  const confirmCandidateDownloads = useChatStore((s) => s.confirmCandidateDownloads);
  const confirmAgentPlan = useChatStore((s) => s.confirmAgentPlan);
  const loadConversations = useChatStore((s) => s.loadConversations);
  const conversations = useChatStore((s) => s.conversations);
  const currentConversationId = useChatStore((s) => s.currentConversationId);
  const [candidateBusyKey, setCandidateBusyKey] = useState<string | null>(null);
  const [planBusyId, setPlanBusyId] = useState<string | null>(null);

  const currentConv = useMemo((): Conversation | null => {
    if (!currentConversationId) return null;
    const row = conversations.find((c) => c.id === currentConversationId);
    if (row) return row;
    const m0 = messages[0];
    const fbTime =
      m0?.conversation_id === currentConversationId ? m0.created_at : '';
    return {
      id: currentConversationId,
      title: '当前会话',
      created_at: fbTime,
      message_count: messages.length,
      updated_at: fbTime,
    };
  }, [conversations, currentConversationId, messages]);

  const [input, setInput] = useState('');
  // 本轮要附给 Allen 的图片：每张是 base64 data URL（data:image/png;base64,...）
  // 发送时连同 message 一起 POST 到 /api/chat/stream，submit 后清空
  const [attachedImages, setAttachedImages] = useState<string[]>([]);

  const bottomRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void loadConversations();
  }, [loadConversations]);

  useEffect(() => {
    const intent = takeChatIntent();
    if (!intent) return;
    setMode(intent.mode);
    setInput(intent.message);
    requestAnimationFrame(() => taRef.current?.focus());
  }, [takeChatIntent, setMode]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, streamingContent, streamingCandidateBatch, streamingAgentPlan, streamingAgentEvents, isStreaming]);

  const onInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value);
    e.target.style.height = 'auto';
    e.target.style.height = `${Math.min(e.target.scrollHeight, 120)}px`;
  };

  // 把 File 转成 base64 data URL；同时校验类型与大小
  const fileToDataUrl = (file: File): Promise<string> =>
    new Promise((resolve, reject) => {
      if (!/^image\/(png|jpeg|jpg|webp|gif)$/i.test(file.type)) {
        reject(new Error(`不支持的图片格式：${file.type || '未知'}`));
        return;
      }
      if (file.size > 5 * 1024 * 1024) {
        reject(new Error(`图片 ${file.name || ''} 超过 5MB（${(file.size / 1024 / 1024).toFixed(1)}MB）`));
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        const r = reader.result;
        if (typeof r !== 'string' || !r.startsWith('data:image/')) {
          reject(new Error('读取图片失败'));
          return;
        }
        resolve(r);
      };
      reader.onerror = () => reject(new Error('读取图片失败'));
      reader.readAsDataURL(file);
    });

  const addImageFiles = async (files: File[]) => {
    if (!files.length) return;
    const remaining = 4 - attachedImages.length;
    if (remaining <= 0) {
      toast.error('最多附 4 张图');
      return;
    }
    const toProcess = files.slice(0, remaining);
    const added: string[] = [];
    for (const f of toProcess) {
      try {
        const url = await fileToDataUrl(f);
        added.push(url);
      } catch (e) {
        toast.error(e instanceof Error ? e.message : '图片处理失败');
      }
    }
    if (added.length) {
      setAttachedImages((prev) => [...prev, ...added]);
    }
  };

  const onAttachClick = () => {
    fileInputRef.current?.click();
  };

  const onFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = ''; // 允许重复选同一文件
    void addImageFiles(files);
  };

  const onPaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const items = Array.from(e.clipboardData?.items ?? []);
    const imgs = items
      .filter((it) => it.kind === 'file' && it.type.startsWith('image/'))
      .map((it) => it.getAsFile())
      .filter((f): f is File => !!f);
    if (imgs.length) {
      e.preventDefault();
      void addImageFiles(imgs);
    }
  };

  const removeAttached = (idx: number) => {
    setAttachedImages((prev) => prev.filter((_, i) => i !== idx));
  };

  const submit = () => {
    const raw = input.trim();
    if (!raw && attachedImages.length === 0) return;

    if (isStreaming) return;
    const t = raw;
    const imgs = attachedImages;
    setInput('');
    setAttachedImages([]);
    if (taRef.current) {
      taRef.current.style.height = 'auto';
    }
    void sendMessage(t, imgs.length ? { images: imgs } : undefined);
  };

  const shortcuts = [
    '帮我下载 3 篇最新 LLM Agent 论文',
    '分析我的文献库里关于 RAG 的内容',
    '帮我设计实验方案',
  ];

  const showEmptyWelcome = messages.length === 0 && !isStreaming;

  const streamBusy = isStreaming;

  const handleStopOrSend = () => {
    if (streamBusy) {
      abortStream();
      return;
    }
    submit();
  };

  const cancelCandidate = async (batchId: string, paperId: string) => {
    const key = `${batchId}:${paperId}`;
    setCandidateBusyKey(key);
    try {
      await cancelCandidateDownload(batchId, paperId);
    } finally {
      setCandidateBusyKey(null);
    }
  };

  const confirmCandidates = async (batchId: string) => {
    const key = `${batchId}:confirm`;
    setCandidateBusyKey(key);
    try {
      await confirmCandidateDownloads(batchId);
    } finally {
      setCandidateBusyKey(null);
    }
  };

  const confirmPlan = async (planId: string) => {
    setPlanBusyId(planId);
    try {
      await confirmAgentPlan(planId);
    } finally {
      setPlanBusyId(null);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <style>{`
        @keyframes sm-blink { 50% { opacity: 0.2; } }
      `}</style>
      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        {currentConversationId && currentConv ? (
          <ChatConversationHeader title={currentConv.title} createdAtIso={currentConv.created_at} />
        ) : null}
        <div
          style={{
            flex: 1,
            overflowY: 'auto',
            padding: 24,
            display: 'flex',
            flexDirection: 'column',
            gap: 12,
            minHeight: 0,
          }}
        >
        {showEmptyWelcome ? (
          <div style={{ margin: 'auto', maxWidth: 520, textAlign: 'center' }}>
            <h1 style={{ fontSize: 22, fontWeight: 600, color: C.text, marginBottom: 8 }}>
              你好，我是 {ASSISTANT_NAME}
            </h1>
            <p style={{ color: C.muted, marginBottom: 24 }}>
              StudyMate 的科研助手。选择 Ask / Plan / Agent，直接说你想完成什么。
            </p>
            <div style={{ display: 'grid', gap: 12, gridTemplateColumns: '1fr' }}>
              {shortcuts.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => void sendMessage(s)}
                  style={{
                    padding: 16,
                    borderRadius: 12,
                    border: `1px solid ${C.border}`,
                    background: C.panel,
                    color: C.text,
                    cursor: 'pointer',
                    textAlign: 'left',
                    fontSize: 14,
                  }}
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <>
            {messages.map((m) => (
              <div
                key={m.id}
                style={{
                  alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                  maxWidth: 'min(760px, 94%)',
                }}
              >
                <div
                  style={{
                    padding: '12px 14px',
                    borderRadius: 12,
                    background: m.role === 'user' ? C.borderStrong : C.panel,
                    color: C.text,
                    border: m.role === 'user' ? 'none' : `1px solid ${C.border}`,
                    fontSize: 14,
                    lineHeight: 1.55,
                  }}
                >
                  {m.role === 'user' ? (
                    <UserMessageBody content={m.content} />
                  ) : (
                    renderMarkdown(m.content)
                  )}
                  {m.role === 'assistant' && m.agent_events?.length ? (
                    <ToolCallBlock events={m.agent_events} />
                  ) : null}
                  {m.role === 'assistant' && m.sources?.length ? (
                    <SourcesBlock sources={m.sources} />
                  ) : null}
                  {m.role === 'assistant' && m.agent_plan ? (
                    <AgentPlanBlock
                      plan={m.agent_plan}
                      busy={planBusyId === m.agent_plan.id}
                      onConfirm={() => void confirmPlan(m.agent_plan!.id)}
                    />
                  ) : null}
                  {m.role === 'assistant' && m.candidate_batch ? (
                    <PaperCandidateBlock
                      batch={m.candidate_batch}
                      busy={candidateBusyKey?.startsWith(`${m.candidate_batch.id}:`) ?? false}
                      onCancel={(paperId) => void cancelCandidate(m.candidate_batch!.id, paperId)}
                      onConfirm={() => void confirmCandidates(m.candidate_batch!.id)}
                    />
                  ) : null}
                </div>
              </div>
            ))}
            {isStreaming && (
              <div style={{ alignSelf: 'flex-start', maxWidth: 'min(720px, 92%)' }}>
                <div
                  style={{
                    padding: '12px 14px',
                    borderRadius: 12,
                    background: C.panel,
                    border: `1px solid ${C.border}`,
                    fontSize: 14,
                    lineHeight: 1.55,
                    color: C.text,
                  }}
                >
                  {streamingThoughts.length ? (
                    <div
                      style={{
                        marginBottom: 8,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 4,
                      }}
                    >
                      {streamingThoughts.map((t) => (
                        <div
                          key={t.id}
                          style={{
                            fontSize: 12,
                            color: C.muted,
                            fontStyle: 'italic',
                            paddingLeft: 8,
                            borderLeft: `2px solid ${C.border}`,
                          }}
                          title={`step ${t.step}`}
                        >
                          💭 {t.text}
                        </div>
                      ))}
                    </div>
                  ) : null}
                  <StreamOutput
                    boxed={false}
                    content=""
                    streamingContent={streamingContent}
                    isStreaming
                    placeholder=""
                  />
                  {streamingSkillMatch ? (
                    <SkillMatchBanner skill={streamingSkillMatch} />
                  ) : null}
                  {streamingToolRoute ? <ToolRouteBanner route={streamingToolRoute} /> : null}
                  {streamingRagMeta ? <RagMetaBanner meta={streamingRagMeta} /> : null}
                  {streamingAgentEvents.length ? <ToolCallBlock events={streamingAgentEvents} /> : null}
                  {streamingAgentPlan ? (
                    <AgentPlanBlock
                      plan={streamingAgentPlan}
                      busy={planBusyId === streamingAgentPlan.id}
                      onConfirm={() => void confirmPlan(streamingAgentPlan.id)}
                    />
                  ) : null}
                  {streamingSources?.length ? <SourcesBlock sources={streamingSources} /> : null}
                  {streamingCandidateBatch ? (
                    <PaperCandidateBlock
                      batch={streamingCandidateBatch}
                      busy={candidateBusyKey?.startsWith(`${streamingCandidateBatch.id}:`) ?? false}
                      onCancel={(paperId) => void cancelCandidate(streamingCandidateBatch.id, paperId)}
                      onConfirm={() => void confirmCandidates(streamingCandidateBatch.id)}
                    />
                  ) : null}
                </div>
              </div>
            )}
          </>
        )}
        <div ref={bottomRef} />
        </div>
      </div>

      <div
        style={{
          borderTop: `1px solid ${C.border}`,
          padding: 16,
          background: C.panel,
        }}
      >
        <ChatModeSelector mode={currentMode} disabled={streamBusy} onChange={setMode} />
        {attachedImages.length > 0 && (
          <div
            style={{
              display: 'flex',
              gap: 8,
              flexWrap: 'wrap',
              marginBottom: 8,
              padding: 8,
              border: `1px dashed ${C.border}`,
              borderRadius: 8,
              background: C.card,
            }}
          >
            {attachedImages.map((url, i) => (
              <div
                key={i}
                style={{ position: 'relative', width: 64, height: 64 }}
              >
                <img
                  src={url}
                  alt={`附图 ${i + 1}`}
                  style={{
                    width: 64,
                    height: 64,
                    objectFit: 'cover',
                    borderRadius: 6,
                    border: `1px solid ${C.border}`,
                  }}
                />
                <button
                  type="button"
                  onClick={() => removeAttached(i)}
                  title="移除"
                  style={{
                    position: 'absolute',
                    top: -6,
                    right: -6,
                    width: 18,
                    height: 18,
                    borderRadius: '50%',
                    border: 'none',
                    background: C.err,
                    color: C.white,
                    cursor: 'pointer',
                    fontSize: 11,
                    lineHeight: '18px',
                    padding: 0,
                  }}
                >
                  ×
                </button>
              </div>
            ))}
            <span style={{ alignSelf: 'center', fontSize: 11, color: C.muted }}>
              {attachedImages.length}/4 张
            </span>
          </div>
        )}
        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end' }}>
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            multiple
            style={{ display: 'none' }}
            onChange={onFileInputChange}
          />
          <button
            type="button"
            onClick={onAttachClick}
            disabled={streamBusy || attachedImages.length >= 4}
            title="附图（也可 Ctrl+V 粘贴）"
            style={{
              padding: '10px 12px',
              borderRadius: 10,
              border: `1px solid ${C.border}`,
              background: C.card,
              color: C.muted,
              cursor: streamBusy || attachedImages.length >= 4 ? 'not-allowed' : 'pointer',
              fontSize: 16,
              minWidth: 44,
            }}
          >
            📎
          </button>
          <textarea
            ref={taRef}
            value={input}
            onChange={onInput}
            onPaste={onPaste}
            disabled={streamBusy}
            placeholder={MODE_META[currentMode].placeholder}
            rows={1}
            style={{
              flex: 1,
              minHeight: 44,
              maxHeight: 120,
              resize: 'none',
              padding: '12px 14px',
              borderRadius: 10,
              border: `1px solid ${C.border}`,
              background: C.card,
              color: C.text,
              fontSize: 14,
              outline: 'none',
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
          />
          <button
            type="button"
            onClick={handleStopOrSend}
            style={{
              padding: '12px 18px',
              borderRadius: 10,
              border: 'none',
              background: streamBusy ? C.err : C.accentBtn,
              color: streamBusy ? C.white : C.accentBtnText,
              cursor: 'pointer',
              fontWeight: 600,
              minWidth: 88,
            }}
          >
            {streamBusy ? '停止' : '发送'}
          </button>
        </div>
      </div>
    </div>
  );
}
