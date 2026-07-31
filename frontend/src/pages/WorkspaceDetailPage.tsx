// 研究工作区详情：四 tab（阅读 / 写作 / 实验 / 多媒体）骨架 + 右侧 Allen 入口。
// 模块 1 只搭骨架与选项卡导航；阅读 tab 直接列出工作区论文，其它三个 tab 占位等后续模块填充。
import React, { lazy, useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';

import { papersApi, workspacesApi } from '../api/client';
import { useLayoutShell } from '../components/Layout';
import { LazyBoundary } from '../components/LazyBoundary';
import { WorkspaceChatDock, type DockContext } from '../components/WorkspaceChatDock';

// 写作/实验/多媒体分别带 Tiptap、KaTeX 等重依赖；只打开「阅读」tab 时不应加载。
const ExperimentDesignWorkspace = lazy(() =>
  import('../components/ExperimentDesignWorkspace').then((m) => ({
    default: m.ExperimentDesignWorkspace,
  })),
);
const MultimediaWorkspace = lazy(() =>
  import('../components/MultimediaWorkspace').then((m) => ({ default: m.MultimediaWorkspace })),
);
const WritingWorkspace = lazy(() =>
  import('../components/WritingWorkspace').then((m) => ({ default: m.WritingWorkspace })),
);
import { SegmentedTabs } from '../components/ui/SegmentedTabs';
import { useChatStore } from '../stores/chatStore';
import { confirmDialog, promptDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import { C } from '../theme/colors';
import type { Paper, WorkspaceDetail, WorkspacePaper, WorkspacePaperRole } from '../types';

type TabKey = 'reading' | 'writing' | 'experiment' | 'media';

const CARD: React.CSSProperties = {
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: 10,
  padding: 16,
};

const BTN_PRIMARY: React.CSSProperties = {
  background: C.accentBtn,
  color: C.accentBtnText,
  padding: '7px 14px',
  borderRadius: 8,
  border: 'none',
  cursor: 'pointer',
  fontWeight: 600,
  fontSize: 12,
};

const BTN_GHOST: React.CSSProperties = {
  background: 'transparent',
  color: C.muted,
  padding: '6px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  cursor: 'pointer',
  fontSize: 12,
};

const ROLE_LABELS: Record<WorkspacePaperRole, string> = {
  reference: '背景参考',
  baseline: '基线方法',
  related: '相关工作',
  cited: '已引用',
};

export function WorkspaceDetailPage() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const navigate = useNavigate();
  const { setRightPanel } = useLayoutShell();
  const selectConversation = useChatStore((s) => s.selectConversation);

  const [ws, setWs] = useState<WorkspaceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<TabKey>('reading');
  const [showAdd, setShowAdd] = useState(false);
  const [libraryPapers, setLibraryPapers] = useState<Paper[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [pickerRole, setPickerRole] = useState<WorkspacePaperRole>('reference');
  const [attaching, setAttaching] = useState(false);
  const [dockContext, setDockContext] = useState<DockContext | null>(null);

  const refresh = useCallback(async () => {
    if (!workspaceId) return;
    setLoading(true);
    try {
      const detail = await workspacesApi.get(workspaceId);
      setWs(detail);
    } catch {
      /* 拦截器已提示 */
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const openAllenChat = useCallback(async () => {
    if (!workspaceId) return;
    const detail = await workspacesApi.ensureChat(workspaceId);
    setWs(detail);
    if (detail.chat_conversation_id) {
      await selectConversation(detail.chat_conversation_id);
      navigate('/chat');
    }
  }, [workspaceId, selectConversation, navigate]);

  // 把工作区 Allen 入口挂到全局右侧栏
  useEffect(() => {
    if (!ws) {
      setRightPanel(null);
      return;
    }
    setRightPanel(
      <WorkspaceSidebar
        ws={ws}
        onOpenChat={() => void openAllenChat()}
      />,
    );
    return () => setRightPanel(null);
  }, [ws, openAllenChat, setRightPanel]);

  const onOpenPicker = async () => {
    setShowAdd(true);
    try {
      const list = await papersApi.getPapers({ page: 1, page_size: 100 });
      setLibraryPapers(list.items);
      setSelectedIds(new Set());
    } catch {
      /* 拦截器已提示 */
    }
  };

  const onConfirmAttach = async () => {
    if (!workspaceId || selectedIds.size === 0) return;
    setAttaching(true);
    try {
      const detail = await workspacesApi.attachPapers(workspaceId, {
        paper_ids: Array.from(selectedIds),
        role: pickerRole,
      });
      setWs(detail);
      setShowAdd(false);
      toast.success(`已加入 ${selectedIds.size} 篇`);
    } catch {
      /* 拦截器已提示 */
    } finally {
      setAttaching(false);
    }
  };

  const onDetach = async (paperId: string) => {
    if (!workspaceId) return;
    const ok = await confirmDialog({
      title: '移出工作区',
      message: '仅解除与该工作区的关联，不会删除论文本身。',
      confirmText: '移出',
    });
    if (!ok) return;
    try {
      const detail = await workspacesApi.detachPaper(workspaceId, paperId);
      setWs(detail);
    } catch {
      /* 拦截器已提示 */
    }
  };

  const onUpdateRole = async (paperId: string, role: WorkspacePaperRole) => {
    if (!workspaceId) return;
    try {
      const detail = await workspacesApi.updatePaper(workspaceId, paperId, { role });
      setWs(detail);
    } catch {
      /* 拦截器已提示 */
    }
  };

  const onRename = async () => {
    if (!ws) return;
    const next = await promptDialog({
      title: '重命名工作区',
      label: '工作区名称',
      defaultValue: ws.name,
      validate: (v) => (v ? null : '名称不能为空'),
    });
    if (next === null) return;
    try {
      const detail = await workspacesApi.update(ws.id, { name: next });
      setWs(detail);
      toast.success('已更新');
    } catch {
      /* 拦截器已提示 */
    }
  };

  const onEditQuestion = async () => {
    if (!ws) return;
    const next = await promptDialog({
      title: '编辑研究问题',
      label: '研究问题',
      defaultValue: ws.research_question || '',
      placeholder: '这个工作区要回答什么问题？',
    });
    if (next === null) return;
    try {
      const detail = await workspacesApi.update(ws.id, { research_question: next });
      setWs(detail);
    } catch {
      /* 拦截器已提示 */
    }
  };

  if (loading && !ws) {
    return (
      <div style={{ padding: 32, color: C.muted }}>加载工作区…</div>
    );
  }
  if (!ws) {
    return (
      <div style={{ padding: 32, color: C.muted }}>
        工作区不存在 ·{' '}
        <button type="button" style={BTN_GHOST} onClick={() => navigate('/research')}>
          返回列表
        </button>
      </div>
    );
  }

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        color: C.text,
      }}
    >
      <header
        style={{
          padding: '16px 24px',
          borderBottom: `1px solid ${C.border}`,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 16,
        }}
      >
        <div style={{ minWidth: 0, display: 'flex', alignItems: 'flex-start', gap: 12 }}>
          <button
            type="button"
            style={{ ...BTN_GHOST, flexShrink: 0, marginTop: 1 }}
            onClick={() => navigate('/research')}
            title="返回工作区列表"
          >
            ← 返回
          </button>
          <div style={{ minWidth: 0 }}>
            <h1 style={{ fontSize: 18, fontWeight: 700, margin: 0, lineHeight: 1.3 }}>{ws.name}</h1>
            <div style={{ fontSize: 12, color: C.muted, marginTop: 5 }}>
              研究问题：
              <span style={{ color: ws.research_question ? C.text : C.placeholder }}>
                {ws.research_question || '（未设置）'}
              </span>
            </div>
          </div>
        </div>
        {/* 编辑动作收到右侧：原本「重命名」「编辑」以文字按钮插在标题和研究问题中间，
            打断阅读，而 header 的整个右半边是空的。 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
          <button
            type="button"
            style={{ ...BTN_GHOST, padding: '6px 10px' }}
            onClick={() => void onRename()}
            title="重命名工作区"
          >
            重命名
          </button>
          <button
            type="button"
            style={{ ...BTN_GHOST, padding: '6px 10px' }}
            onClick={() => void onEditQuestion()}
            title="编辑研究问题"
          >
            改研究问题
          </button>
        </div>
      </header>

      <nav style={{ padding: '14px 24px 12px', display: 'flex' }}>
        <SegmentedTabs
          value={tab}
          onChange={(k) => setTab(k as TabKey)}
          items={[
            { key: 'reading', label: '阅读' },
            { key: 'writing', label: '写作' },
            { key: 'experiment', label: '实验设计' },
            { key: 'media', label: '多媒体' },
          ]}
        />
      </nav>

      <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: 24 }}>
        {tab === 'reading' && (
          <ReadingTab
            ws={ws}
            onOpenPicker={onOpenPicker}
            onDetach={onDetach}
            onUpdateRole={onUpdateRole}
            onContextChange={setDockContext}
            refreshWorkspace={refresh}
          />
        )}
        {tab === 'writing' && (
          <LazyBoundary label="写作区">
            <WritingWorkspace workspaceId={ws.id} onContextChange={setDockContext} />
          </LazyBoundary>
        )}
        {tab === 'experiment' && (
          <LazyBoundary label="实验设计">
            <ExperimentDesignWorkspace workspaceId={ws.id} onContextChange={setDockContext} />
          </LazyBoundary>
        )}
        {tab === 'media' && (
          <LazyBoundary label="多媒体区">
            <MultimediaWorkspace workspaceId={ws.id} onContextChange={setDockContext} />
          </LazyBoundary>
        )}
      </div>

      <WorkspaceChatDock workspaceId={ws.id} context={dockContext} />

      {showAdd && (
        <PaperPicker
          papers={libraryPapers}
          selectedIds={selectedIds}
          setSelectedIds={setSelectedIds}
          role={pickerRole}
          setRole={setPickerRole}
          existingIds={new Set(ws.papers.map((p) => p.paper_id))}
          onCancel={() => setShowAdd(false)}
          onConfirm={() => void onConfirmAttach()}
          loading={attaching}
        />
      )}
    </div>
  );
}

function ReadingTab(props: {
  ws: WorkspaceDetail;
  onOpenPicker: () => void;
  onDetach: (paperId: string) => void;
  onUpdateRole: (paperId: string, role: WorkspacePaperRole) => void;
  onContextChange?: (ctx: DockContext) => void;
  refreshWorkspace?: () => Promise<void>;
}) {
  const { ws, onOpenPicker, onDetach, onUpdateRole, onContextChange, refreshWorkspace } = props;
  const navigate = useNavigate();

  useEffect(() => {
    if (!onContextChange) return;
    const paperLines = ws.papers
      .map(
        (p) =>
          `  - paper_id=${p.paper_id} | status=${p.status} | role=${p.role} | "${(p.title || '').slice(0, 60)}"`,
      )
      .join('\n') || '  （无）';
    const preamble =
      `[阅读区上下文]\n` +
      `- 工作区 ID: ${ws.id}\n` +
      `- 研究问题: ${ws.research_question || '（未填）'}\n` +
      `- 本工作区论文（共 ${ws.papers.length} 篇）:\n${paperLines}\n` +
      `用户问"这几篇有什么关联"、"挑一篇看"等问题时，` +
      `先 get_paper_detail / get_paper_text / find_similar_papers 拿原文再综合判断；` +
      `不要凭标题猜内容。\n`;
    onContextChange({
      preamble,
      refresh: refreshWorkspace,
      label: `阅读 · ${ws.papers.length} 篇`,
    });
  }, [ws, onContextChange, refreshWorkspace]);

  const byRole = useMemo(() => {
    const groups: Record<WorkspacePaperRole, WorkspacePaper[]> = {
      reference: [],
      baseline: [],
      related: [],
      cited: [],
    };
    for (const p of ws.papers) {
      const r = (p.role as WorkspacePaperRole) || 'reference';
      groups[r] = groups[r] || [];
      groups[r].push(p);
    }
    return groups;
  }, [ws.papers]);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16, maxWidth: 920 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div>
          <div style={{ fontSize: 15, fontWeight: 600 }}>本工作区论文 · {ws.papers.length}</div>
          <div style={{ fontSize: 12, color: C.muted, marginTop: 4 }}>
            点击「打开阅读器」进入 PDF · 模块 2 将加入多颜色高亮 / 笔记 / AI 分析
          </div>
        </div>
        <button type="button" style={BTN_PRIMARY} onClick={onOpenPicker}>
          + 加入论文
        </button>
      </div>

      {ws.papers.length === 0 ? (
        <div style={{ ...CARD, textAlign: 'center', color: C.muted, padding: 28 }}>
          工作区还没有论文。点右上 "+ 加入论文" 从库里挑选。
        </div>
      ) : (
        (Object.entries(byRole) as [WorkspacePaperRole, WorkspacePaper[]][])
          .filter(([, list]) => list.length > 0)
          .map(([role, list]) => (
            <section key={role} style={CARD}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 10, color: C.text }}>
                {ROLE_LABELS[role]} · {list.length}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {list.map((p) => (
                  <div
                    key={p.paper_id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 10,
                      padding: '8px 10px',
                      borderRadius: 8,
                      border: `1px solid ${C.border}`,
                      background: C.panel,
                    }}
                  >
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div
                        style={{
                          fontSize: 13,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                        title={p.title}
                      >
                        {p.title || '(无标题)'}
                      </div>
                      <div style={{ fontSize: 11, color: C.muted, marginTop: 2 }}>
                        状态：{p.status}
                      </div>
                    </div>
                    <select
                      value={p.role}
                      onChange={(e) =>
                        onUpdateRole(p.paper_id, e.target.value as WorkspacePaperRole)
                      }
                      style={{
                        background: C.bg,
                        color: C.text,
                        border: `1px solid ${C.border}`,
                        borderRadius: 6,
                        padding: '4px 8px',
                        fontSize: 11,
                      }}
                    >
                      {(Object.keys(ROLE_LABELS) as WorkspacePaperRole[]).map((r) => (
                        <option key={r} value={r}>
                          {ROLE_LABELS[r]}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      style={BTN_GHOST}
                      onClick={() =>
                        navigate(
                          `/papers/${encodeURIComponent(p.paper_id)}/read?ws=${encodeURIComponent(ws.id)}`,
                        )
                      }
                    >
                      打开阅读器
                    </button>
                    <button
                      type="button"
                      style={BTN_GHOST}
                      onClick={() => onDetach(p.paper_id)}
                    >
                      移除
                    </button>
                  </div>
                ))}
              </div>
            </section>
          ))
      )}
    </div>
  );
}

function PaperPicker(props: {
  papers: Paper[];
  existingIds: Set<string>;
  selectedIds: Set<string>;
  setSelectedIds: (s: Set<string>) => void;
  role: WorkspacePaperRole;
  setRole: (r: WorkspacePaperRole) => void;
  onCancel: () => void;
  onConfirm: () => void;
  loading: boolean;
}) {
  const { papers, existingIds, selectedIds, setSelectedIds, role, setRole, onCancel, onConfirm, loading } = props;
  const available = useMemo(
    () => papers.filter((p) => !existingIds.has(p.id)),
    [papers, existingIds],
  );

  const toggle = (id: string) => {
    const next = new Set(selectedIds);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelectedIds(next);
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0,0,0,0.6)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 40,
      }}
      onClick={onCancel}
    >
      <div
        style={{
          ...CARD,
          width: 640,
          maxHeight: '80vh',
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div style={{ fontSize: 15, fontWeight: 600 }}>加入论文</div>
          <button type="button" style={BTN_GHOST} onClick={onCancel}>
            关闭
          </button>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: C.muted }}>
          <span>角色：</span>
          <select
            value={role}
            onChange={(e) => setRole(e.target.value as WorkspacePaperRole)}
            style={{
              background: C.bg,
              color: C.text,
              border: `1px solid ${C.border}`,
              borderRadius: 6,
              padding: '4px 8px',
              fontSize: 12,
            }}
          >
            {(Object.keys(ROLE_LABELS) as WorkspacePaperRole[]).map((r) => (
              <option key={r} value={r}>
                {ROLE_LABELS[r]}
              </option>
            ))}
          </select>
          <span style={{ marginLeft: 'auto' }}>已选 {selectedIds.size}</span>
        </div>
        <div
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            border: `1px solid ${C.border}`,
            borderRadius: 8,
            background: C.panel,
          }}
        >
          {available.length === 0 ? (
            <div style={{ padding: 16, fontSize: 12, color: C.muted, textAlign: 'center' }}>
              库里没有可加入的论文（或都已在此工作区）
            </div>
          ) : (
            available.map((p) => (
              <label
                key={p.id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 10,
                  padding: '8px 12px',
                  borderBottom: `1px solid ${C.border}`,
                  cursor: 'pointer',
                  fontSize: 13,
                }}
              >
                <input
                  type="checkbox"
                  checked={selectedIds.has(p.id)}
                  onChange={() => toggle(p.id)}
                />
                <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {p.title || '(无标题)'}
                </span>
                <span style={{ fontSize: 11, color: C.muted }}>{p.status}</span>
              </label>
            ))
          )}
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button type="button" style={BTN_GHOST} onClick={onCancel}>
            取消
          </button>
          <button
            type="button"
            style={{ ...BTN_PRIMARY, opacity: selectedIds.size && !loading ? 1 : 0.5 }}
            disabled={!selectedIds.size || loading}
            onClick={onConfirm}
          >
            {loading ? '加入中…' : `加入 ${selectedIds.size} 篇`}
          </button>
        </div>
      </div>
    </div>
  );
}


function WorkspaceSidebar(props: { ws: WorkspaceDetail; onOpenChat: () => void }) {
  const { ws, onOpenChat } = props;
  return (
    <div style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div>
        <div style={{ fontSize: 11, textTransform: 'uppercase', color: C.muted, letterSpacing: 0.06 }}>
          当前工作区
        </div>
        <div style={{ fontSize: 14, fontWeight: 600, color: C.text, marginTop: 4 }}>
          {ws.name}
        </div>
        {ws.research_question && (
          <div style={{ fontSize: 12, color: C.muted, marginTop: 6 }}>
            {ws.research_question}
          </div>
        )}
      </div>
      <button type="button" style={BTN_PRIMARY} onClick={onOpenChat}>
        在主对话区打开 Allen
      </button>
      <div style={{ fontSize: 11, color: C.muted, lineHeight: 1.6 }}>
        Allen 已绑定本工作区的对话历史，主对话区里可以直接接续。
      </div>
    </div>
  );
}
