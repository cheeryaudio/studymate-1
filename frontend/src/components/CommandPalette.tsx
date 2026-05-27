// 命令面板：⌘K / Ctrl+K 唤起的全局搜索 + 跳转 + 操作中心。
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Search,
  MessageSquare,
  Briefcase,
  Library,
  Lightbulb,
  Network,
  BrainCircuit,
  Wrench,
  Settings,
  Plus,
  FolderOpen,
  CornerDownLeft,
  Command as CommandIcon,
} from 'lucide-react';

import { workspacesApi } from '../api/client';
import { useChatStore } from '../stores/chatStore';
import { C } from '../theme/colors';
import type { Workspace } from '../types';

interface Item {
  id: string;
  label: string;
  hint?: string;
  group: string;
  icon: React.ReactNode;
  onSelect: () => void;
  keywords?: string;
}

export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const navigate = useNavigate();
  const createConversation = useChatStore((s) => s.createConversation);

  // 全局 ⌘K / Ctrl+K
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      if (mod && (e.key === 'k' || e.key === 'K')) {
        e.preventDefault();
        setOpen((v) => !v);
      } else if (e.key === 'Escape' && open) {
        setOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  // 打开时拉一次工作区列表
  useEffect(() => {
    if (!open) return;
    setQuery('');
    setActive(0);
    void (async () => {
      try {
        const list = await workspacesApi.list();
        setWorkspaces(list);
      } catch {
        /* ignore */
      }
    })();
    // focus input
    setTimeout(() => inputRef.current?.focus(), 30);
  }, [open]);

  const close = useCallback(() => setOpen(false), []);

  const navItems = useMemo<Item[]>(
    () => [
      { id: 'nav-chat',     group: '导航', label: '对话',         icon: <MessageSquare size={16} />, onSelect: () => navigate('/chat'),     keywords: 'chat allen 对话' },
      { id: 'nav-research', group: '导航', label: '研究任务',     icon: <Briefcase size={16} />,     onSelect: () => navigate('/research'), keywords: 'research task 任务' },
      { id: 'nav-papers',   group: '导航', label: '文献库',       icon: <Library size={16} />,       onSelect: () => navigate('/papers'),   keywords: 'papers library 文献' },
      { id: 'nav-topics',   group: '导航', label: '研究主题',     icon: <Lightbulb size={16} />,     onSelect: () => navigate('/topics'),   keywords: 'topics workspace 主题' },
      { id: 'nav-graph',    group: '导航', label: '知识图谱',     icon: <Network size={16} />,       onSelect: () => navigate('/graph'),    keywords: 'graph knowledge 图谱' },
      { id: 'nav-memory',   group: '导航', label: '长期记忆',     icon: <BrainCircuit size={16} />,  onSelect: () => navigate('/memory'),   keywords: 'memory 记忆' },
      { id: 'nav-skills',   group: '导航', label: '技能',         icon: <Wrench size={16} />,        onSelect: () => navigate('/skills'),   keywords: 'skills 技能' },
      { id: 'nav-settings', group: '导航', label: '设置',         icon: <Settings size={16} />,      onSelect: () => navigate('/settings'), keywords: 'settings config 设置' },
    ],
    [navigate],
  );

  const actionItems = useMemo<Item[]>(
    () => [
      {
        id: 'act-new-chat',
        group: '操作',
        label: '新建对话',
        hint: '在 Allen 对话页创建新会话',
        icon: <Plus size={16} />,
        keywords: 'new conversation 新对话',
        onSelect: () => {
          void (async () => {
            await createConversation();
            navigate('/chat');
          })();
        },
      },
    ],
    [createConversation, navigate],
  );

  const wsItems = useMemo<Item[]>(
    () =>
      workspaces.map((w) => ({
        id: `ws-${w.id}`,
        group: '研究主题',
        label: w.name,
        hint: w.research_question || w.description || '',
        icon: <FolderOpen size={16} />,
        keywords: `${w.name} ${w.research_question ?? ''} ${w.description ?? ''}`.toLowerCase(),
        onSelect: () => navigate(`/research/${w.id}`),
      })),
    [workspaces, navigate],
  );

  // 过滤
  const filtered = useMemo(() => {
    const all = [...navItems, ...actionItems, ...wsItems];
    const q = query.trim().toLowerCase();
    if (!q) return all;
    return all.filter((it) => {
      const hay = `${it.label} ${it.keywords ?? ''} ${it.hint ?? ''}`.toLowerCase();
      return hay.includes(q);
    });
  }, [navItems, actionItems, wsItems, query]);

  // 分组
  const grouped = useMemo(() => {
    const groups = new Map<string, Item[]>();
    for (const item of filtered) {
      const arr = groups.get(item.group) ?? [];
      arr.push(item);
      groups.set(item.group, arr);
    }
    return Array.from(groups.entries());
  }, [filtered]);

  // 键盘
  useEffect(() => {
    if (!open) return;
    setActive(0);
  }, [query, open]);

  const handleKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActive((i) => Math.min(filtered.length - 1, i + 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((i) => Math.max(0, i - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const it = filtered[active];
      if (it) {
        it.onSelect();
        close();
      }
    } else if (e.key === 'Escape') {
      close();
    }
  };

  // 滚到激活项
  useEffect(() => {
    if (!open || !listRef.current) return;
    const el = listRef.current.querySelector(`[data-idx="${active}"]`) as HTMLElement | null;
    el?.scrollIntoView({ block: 'nearest' });
  }, [active, open]);

  if (!open) return null;

  let idxCursor = 0;
  return (
    <>
      <style>{`
        @keyframes sm-cmdk-in {
          from { transform: translateY(-8px) scale(0.98); opacity: 0; }
          to   { transform: translateY(0) scale(1); opacity: 1; }
        }
      `}</style>
      <div
        onClick={close}
        style={{
          position: 'fixed',
          inset: 0,
          zIndex: 9000,
          background: 'rgba(0, 0, 0, 0.55)',
          backdropFilter: 'blur(8px)',
          WebkitBackdropFilter: 'blur(8px)',
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'center',
          paddingTop: '14vh',
        }}
      >
        <div
          onClick={(e) => e.stopPropagation()}
          role="dialog"
          aria-label="命令面板"
          style={{
            width: 'min(640px, 92vw)',
            background: 'rgba(20, 20, 20, 0.92)',
            backdropFilter: 'blur(24px) saturate(160%)',
            WebkitBackdropFilter: 'blur(24px) saturate(160%)',
            border: '1px solid rgba(255,255,255,0.10)',
            borderRadius: 16,
            boxShadow:
              '0 32px 64px rgba(0,0,0,0.55), inset 0 1px 0 rgba(255,255,255,0.06)',
            overflow: 'hidden',
            animation: 'sm-cmdk-in 220ms cubic-bezier(0.22, 1, 0.36, 1) both',
            color: C.text,
            fontFamily:
              "'Inter', ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
          }}
        >
          {/* 输入框 */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              padding: '14px 16px',
              borderBottom: '1px solid rgba(255,255,255,0.06)',
            }}
          >
            <Search size={18} color={C.muted} />
            <input
              ref={inputRef}
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={handleKey}
              placeholder="搜索页面、工作区或操作…"
              style={{
                flex: 1,
                background: 'transparent',
                border: 'none',
                outline: 'none',
                color: C.text,
                fontSize: 15,
                fontFamily: 'inherit',
                letterSpacing: '-0.005em',
              }}
            />
            <Kbd>esc</Kbd>
          </div>

          {/* 列表 */}
          <div
            ref={listRef}
            style={{
              maxHeight: '50vh',
              overflowY: 'auto',
              padding: 8,
            }}
          >
            {filtered.length === 0 ? (
              <div style={{ padding: '28px 14px', textAlign: 'center', color: C.muted, fontSize: 13 }}>
                没有匹配项
              </div>
            ) : (
              grouped.map(([group, items]) => (
                <div key={group} style={{ marginBottom: 8 }}>
                  <div
                    style={{
                      padding: '6px 12px',
                      fontSize: 10.5,
                      textTransform: 'uppercase',
                      letterSpacing: '0.08em',
                      color: C.muted,
                    }}
                  >
                    {group}
                  </div>
                  {items.map((it) => {
                    const idx = idxCursor++;
                    const isActive = idx === active;
                    return (
                      <button
                        key={it.id}
                        type="button"
                        data-idx={idx}
                        onMouseEnter={() => setActive(idx)}
                        onClick={() => {
                          it.onSelect();
                          close();
                        }}
                        style={{
                          width: '100%',
                          display: 'flex',
                          alignItems: 'center',
                          gap: 12,
                          padding: '9px 12px',
                          background: isActive ? 'rgba(255,255,255,0.07)' : 'transparent',
                          border: 'none',
                          borderRadius: 8,
                          color: isActive ? C.text : C.textSecondary,
                          textAlign: 'left',
                          cursor: 'pointer',
                          fontSize: 13.5,
                          fontFamily: 'inherit',
                          transition: 'background 120ms ease',
                        }}
                      >
                        <span style={{ display: 'inline-flex', color: C.muted }}>{it.icon}</span>
                        <span style={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0 }}>
                          <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                            {it.label}
                          </span>
                          {it.hint ? (
                            <span
                              style={{
                                fontSize: 11.5,
                                color: C.muted,
                                whiteSpace: 'nowrap',
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                              }}
                            >
                              {it.hint}
                            </span>
                          ) : null}
                        </span>
                        {isActive && (
                          <CornerDownLeft size={13} color={C.muted} style={{ opacity: 0.7 }} />
                        )}
                      </button>
                    );
                  })}
                </div>
              ))
            )}
          </div>

          {/* 底部提示条 */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '8px 14px',
              borderTop: '1px solid rgba(255,255,255,0.06)',
              fontSize: 11,
              color: C.muted,
              background: 'rgba(0,0,0,0.2)',
            }}
          >
            <div style={{ display: 'flex', gap: 12 }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <Kbd>↑</Kbd>
                <Kbd>↓</Kbd>
                导航
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <Kbd>↵</Kbd>
                选择
              </span>
            </div>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <CommandIcon size={11} />
              <span>K</span>
              开关
            </span>
          </div>
        </div>
      </div>
    </>
  );
}

function Kbd({ children }: { children: React.ReactNode }) {
  return (
    <kbd
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        minWidth: 20,
        height: 18,
        padding: '0 5px',
        borderRadius: 4,
        background: 'rgba(255,255,255,0.08)',
        border: '1px solid rgba(255,255,255,0.10)',
        color: C.muted,
        fontSize: 10.5,
        fontFamily: 'inherit',
        letterSpacing: 0,
      }}
    >
      {children}
    </kbd>
  );
}
