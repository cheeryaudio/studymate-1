// 三栏布局：左侧导航与会话、主内容 Outlet、可收起右侧栏。
import React, { createContext, useContext, useEffect, useMemo, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  MessageSquare,
  Briefcase,
  Library,
  Lightbulb,
  Network,
  BrainCircuit,
  Wrench,
  Settings,
  Plus,
  Table2,
  BarChart3,
  type LucideIcon,
} from 'lucide-react';

import type { Conversation } from '../types';
import { ChatConversationRow } from './ChatConversationRow';
import { CommandPalette } from './CommandPalette';
import { MissingKeysBanner } from './MissingKeysBanner';
import { ReaderRecallButton } from './ReaderRecallButton';
import { RedArrow } from './RedArrow';
import { StudyMateLogo } from './StudyMateLogo';
import { useAuthStore } from '../stores/authStore';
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
  const username = useAuthStore((s) => s.username);
  const navigate = useNavigate();
  const showGlobalTaskSidebar = !location.pathname.startsWith('/settings');

  const [rightPanel, setRightPanel] = useState<React.ReactNode | null>(null);
  const [rightCollapsed, setRightCollapsed] = useState(true);
  // 删除中的 conv id，让对应行播红箭头领路 + 向左滑出动画 350ms 后才真删
  const [deletingConvId, setDeletingConvId] = useState<string | null>(null);
  // 「全部已读」触发的扫描：tick 自增每次重启动画；total = 总时长 ms
  const [readSweepTick, setReadSweepTick] = useState(0);
  const READ_SWEEP_MS = 1200;
  const isReadSweeping = readSweepTick > 0;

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
    setDeletingConvId(c.id);
    // 等动画结束再真删。350ms 跟 .sm-row-deleting / sm-arrow-lead-left 时长一致
    window.setTimeout(() => {
      void (async () => {
        try {
          await deleteConversation(c.id);
          toast.success('已删除');
        } catch {
          toast.error('删除失败');
        } finally {
          setDeletingConvId((cur) => (cur === c.id ? null : cur));
        }
      })();
    }, 350);
  };

  const navItem = (to: string, label: string, Icon: LucideIcon) => (
    <NavLink
      to={to}
      className="sm-nav-link"
      style={({ isActive }) =>
        ({
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          padding: '9px 12px',
          borderRadius: 10,
          textDecoration: 'none',
          color: isActive ? C.text : C.muted,
          background: isActive ? 'rgba(255,255,255,0.06)' : 'transparent',
          fontWeight: isActive ? 600 : 500,
          fontSize: 13,
          letterSpacing: '-0.005em',
          position: 'relative',
          transition: 'background 200ms var(--ease-out), color 200ms var(--ease-out)',
        }) as React.CSSProperties
      }
    >
      {({ isActive }) => (
        <>
          {isActive && (
            <span
              aria-hidden="true"
              style={{
                position: 'absolute',
                left: 0,
                top: 8,
                bottom: 8,
                width: 3,
                borderRadius: 3,
                background: C.accent,
              }}
            />
          )}
          <Icon size={16} strokeWidth={isActive ? 2.2 : 1.8} />
          <span>{label}</span>
        </>
      )}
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
          <div
            style={{
              padding: '16px 14px',
              borderBottom: `1px solid ${C.border}`,
              display: 'flex',
              alignItems: 'center',
              gap: 12,
            }}
          >
            <StudyMateLogo size={30} style={{ color: C.text, flexShrink: 0 }} title="ATLAS" />
            <div style={{ lineHeight: 1.2, textAlign: 'left' }}>
              <div
                style={{
                  fontFamily: '"Russo One", "Inter", system-ui, sans-serif',
                  fontWeight: 400, // Russo One 只有 1 个字重，本身已粗
                  fontSize: 19,
                  color: C.text,
                  letterSpacing: '0.10em',
                  transform: 'scaleY(0.92)', // 微挤压让字形更"扁方"
                  transformOrigin: 'left center',
                }}
                title="Automatic Trial Librarian Assistant System"
              >
                A T L A S
              </div>
              <div
                style={{
                  display: 'inline-block',
                  marginTop: 4,
                  padding: '2px 8px',
                  background: '#c80000',
                  color: '#ffffff',
                  fontSize: 10,
                  fontWeight: 300,
                  letterSpacing: '0.18em',
                  borderRadius: 2,
                  fontFamily: 'Inter, system-ui, sans-serif',
                }}
              >
                THE WAY FORWARD
              </div>
            </div>
          </div>
          <nav style={{ padding: 10, display: 'flex', flexDirection: 'column', gap: 2 }}>
            {navItem('/chat', '对话', MessageSquare)}
            {navItem('/research', '研究任务', Briefcase)}
            {navItem('/papers', '文献库', Library)}
            {navItem('/extractions', '抽取表', Table2)}
            {navItem('/analysis', '研究分析', BarChart3)}
            {navItem('/topics', '研究主题', Lightbulb)}
            {navItem('/graph', '知识图谱', Network)}
            {navItem('/memory', '长期记忆', BrainCircuit)}
            {navItem('/skills', '技能', Wrench)}
            {navItem('/settings', '设置', Settings)}
            <button
              type="button"
              onClick={() => {
                useAuthStore.getState().logout();
                navigate('/login', { replace: true });
              }}
              title={username ? `当前登录：${username}` : '退出登录'}
              style={{
                marginTop: 6,
                padding: '8px 10px',
                border: 'none',
                background: 'transparent',
                color: C.muted,
                cursor: 'pointer',
                fontSize: 13,
                textAlign: 'left',
                borderRadius: 8,
              }}
            >
              退出登录{username ? `（${username}）` : ''}
            </button>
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
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 6,
              fontWeight: 500,
            }}
          >
            <Plus size={14} strokeWidth={2.2} />
            新对话
          </button>
          <div
            style={{
              flex: 1,
              overflowY: 'auto',
              padding: '0 8px 12px',
              minHeight: 0,
              position: 'relative',
            }}
          >
            {conversations.map((c) => (
              <ChatConversationRow
                key={c.id}
                conversation={c}
                isSelected={currentId === c.id}
                deleteDisabled={currentId === c.id && isStreaming}
                isDeleting={deletingConvId === c.id}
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
          <MissingKeysBanner />
          <Outlet />
        </main>

        <aside
          style={{
            width: rightCollapsed ? 0 : 280,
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
          {/* 始终挂载内部内容：任务轮询继续在收起态运行，新任务出现时 setRightCollapsed(false) 自动展开 */}
          <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minWidth: 280 }}>
            <div
              style={{
                padding: '10px 12px',
                borderBottom: `1px solid ${C.border}`,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
              }}
            >
              <span style={{ fontSize: 13, fontWeight: 600, color: C.muted, letterSpacing: '-0.005em' }}>
                侧栏
              </span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <button
                  type="button"
                  disabled={isReadSweeping}
                  onClick={() => {
                    setReadSweepTick((t) => t + 1);
                    window.setTimeout(() => setReadSweepTick(0), READ_SWEEP_MS + 400);
                  }}
                  title="把侧栏标记为已读"
                  style={{
                    padding: '4px 9px',
                    borderRadius: 8,
                    border: `1px solid ${C.border}`,
                    background: 'transparent',
                    color: C.muted,
                    cursor: isReadSweeping ? 'not-allowed' : 'pointer',
                    fontSize: 11,
                    opacity: isReadSweeping ? 0.5 : 1,
                  }}
                >
                  全部已读
                </button>
                <button
                  type="button"
                  aria-label="收起侧栏"
                  title="收起"
                  onClick={() => setRightCollapsed(true)}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: C.muted,
                    cursor: 'pointer',
                    display: 'inline-flex',
                    alignItems: 'center',
                    padding: 4,
                    borderRadius: 6,
                  }}
                >
                  {/* 收起：箭头指右（→ 表示侧栏向右收回去） */}
                  <RedArrow size={14} direction="right" />
                </button>
              </div>
            </div>
            <div style={{ flex: 1, overflowY: 'auto', minHeight: 0, position: 'relative' }}>
              {isReadSweeping ? (
                <div
                  key={`sweep-${readSweepTick}`}
                  aria-hidden
                  style={{
                    position: 'absolute',
                    left: 0,
                    right: 0,
                    bottom: 0,
                    height: 38,
                    pointerEvents: 'none',
                    zIndex: 6,
                    display: 'flex',
                    justifyContent: 'center',
                    animation: `sm-sweep-up ${READ_SWEEP_MS}ms cubic-bezier(0.65, 0, 0.35, 1) forwards`,
                    background: 'linear-gradient(to top, rgba(200,0,0,0.25), rgba(200,0,0,0))',
                  }}
                >
                  <RedArrow size={26} direction="up" durationMs={0} style={{ marginTop: -4 }} />
                </div>
              ) : null}
              {showGlobalTaskSidebar ? <TaskActivitySidebar /> : null}
              {rightPanel}
            </div>
          </div>
        </aside>

        {rightCollapsed && (
          <button
            type="button"
            aria-label="展开侧栏"
            title="展开侧栏"
            onClick={() => setRightCollapsed(false)}
            style={{
              position: 'fixed',
              right: 0,
              top: 96,
              zIndex: 20,
              width: 38,
              height: 38,
              borderTopLeftRadius: 10,
              borderBottomLeftRadius: 10,
              border: `1px solid ${C.border}`,
              borderRight: 'none',
              background: 'rgba(20, 20, 20, 0.7)',
              backdropFilter: 'blur(12px)',
              WebkitBackdropFilter: 'blur(12px)',
              color: C.muted,
              cursor: 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            {/* 展开：箭头指左（← 表示拉侧栏出来） */}
            <RedArrow size={14} direction="left" />
          </button>
        )}
        <CommandPalette />
        <ReaderRecallButton />
      </div>
    </LayoutShellContext.Provider>
  );
}
