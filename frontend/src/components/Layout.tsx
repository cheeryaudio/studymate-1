// 三栏布局：左侧导航与会话、主内容 Outlet、可收起右侧栏。
import React, { createContext, useContext, useEffect, useMemo, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';

import type { Conversation } from '../types';
import { ChatConversationRow } from './ChatConversationRow';
import { TaskActivitySidebar } from './TaskActivitySidebar';
import { useChatStore } from '../stores/chatStore';
import { toast } from '../stores/toastStore';
import { C } from '../theme/colors';

export type LayoutShellContextValue = {
  setRightPanel: (node: React.ReactNode | null) => void;
  rightCollapsed: boolean;
  setRightCollapsed: (v: boolean) => void;
};

const LayoutShellContext = createContext<LayoutShellContextValue | null>(null);

export function useLayoutShell(): LayoutShellContextValue {
  const v = useContext(LayoutShellContext);
  if (!v) {
    throw new Error('useLayoutShell 必须在 Layout 内使用');
  }
  return v;
}

export function Layout() {
  const location = useLocation();
  const navigate = useNavigate();
  const showGlobalTaskSidebar = !location.pathname.startsWith('/settings');

  const [rightPanel, setRightPanel] = useState<React.ReactNode | null>(null);
  const [rightCollapsed, setRightCollapsed] = useState(false);

  const ctx = useMemo(
    () =>
      ({
        setRightPanel,
        rightCollapsed,
        setRightCollapsed,
      }) satisfies LayoutShellContextValue,
    [rightCollapsed],
  );

  const conversations = useChatStore((s) => s.conversations);
  const currentId = useChatStore((s) => s.currentConversationId);
  const isStreaming = useChatStore((s) => s.isStreaming);
  const selectConversation = useChatStore((s) => s.selectConversation);
  const createConversation = useChatStore((s) => s.createConversation);
  const updateConversationTitle = useChatStore((s) => s.updateConversationTitle);
  const deleteConversation = useChatStore((s) => s.deleteConversation);
  const loadConversations = useChatStore((s) => s.loadConversations);

  useEffect(() => {
    void loadConversations();
  }, [loadConversations]);

  const onRename = (c: Conversation) => {
    const next = window.prompt('会话名称', c.title);
    if (next === null) return;
    const t = next.trim();
    if (!t) {
      toast.error('名称不能为空');
      return;
    }
    void (async () => {
      try {
        await updateConversationTitle(c.id, t);
        toast.success('已重命名');
      } catch {
        toast.error('重命名失败');
      }
    })();
  };

  const onDelete = (c: Conversation) => {
    if (!window.confirm(`确定删除会话「${c.title}」？将同时删除其中的消息。`)) return;
    void (async () => {
      try {
        await deleteConversation(c.id);
        toast.success('已删除');
      } catch {
        toast.error('删除失败');
      }
    })();
  };

  const navItem = (to: string, label: string) => (
    <NavLink
      to={to}
      style={({ isActive }) => ({
        display: 'flex',
        alignItems: 'center',
        gap: 8,
        padding: '10px 12px',
        borderRadius: 8,
        textDecoration: 'none',
        color: isActive ? C.text : C.muted,
        background: isActive ? C.card : 'transparent',
        borderLeft: isActive ? `3px solid ${C.accent}` : '3px solid transparent',
        fontWeight: isActive ? 600 : 400,
      })}
    >
      <span>{label}</span>
    </NavLink>
  );

  return (
    <LayoutShellContext.Provider value={ctx}>
      <div
        style={{
          display: 'flex',
          height: '100vh',
          maxHeight: '100vh',
          overflow: 'hidden',
          background: C.bg,
          color: C.text,
          fontFamily:
            'ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif',
        }}
      >
        <aside
          style={{
            width: 272,
            flexShrink: 0,
            background: C.panel,
            borderRight: `1px solid ${C.border}`,
            display: 'flex',
            flexDirection: 'column',
            minHeight: 0,
          }}
        >
          <div style={{ padding: '16px 14px', borderBottom: `1px solid ${C.border}` }}>
            <div style={{ fontWeight: 700, fontSize: 18, color: C.text }}>StudyMate</div>
            <div style={{ fontSize: 12, color: C.muted, marginTop: 4 }}>学术研究助手</div>
          </div>
          <nav style={{ padding: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
            {navItem('/chat', '对话')}
            {navItem('/research', '研究任务')}
            {navItem('/papers', '文献库')}
            {navItem('/topics', '研究主题')}
            {navItem('/graph', '知识图谱')}
            {navItem('/memory', '长期记忆')}
            {navItem('/skills', '技能')}
            {navItem('/settings', '设置')}
          </nav>
          <div
            style={{
              padding: '8px 12px',
              fontSize: 11,
              textTransform: 'uppercase',
              letterSpacing: 0.06,
              color: C.muted,
            }}
          >
            会话
          </div>
          <button
            type="button"
            onClick={() => {
              void (async () => {
                await createConversation();
                if (!location.pathname.startsWith('/chat')) {
                  navigate('/chat');
                }
              })();
            }}
            style={{
              margin: '0 12px 8px',
              padding: '8px 12px',
              borderRadius: 8,
              border: `1px solid ${C.border}`,
              background: C.card,
              color: C.text,
              cursor: 'pointer',
              fontSize: 13,
            }}
          >
            + 新对话
          </button>
          <div
            style={{
              flex: 1,
              overflowY: 'auto',
              padding: '0 8px 12px',
              minHeight: 0,
            }}
          >
            {conversations.map((c) => (
              <ChatConversationRow
                key={c.id}
                conversation={c}
                isSelected={currentId === c.id}
                deleteDisabled={currentId === c.id && isStreaming}
                onSelect={(id) => {
                  void selectConversation(id);
                  if (!location.pathname.startsWith('/chat')) {
                    navigate('/chat');
                  }
                }}
                onRename={onRename}
                onDelete={onDelete}
              />
            ))}
          </div>
        </aside>

        <main
          style={{
            flex: 1,
            minWidth: 0,
            minHeight: 0,
            display: 'flex',
            flexDirection: 'column',
            overflowY: 'auto',
            overflowX: 'hidden',
            background: C.bg,
          }}
        >
          <Outlet />
        </main>

        <aside
          style={{
            width: rightCollapsed ? 0 : 320,
            flexShrink: 0,
            transition: 'width 0.2s ease',
            overflow: 'hidden',
            borderLeft: rightCollapsed ? 'none' : `1px solid ${C.border}`,
            background: C.panel,
            display: 'flex',
            flexDirection: 'column',
            minHeight: 0,
            position: 'relative',
          }}
        >
          {!rightCollapsed && (
            <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minWidth: 320 }}>
              <div
                style={{
                  padding: '10px 12px',
                  borderBottom: `1px solid ${C.border}`,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                }}
              >
                <span style={{ fontSize: 13, fontWeight: 600, color: C.muted }}>侧栏</span>
                <button
                  type="button"
                  aria-label="收起侧栏"
                  onClick={() => setRightCollapsed(true)}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: C.muted,
                    cursor: 'pointer',
                    fontSize: 12,
                  }}
                >
                  收起
                </button>
              </div>
              <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
                {showGlobalTaskSidebar ? <TaskActivitySidebar /> : null}
                {rightPanel}
              </div>
            </div>
          )}
        </aside>

        {rightCollapsed && (
          <button
            type="button"
            aria-label="展开侧栏"
            onClick={() => setRightCollapsed(false)}
            style={{
              position: 'fixed',
              right: 0,
              top: 96,
              zIndex: 20,
              width: 44,
              height: 44,
              borderTopLeftRadius: 8,
              borderBottomLeftRadius: 8,
              border: `1px solid ${C.border}`,
              borderRight: 'none',
              background: C.panel,
              color: C.muted,
              cursor: 'pointer',
            }}
          >
            展开
          </button>
        )}
      </div>
    </LayoutShellContext.Provider>
  );
}
