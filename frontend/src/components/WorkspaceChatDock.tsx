// 工作区底部 Allen 对话框：四个 tab 共用同一个；每个 tab 通过 setContext 把自己的状态推上来。
// 通过 chatApi.streamChat 走与主对话同一 SSE 通道，绑定到 workspace 的对话 id。
// 每次发送前把当前 tab 的上下文作为隐式前缀注入，Allen 借此用合适的工具直接操作。

import React, { useCallback, useEffect, useRef, useState } from 'react';

import { chatApi, documentsApi, mediaApi, workspacesApi } from '../api/client';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import { C } from '../theme/colors';
import { StudyMateLogo } from './StudyMateLogo';
import type { AgentEvent, Message } from '../types';

export interface DockContext {
  /** 隐式注入到每次用户消息的最前面，让 Allen 知道当前在哪个 tab、当前对象是什么 */
  preamble: string;
  /** Allen 调用 mutating 工具后用来刷新当前页（如重拉 doc / asset / plan） */
  refresh?: () => Promise<void>;
  /** 头部展示给用户的当前上下文标签，如"写作 · 文档：xx" */
  label: string;
}

interface ChatTurn {
  role: 'user' | 'assistant';
  content: string;
  events?: AgentEvent[];
  streaming?: boolean;
}

// 面板高度按视口收缩：写死 360px 时，800px 高的窗口有 45% 被面板吃掉，
// 上面的论文列表只剩两行半。
const DOCK_HEIGHT = 'min(360px, 42vh)';

const BTN_PRIMARY: React.CSSProperties = {
  background: C.accentBtn,
  color: C.accentBtnText,
  padding: '8px 14px',
  borderRadius: 8,
  border: 'none',
  cursor: 'pointer',
  fontWeight: 600,
  fontSize: 12,
};

const BTN_GHOST: React.CSSProperties = {
  background: 'transparent',
  color: C.muted,
  padding: '4px 10px',
  borderRadius: 6,
  border: `1px solid ${C.border}`,
  cursor: 'pointer',
  fontSize: 11,
};

interface WorkspaceChatDockProps {
  workspaceId: string;
  context: DockContext | null;
}

const MUTATING_TOOLS = new Set([
  'update_document_section',
  'append_to_document_section',
  'add_document_citation',
  // future per-tab mutation tools can be added here
]);

