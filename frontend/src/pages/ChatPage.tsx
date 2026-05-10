// 对话主界面：消息列表、Markdown、模式切换、流式输入与侧栏联动。
import React, { useEffect, useMemo, useRef, useState } from 'react';

import { ChatConversationHeader } from '../components/ChatConversationHeader';
import { StreamOutput } from '../components/StreamOutput';
import { useLayoutShell } from '../components/Layout';
import { researchApi, tasksApi } from '../api/client';
import { useChatStore } from '../stores/chatStore';
import { usePapersStore } from '../stores/papersStore';
import type { ChatMode, Conversation, Paper, SearchResult, Task } from '../types';
import { renderMarkdown } from '../utils/renderMarkdown';

const C = {
  bg: '#0f1117',
  panel: '#1a1d27',
  card: '#242736',
  border: '#2d3148',
  text: '#e2e8f0',
  muted: '#94a3b8',
  placeholder: '#4a5568',
  accent: '#6366f1',
  ok: '#10b981',
  warn: '#f59e0b',
  err: '#ef4444',
};

const PLACEHOLDERS: Record<ChatMode, string> = {
  chat: '输入消息，Enter 发送，Shift+Enter 换行…',
  search: '输入研究关键词，我来帮你找文献…',
  analyze: '描述你想分析的文献或问题…',
  research: '输入研究主题或假设，生成切入点建议…',
};

