// 对话主界面：消息列表、Markdown、模式切换、流式输入与侧栏联动。
import React, { useEffect, useMemo, useRef, useState } from 'react';

import { ChatConversationHeader } from '../components/ChatConversationHeader';
import { StreamOutput } from '../components/StreamOutput';
import { useChatStore } from '../stores/chatStore';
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
    </div>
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
      <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>参考文献</div>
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

  const bottomRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);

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

  const submit = () => {
    const raw = input.trim();
    if (!raw) return;

    if (isStreaming) return;
    const t = raw;
    setInput('');
    if (taRef.current) {
      taRef.current.style.height = 'auto';
    }
    void sendMessage(t);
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
              ScholarMind 的科研助手。选择 Ask / Plan / Agent，直接说你想完成什么。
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
                    <span style={{ whiteSpace: 'pre-wrap' }}>{m.content}</span>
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
        <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end' }}>
          <textarea
            ref={taRef}
            value={input}
            onChange={onInput}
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