export function WorkspaceChatDock({
  workspaceId,
  context,
}: WorkspaceChatDockProps) {
  const [open, setOpen] = useState(true);
  const [convId, setConvId] = useState<string | null>(null);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [draft, setDraft] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [streamingEvents, setStreamingEvents] = useState<AgentEvent[]>([]);
  const [streamingText, setStreamingText] = useState('');
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const mutatedRef = useRef(false);
  const contextRef = useRef<DockContext | null>(context);
  const [dragOver, setDragOver] = useState(false);
  const [importing, setImporting] = useState(false);
  // 始终读最新 context（避免 closure 拿到旧的 refresh / preamble）
  useEffect(() => {
    contextRef.current = context;
  }, [context]);

  // 拿/建工作区对话 id；同时拉历史消息塞进 turns
  useEffect(() => {
    (async () => {
      try {
        const detail = await workspacesApi.ensureChat(workspaceId);
        const cid = detail.chat_conversation_id;
        if (!cid) return;
        setConvId(cid);
        const history: Message[] = await chatApi.getMessages(cid);
        const filtered: ChatTurn[] = history
          .filter((m) => m.role === 'user' || m.role === 'assistant')
          .map((m) => ({
            role: m.role as 'user' | 'assistant',
            content: m.role === 'user' ? stripPreamble(m.content) : m.content,
            events: m.agent_events,
          }));
        setTurns(filtered);
      } catch {
        /* 拦截器已提示 */
      }
    })();
    return () => {
      abortRef.current?.abort();
    };
  }, [workspaceId]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [turns, streamingText, streamingEvents.length, open]);

  const handleDroppedFile = useCallback(async (file: File) => {
    if (!file) return;
    setImporting(true);
    try {
      const name = file.name || '';
      const lowerName = name.toLowerCase();
      const isImage =
        (file.type && file.type.startsWith('image/')) ||
        /\.(png|jpg|jpeg|webp|gif|bmp)$/i.test(lowerName);
      const isDoc = /\.(md|markdown|txt|docx|pdf|html?|rtf)$/i.test(lowerName);
      if (isImage) {
        await mediaApi.upload(workspaceId, file, name);
        setTurns((prev) => [
          ...prev,
          {
            role: 'user',
            content: `（已上传图像：${name}，到多媒体区可看）`,
          },
        ]);
        const fresh = contextRef.current?.refresh;
        if (fresh) await fresh();
        toast.success('已上传图像');
      } else if (isDoc) {
        await documentsApi.upload(workspaceId, file, name.replace(/\.[^.]+$/, ''));
        setTurns((prev) => [
          ...prev,
          {
            role: 'user',
            content: `（已导入文档：${name}，到写作区可编辑）`,
          },
        ]);
        const fresh = contextRef.current?.refresh;
        if (fresh) await fresh();
        toast.success('已导入文档');
      } else {
        toast.error('不支持这个文件类型');
      }
    } catch {
      /* 拦截器已提示 */
    } finally {
      setImporting(false);
      setDragOver(false);
    }
  }, [workspaceId]);

  const onSend = useCallback(async () => {
    const text = draft.trim();
    if (!text || streaming || !convId) return;
    const ctx = contextRef.current;
    const preamble = ctx?.preamble?.trim()
      ? ctx.preamble.trim() + "\n\n"
      : `[工作区上下文] ID: ${workspaceId}\n\n`;
    setDraft('');
    setTurns((prev) => [...prev, { role: 'user', content: text }]);
    setStreaming(true);
    setStreamingText('');
    setStreamingEvents([]);
    mutatedRef.current = false;
    abortRef.current?.abort();
    const start = chatApi.streamChat({
      conversation_id: convId,
      message: preamble + text,
      mode: 'agent',
    });
    abortRef.current = start({
      onToken: (chunk) => setStreamingText((prev) => prev + chunk),
      onSources: () => {},
      onRagMeta: () => {},
      onToolRoute: () => {},
      onSkillMatch: () => {},
      onPaperCandidates: () => {},
      onAgentPlan: () => {},
      onAgentEvent: (event) => {
        setStreamingEvents((prev) => [...prev, event]);
        if (event.event_type === 'tool_result') {
          const toolName = (event.payload?.tool_name as string) || '';
          if (MUTATING_TOOLS.has(toolName)) {
            mutatedRef.current = true;
          }
        }
      },
      onConversationTitle: () => {},
      onDone: () => {
        setStreaming(false);
        if (mutatedRef.current) {
          const fresh = contextRef.current?.refresh;
          if (fresh) void fresh();
        }
      },
      onError: (msg) => {
        toast.error(msg || '对话失败');
        setStreaming(false);
      },
    });
  }, [draft, streaming, convId, workspaceId]);

  // 流结束后，把 streamingText / streamingEvents 合并进最后一条 assistant turn
  useEffect(() => {
    if (streaming) return;
    if (!streamingText && streamingEvents.length === 0) return;
    setTurns((prev) => {
      const next = [...prev];
      // 最后一条若是 assistant 且 content 为空，则填充
      const last = next[next.length - 1];
      if (last && last.role === 'assistant' && !last.content) {
        next[next.length - 1] = {
          role: 'assistant',
          content: streamingText,
          events: streamingEvents,
        };
      } else {
        next.push({
          role: 'assistant',
          content: streamingText,
          events: streamingEvents,
        });
      }
      return next;
    });
    setStreamingText('');
    setStreamingEvents([]);
  }, [streaming, streamingText, streamingEvents]);

  const onCancel = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
  };

  const onClearLocal = () => {
    void (async () => {
      const ok = await confirmDialog({
        title: '清空本地显示',
        message: '只清空当前面板里的显示，服务器上的对话历史不受影响。',
        confirmText: '清空',
      });
      if (ok) setTurns([]);
    })();
  };

  if (!open) {
    return (
      <div
        style={{
          position: 'sticky',
          bottom: 0,
          background: C.panel,
          borderTop: `1px solid ${C.border}`,
          padding: '6px 10px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          zIndex: 8,
        }}
      >
        <span style={{ fontSize: 12, color: C.muted }}>
          Allen · {context?.label || '工作区助手'} · {turns.length} 轮
        </span>
        <button type="button" style={BTN_PRIMARY} onClick={() => setOpen(true)}>
          展开
        </button>
      </div>
    );
  }

  return (
    <div
      onDragOver={(e) => {
        if (e.dataTransfer?.types?.includes('Files')) {
          e.preventDefault();
          if (!dragOver) setDragOver(true);
        }
      }}
      onDragLeave={(e) => {
        // 离开整个 dock 才清，避免子元素 dragLeave 误触
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          setDragOver(false);
        }
      }}
      onDrop={(e) => {
        if (!e.dataTransfer?.files?.length) return;
        e.preventDefault();
        const f = e.dataTransfer.files[0];
        void handleDroppedFile(f);
      }}
      style={{
        position: 'sticky',
        bottom: 0,
        background: C.panel,
        borderTop: `1px solid ${C.border}`,
        display: 'flex',
        flexDirection: 'column',
        height: DOCK_HEIGHT,
        zIndex: 8,
      }}
    >
      {dragOver || importing ? (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            background: 'rgba(0,0,0,0.55)',
            border: `2px dashed ${C.accent}`,
            borderRadius: 8,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: C.text,
            fontSize: 14,
            fontWeight: 600,
            zIndex: 9,
            pointerEvents: 'none',
          }}
        >
          {importing ? '导入中…' : '松手即导入'}
        </div>
      ) : null}
      <div
        style={{
          padding: '6px 10px',
          borderBottom: `1px solid ${C.border}`,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
        }}
      >
        <div style={{ fontSize: 12, color: C.text, fontWeight: 600 }}>
          Allen 助手
          <span style={{ color: C.muted, fontWeight: 400, marginLeft: 8 }}>
            · {context?.label || '工作区'}
          </span>
        </div>
        <div style={{ display: 'flex', gap: 6 }}>
          <button type="button" style={BTN_GHOST} onClick={onClearLocal}>
            清屏
          </button>
          <button type="button" style={BTN_GHOST} onClick={() => setOpen(false)}>
            收起
          </button>
        </div>
      </div>

      <div
        ref={scrollRef}
        style={{
          flex: 1,
          minHeight: 0,
          overflowY: 'auto',
          padding: 10,
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
        }}
      >
        {turns.length === 0 && !streaming ? (
          <div style={{ color: C.muted, fontSize: 12, textAlign: 'center', padding: '12px 0' }}>
            可以让 Allen 直接帮你写、加引用、润色或审稿。
          </div>
        ) : null}
        {turns.map((t, i) => (
          <TurnBubble key={i} turn={t} />
        ))}
        {streaming ? (
          <TurnBubble
            turn={{
              role: 'assistant',
              content: streamingText || (streamingEvents.length ? '' : '…'),
              events: streamingEvents,
              streaming: true,
            }}
          />
        ) : null}
      </div>

      <div
        style={{
          borderTop: `1px solid ${C.border}`,
          padding: 8,
          display: 'flex',
          gap: 8,
          alignItems: 'flex-end',
        }}
      >
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              void onSend();
            }
          }}
          placeholder="和 Allen 对话…（Enter 发送，Shift+Enter 换行）"
          style={{
            flex: 1,
            minHeight: 38,
            maxHeight: 120,
            padding: '8px 10px',
            borderRadius: 8,
            border: `1px solid ${C.border}`,
            background: C.bg,
            color: C.text,
            fontSize: 13,
            fontFamily: 'inherit',
            resize: 'vertical',
            outline: 'none',
            boxSizing: 'border-box',
          }}
          disabled={!convId}
        />
        {streaming ? (
          <button type="button" style={{ ...BTN_PRIMARY, background: C.borderStrong, color: C.text }} onClick={onCancel}>
            停止
          </button>
        ) : (
          <button
            type="button"
            style={{ ...BTN_PRIMARY, opacity: draft.trim() && convId ? 1 : 0.5 }}
            onClick={() => void onSend()}
            disabled={!draft.trim() || !convId}
          >
            发送
          </button>
        )}
      </div>
    </div>
  );
}