function SourcesBlock({ sources }: { sources: SearchResult[] }) {
  const [open, setOpen] = useState(false);
  return (
    <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        style={{
          border: 'none',
          background: 'transparent',
          color: C.muted,
          cursor: 'pointer',
          fontSize: 13,
          padding: 0,
          display: 'flex',
          alignItems: 'center',
          gap: 6,
        }}
      >
        📎 引用来源 ({sources.length}) {open ? '▼' : '▶'}
      </button>
      {open ? (
        <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 12 }}>
          {sources.map((s, i) => (
            <div key={`${s.paper_id}-${i}`}>
              <div style={{ height: 6, borderRadius: 3, background: '#2d3148', overflow: 'hidden', marginBottom: 6 }}>
                <div
                  style={{
                    height: '100%',
                    width: `${Math.min(Math.max(s.score, 0), 1) * 100}%`,
                    background: C.accent,
                    borderRadius: 3,
                  }}
                />
              </div>
              <div style={{ fontSize: 12, color: C.muted }}>{s.text.slice(0, 80)}{s.text.length > 80 ? '…' : ''}</div>
              <div style={{ fontSize: 11, color: C.placeholder, marginTop: 4 }}>{s.paper_id}</div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function ChatRightPanel() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const pendingPapers = usePapersStore((s) => s.pendingPapers);
  const loadPending = usePapersStore((s) => s.loadPendingPapers);
  const updatePaperStatus = usePapersStore((s) => s.updatePaperStatus);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const t = await tasksApi.getTasks({ limit: 5 });
        if (alive) setTasks(t);
      } catch {
        if (alive) setTasks([]);
      }
      try {
        await loadPending();
      } catch {
        /* ignore */
      }
    };
    void tick();
    const id = window.setInterval(() => void tick(), 3000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [loadPending]);

  const taskIcon = (st: Task['status']) => {
    if (st === 'pending') return '⏳';
    if (st === 'running') return '▶';
    if (st === 'success') return '✓';
    return '✗';
  };

  return (
    <div style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 16 }}>
      <section>
        <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>任务动态</div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {tasks.length === 0 ? (
            <div style={{ fontSize: 13, color: C.placeholder }}>暂无任务</div>
          ) : (
            tasks.map((t) => (
              <div
                key={t.id}
                style={{
                  padding: 10,
                  borderRadius: 8,
                  background: C.card,
                  border: `1px solid ${C.border}`,
                  fontSize: 12,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: C.text }}>{t.task_type}</span>
                  <span>{taskIcon(t.status)}</span>
                </div>
                <div style={{ color: C.muted, marginTop: 4 }}>
                  {t.status === 'running' ? (
                    <div
                      style={{
                        height: 3,
                        borderRadius: 2,
                        background: `linear-gradient(90deg, ${C.accent}, transparent)`,
                        animation: 'sm-progress 1.2s ease infinite',
                      }}
                    />
                  ) : (
                    t.status
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      </section>

      <section>
        <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>待定文献</div>
        {pendingPapers.length === 0 ? (
          <div style={{ fontSize: 13, color: C.placeholder }}>暂无待定</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {pendingPapers.map((p: Paper) => (
              <div
                key={p.id}
                style={{
                  padding: 10,
                  borderRadius: 8,
                  background: C.card,
                  border: `1px solid ${C.border}`,
                }}
              >
                <div
                  style={{
                    fontSize: 13,
                    color: C.text,
                    marginBottom: 6,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  title={p.title}
                >
                  {p.title || '(无标题)'}
                </div>
                <div style={{ fontSize: 11, color: C.muted, marginBottom: 8 }}>
                  评分: {p.relevance_score != null ? p.relevance_score.toFixed(2) : '—'}
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    style={btnPrimary}
                    onClick={() => void updatePaperStatus(p.id, 'preprocessing')}
                  >
                    确认
                  </button>
                  <button
                    type="button"
                    style={btnGhost}
                    onClick={() => void updatePaperStatus(p.id, 'rejected')}
                  >
                    拒绝
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section style={{ fontSize: 11, color: C.placeholder }}>
        快捷：在文献库可批量管理；此处轮询每 3s 刷新。
      </section>
    </div>
  );
}

const btnPrimary: React.CSSProperties = {
  flex: 1,
  padding: '6px 8px',
  borderRadius: 6,
  border: 'none',
  background: C.accent,
  color: '#fff',
  cursor: 'pointer',
  fontSize: 12,
};

const btnGhost: React.CSSProperties = {
  flex: 1,
  padding: '6px 8px',
  borderRadius: 6,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 12,
};

export function ChatPage() {
  const { setRightPanel } = useLayoutShell();
  const messages = useChatStore((s) => s.messages);
  const streamingContent = useChatStore((s) => s.streamingContent);
  const streamingSources = useChatStore((s) => s.streamingSources);
  const isStreaming = useChatStore((s) => s.isStreaming);
  const currentMode = useChatStore((s) => s.currentMode);
  const sendMessage = useChatStore((s) => s.sendMessage);
  const setMode = useChatStore((s) => s.setMode);
  const abortStream = useChatStore((s) => s.abortStream);
  const loadConversations = useChatStore((s) => s.loadConversations);
  const conversations = useChatStore((s) => s.conversations);
  const currentConversationId = useChatStore((s) => s.currentConversationId);

  const currentConv = useMemo((): Conversation | null => {
    if (!currentConversationId || currentMode === 'research') return null;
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
  }, [conversations, currentConversationId, currentMode, messages]);

  const [input, setInput] = useState('');
  const [researchMessages, setResearchMessages] = useState<
    { role: 'user' | 'assistant'; content: string }[]
  >([]);
  const [researchStreaming, setResearchStreaming] = useState('');
  const [researchBusy, setResearchBusy] = useState(false);
  const researchBufRef = useRef('');
  const researchAbortRef = useRef<AbortController | null>(null);

  const bottomRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    void loadConversations();
  }, [loadConversations]);

  useEffect(() => {
    setRightPanel(<ChatRightPanel />);
    return () => setRightPanel(null);
  }, [setRightPanel]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, streamingContent, isStreaming, researchMessages, researchStreaming, researchBusy]);

  const onInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value);
    e.target.style.height = 'auto';
    e.target.style.height = `${Math.min(e.target.scrollHeight, 120)}px`;
  };

  const submitResearch = (t: string) => {
    researchAbortRef.current?.abort();
    researchBufRef.current = '';
    setResearchStreaming('');
    setResearchBusy(true);
    setResearchMessages((prev) => [...prev, { role: 'user', content: t }]);
    researchAbortRef.current = researchApi.suggestAngles(
      t,
      (chunk) => {
        researchBufRef.current += chunk;
        setResearchStreaming(researchBufRef.current);
      },
      () => {
        const full = researchBufRef.current;
        setResearchMessages((prev) => [...prev, { role: 'assistant', content: full }]);
        researchBufRef.current = '';
        setResearchStreaming('');
        setResearchBusy(false);
        researchAbortRef.current = null;
      },
      (msg) => {
        setResearchMessages((prev) => [
          ...prev,
          { role: 'assistant', content: `抱歉，请求失败：${msg}` },
        ]);
        researchBufRef.current = '';
        setResearchStreaming('');
        setResearchBusy(false);
        researchAbortRef.current = null;
      },
    );
  };

  const submit = () => {
    const raw = input.trim();
    if (!raw) return;

    if (currentMode === 'research') {
      if (researchBusy) return;
      const t = raw;
      setInput('');
      if (taRef.current) taRef.current.style.height = 'auto';
      submitResearch(t);
      return;
    }

    if (isStreaming) return;
    const t = raw;
    setInput('');
    if (taRef.current) {
      taRef.current.style.height = 'auto';
    }
    void sendMessage(t);
  };

  const shortcuts = [
    '搜索最新 LLM 论文',
    '分析我的文献库',
    '帮我设计实验方案',
  ];

  const showEmptyWelcome =
    currentMode === 'research'
      ? researchMessages.length === 0 && !researchBusy
      : messages.length === 0 && !isStreaming;

  const streamBusy = currentMode === 'research' ? researchBusy : isStreaming;

  const handleStopOrSend = () => {
    if (streamBusy) {
      if (currentMode === 'research') {
        researchAbortRef.current?.abort();
        researchAbortRef.current = null;
        researchBufRef.current = '';
        setResearchStreaming('');
        setResearchBusy(false);
      } else {
        abortStream();
      }
      return;
    }
    submit();
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <style>{`
        @keyframes sm-blink { 50% { opacity: 0.2; } }
        @keyframes sm-progress { 0% { transform: translateX(-40%); } 100% { transform: translateX(120%); } }
      `}</style>
      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        {currentMode !== 'research' && currentConversationId && currentConv ? (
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
              欢迎使用 ScholarMind
            </h1>
            <p style={{ color: C.muted, marginBottom: 24 }}>
              {currentMode === 'research'
                ? '输入研究主题，获取基于向量库的切入点建议；也可前往「研究助手」页使用更多工具。'
                : '选择左侧会话或新建对话，开始你的研究辅助流程。'}
            </p>
            {currentMode !== 'research' ? (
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
            ) : null}
          </div>
        ) : (
          <>
            {currentMode === 'research'
              ? researchMessages.map((m, idx) => (
                  <div
                    key={`r-${idx}-${m.role}`}
                    style={{
                      alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                      maxWidth: 'min(720px, 92%)',
                    }}
                  >
                    <div
                      style={{
                        padding: '12px 14px',
                        borderRadius: 12,
                        background: m.role === 'user' ? C.accent : C.panel,
                        color: m.role === 'user' ? '#fff' : C.text,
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
                    </div>
                  </div>
                ))
              : messages.map((m) => (
                  <div
                    key={m.id}
                    style={{
                      alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                      maxWidth: 'min(720px, 92%)',
                    }}
                  >
                    <div
                      style={{
                        padding: '12px 14px',
                        borderRadius: 12,
                        background: m.role === 'user' ? C.accent : C.panel,
                        color: m.role === 'user' ? '#fff' : C.text,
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
                      {m.role === 'assistant' && m.sources?.length ? (
                        <SourcesBlock sources={m.sources} />
                      ) : null}
                    </div>
                  </div>
                ))}
            {currentMode !== 'research' && isStreaming && (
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
                  {streamingSources?.length ? <SourcesBlock sources={streamingSources} /> : null}
                </div>
              </div>
            )}
            {currentMode === 'research' && researchBusy && (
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
                    streamingContent={researchStreaming}
                    isStreaming
                    placeholder=""
                  />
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
        <div style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
          {(
            [
              ['chat', '💬 对话'],
              ['search', '🔍 搜索文献'],
              ['analyze', '📊 分析'],
              ['research', '🧪 研究助手'],
            ] as const
          ).map(([mode, label]) => (
            <button
              key={mode}
              type="button"
              onClick={() => setMode(mode)}
              style={{
                padding: '6px 12px',
                borderRadius: 8,
                border: `1px solid ${currentMode === mode ? C.accent : C.border}`,
                background: currentMode === mode ? '#242736' : 'transparent',
                color: currentMode === mode ? C.text : C.muted,
                cursor: 'pointer',
                fontSize: 13,
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end' }}>
          <textarea
            ref={taRef}
            value={input}
            onChange={onInput}
            disabled={streamBusy}
            placeholder={PLACEHOLDERS[currentMode]}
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
              background: streamBusy ? C.err : C.accent,
              color: '#fff',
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