function TurnBubble({ turn }: { turn: ChatTurn }) {
  const isUser = turn.role === 'user';
  return (
    <div style={{
      display: 'flex',
      justifyContent: isUser ? 'flex-end' : 'flex-start',
      alignItems: 'flex-start',
      gap: 8,
    }}>
      {!isUser ? (
        <StudyMateLogo size={22} title="Allen" style={{ flexShrink: 0, marginTop: 2 }} />
      ) : null}
      <div
        style={{
          maxWidth: '85%',
          background: isUser ? C.accentBtn : C.card,
          color: isUser ? C.accentBtnText : C.text,
          border: `1px solid ${isUser ? C.accentBtn : C.border}`,
          borderRadius: 10,
          padding: '8px 10px',
          fontSize: 13,
          lineHeight: 1.55,
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
        }}
      >
        {turn.events && turn.events.length > 0 ? (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginBottom: turn.content ? 6 : 0 }}>
            {turn.events.map((ev) => (
              <ToolBadge key={ev.id} event={ev} />
            ))}
          </div>
        ) : null}
        {turn.content || (turn.streaming ? '…' : '')}
      </div>
    </div>
  );
}

function ToolBadge({ event }: { event: AgentEvent }) {
  const toolName = ((event.payload?.tool_name as string) || event.event_type) ?? '';
  const status = event.status;
  const color =
    status === 'success'
      ? C.ok
      : status === 'failed'
        ? C.err
        : C.muted;
  return (
    <span
      title={typeof event.payload?.summary === 'string' ? (event.payload.summary as string) : toolName}
      style={{
        fontSize: 10,
        padding: '2px 6px',
        borderRadius: 4,
        background: C.panel,
        color,
        border: `1px solid ${C.border}`,
      }}
    >
      {toolName} · {status}
    </span>
  );
}

function stripPreamble(content: string): string {
  // 历史消息里可能含有 [写作区上下文]…\n\n 前缀；显示时剥掉，保留用户真实问题
  const idx = content.indexOf('\n\n');
  if (content.startsWith('[写作区上下文]') && idx >= 0) {
    return content.slice(idx + 2);
  }
  return content;
}
