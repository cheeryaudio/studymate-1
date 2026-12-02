// 论文写作工作台：基于 TipTap 的多章节编辑 + Allen 引用 / 润色流。
// 布局：左侧主编辑区（A4 纸张样式）+ 右侧功能栏。
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { EditorContent, useEditor, type Editor } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import Placeholder from '@tiptap/extension-placeholder';
import 'katex/dist/katex.min.css';
import { MathInline, MathBlock } from './mathNode';

import { Citation } from './citationMark';
import { SlideOutOnDelete } from './SlideOutOnDelete';
import type { DockContext } from './WorkspaceChatDock';
import { Badge } from './ui/Badge';
import { Skeleton } from './ui/Skeleton';
import { documentsApi } from '../api/client';
import { confirmDialog, promptDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import { C } from '../theme/colors';
import type {
  CitationCandidate,
  DocumentCitation,
  DocumentSection,
  DocumentSummary,
  PaperDocument,
} from '../types';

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

const SECTION_LABEL: Record<string, string> = {
  abstract: '摘要',
  intro: '引言',
  related: '相关工作',
  body: '正文',
  discussion: '总结与展望',
  acknowledgement: '致谢',
  references: '参考文献',
  custom: '自定义',
};

const DEBOUNCE_MS = 800;

interface WritingWorkspaceProps {
  workspaceId: string;
  onContextChange?: (ctx: DockContext) => void;
}

export function WritingWorkspace({ workspaceId, onContextChange }: WritingWorkspaceProps) {
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [activeDoc, setActiveDoc] = useState<PaperDocument | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [deletingDocId, setDeletingDocId] = useState<string | null>(null);
  const uploadRef = useRef<HTMLInputElement | null>(null);

  const refreshList = useCallback(async () => {
    const list = await documentsApi.list(workspaceId);
    setDocs(list);
    return list;
  }, [workspaceId]);

  useEffect(() => {
    (async () => {
      setLoading(true);
      try {
        await refreshList();
        // 不再自动打开第一篇 —— 空状态展示「开始写作 / 编辑文档」两个入口
      } catch {
        /* 拦截器已提示 */
      } finally {
        setLoading(false);
      }
    })();
  }, [refreshList]);

  const openDoc = async (id: string) => {
    const doc = await documentsApi.get(id);
    setActiveDoc(doc);
    setPickerOpen(false);
  };

  const refreshWriting = useCallback(async () => {
    try {
      if (activeDoc) {
        const fresh = await documentsApi.get(activeDoc.id);
        setActiveDoc(fresh);
      }
      await refreshList();
    } catch {
      /* 拦截器已提示 */
    }
  }, [activeDoc, refreshList]);

  // 推送当前写作上下文给共享的 Allen 对话框
  useEffect(() => {
    if (!onContextChange) return;
    onContextChange(buildWritingContext(workspaceId, activeDoc, refreshWriting));
  }, [activeDoc, workspaceId, refreshWriting, onContextChange]);

  /** 直接创建并打开文档；不再弹 prompt，标题用默认值，用户可在头部重命名。 */
  const createDocument = async (useTemplate: boolean, title?: string) => {
    const finalTitle = (title ?? '').trim() || (useTemplate ? '未命名论文' : '空白文档');
    setCreating(true);
    try {
      const doc = await documentsApi.create({
        workspace_id: workspaceId,
        title: finalTitle,
        use_template: useTemplate,
      });
      await refreshList();
      setActiveDoc(doc);
      toast.success('已创建');
    } catch {
      /* 拦截器已提示 */
    } finally {
      setCreating(false);
    }
  };

  const onDeleteDoc = async (id: string) => {
    const ok = await confirmDialog({
      title: '删除文档',
      message: '章节内容与引用列表都会清空，不可恢复。',
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    setDeletingDocId(id);
    window.setTimeout(() => {
      void (async () => {
        try {
          await documentsApi.remove(id);
          const list = await refreshList();
          if (activeDoc?.id === id) {
            if (list.length > 0) await openDoc(list[0].id);
            else setActiveDoc(null);
          }
        } catch {
          /* 拦截器已提示 */
        } finally {
          setDeletingDocId((cur) => (cur === id ? null : cur));
        }
      })();
    }, 350);
  };

  const onUpload = async (file: File) => {
    setCreating(true);
    try {
      const doc = await documentsApi.upload(workspaceId, file);
      await refreshList();
      setActiveDoc(doc);
      toast.success('文件已导入为文档');
    } catch {
      /* 拦截器已提示 */
    } finally {
      setCreating(false);
    }
  };

  const onRename = async () => {
    if (!activeDoc) return;
    const next = await promptDialog({
      title: '重命名文档',
      label: '文档标题',
      defaultValue: activeDoc.title,
      validate: (v) => (v ? null : '标题不能为空'),
    });
    if (next === null) return;
    try {
      const doc = await documentsApi.updateMeta(activeDoc.id, { title: next });
      setActiveDoc(doc);
      await refreshList();
    } catch {
      /* 拦截器已提示 */
    }
  };

  const onExportPdf = () => {
    if (!activeDoc) return;
    // 用浏览器自带打印 → 另存为 PDF。print CSS 仅保留 .paper-page 与正文。
    document.body.classList.add('printing-paper');
    const cleanup = () => {
      document.body.classList.remove('printing-paper');
      window.removeEventListener('afterprint', cleanup);
    };
    window.addEventListener('afterprint', cleanup);
    window.print();
  };

  return (
    <div style={{ display: 'flex', gap: 16, height: '100%', minHeight: 0 }}>
      {/* 左：主编辑区 */}
      <div
        style={{
          flex: 1,
          minWidth: 0,
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
          overflow: 'hidden',
        }}
      >
        {!activeDoc ? (
          <EmptyState
            loading={loading}
            creating={creating}
            hasDocs={docs.length > 0}
            onStartWriting={() => void createDocument(false)}
            onPickExisting={() => setPickerOpen(true)}
          />
        ) : (
          <DocumentEditor
            doc={activeDoc}
            onDocChange={setActiveDoc}
            onRename={onRename}
            onDelete={() => onDeleteDoc(activeDoc.id)}
            onClose={() => setActiveDoc(null)}
          />
        )}
      </div>

      {/* 右：功能栏 */}
      <aside
        className="writing-sidebar"
        style={{
          width: 240,
          flexShrink: 0,
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div style={{ fontSize: 11, color: C.muted, padding: '2px 2px 4px' }}>操作</div>
          <button
            type="button"
            style={{ ...BTN_PRIMARY, width: '100%', opacity: creating ? 0.6 : 1 }}
            onClick={() => void createDocument(false)}
            disabled={creating}
            title="只含一节「正文」的空白文档"
          >
            开始写作（新建空白）
          </button>
          <button
            type="button"
            style={{ ...BTN_GHOST, width: '100%' }}
            onClick={() => void createDocument(true)}
            disabled={creating}
            title="按 7 节模板新建（摘要 / 引言 / 相关工作 / 正文 / 总结与展望 / 致谢 / 参考文献）"
          >
            按模板新建论文
          </button>
          <input
            type="file"
            accept=".md,.markdown,.txt,.docx,.pdf,.html,.htm,.rtf,text/plain,text/markdown,text/html,application/pdf,application/rtf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ref={uploadRef}
            style={{ display: 'none' }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void onUpload(f);
              e.target.value = '';
            }}
          />
          <button
            type="button"
            style={{ ...BTN_GHOST, width: '100%' }}
            onClick={() => uploadRef.current?.click()}
            disabled={creating}
          >
            导入文档
          </button>
          <button
            type="button"
            style={{ ...BTN_GHOST, width: '100%', opacity: activeDoc ? 1 : 0.5 }}
            onClick={onExportPdf}
            disabled={!activeDoc}
            title={activeDoc ? '通过浏览器打印对话框另存为 PDF' : '请先打开或新建一篇文档'}
          >
            导出 PDF
          </button>
        </div>

        <div style={{ fontSize: 11, color: C.muted, padding: '6px 2px 2px' }}>文档</div>
        <div style={{ ...CARD, padding: 8, flex: 1, minHeight: 0, overflowY: 'auto' }}>
          {loading ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, padding: 4 }}>
              <Skeleton h={28} />
              <Skeleton h={28} w="80%" />
              <Skeleton h={28} w="65%" />
            </div>
          ) : docs.length === 0 ? (
            <div style={{ color: C.muted, fontSize: 12, padding: 8 }}>
              还没有文档，点上面「开始写作」。
            </div>
          ) : (
            docs.map((d) => (
              <SlideOutOnDelete
                key={d.id}
                deleting={deletingDocId === d.id}
                style={{ marginBottom: 4 }}
              >
              <button
                type="button"
                onClick={() => void openDoc(d.id)}
                style={{
                  display: 'block',
                  width: '100%',
                  textAlign: 'left',
                  background: activeDoc?.id === d.id ? C.panel : 'transparent',
                  border: `1px solid ${activeDoc?.id === d.id ? C.borderStrong : 'transparent'}`,
                  borderRadius: 6,
                  padding: '6px 8px',
                  color: C.text,
                  fontSize: 12,
                  cursor: 'pointer',
                }}
              >
                <div
                  style={{
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    fontWeight: 600,
                  }}
                  title={d.title}
                >
                  {d.title}
                </div>
                <div style={{ display: 'flex', gap: 4, marginTop: 4 }}>
                  <Badge>{d.section_count} 节</Badge>
                  <Badge tone={d.citation_count > 0 ? 'accent' : 'neutral'}>
                    {d.citation_count} 引用
                  </Badge>
                </div>
              </button>
              </SlideOutOnDelete>
            ))
          )}
        </div>
      </aside>

      {pickerOpen && (
        <DocumentPickerModal
          docs={docs}
          onCancel={() => setPickerOpen(false)}
          onPick={(id) => void openDoc(id)}
        />
      )}
    </div>
  );
}

function EmptyState(props: {
  loading: boolean;
  creating: boolean;
  hasDocs: boolean;
  onStartWriting: () => void;
  onPickExisting: () => void;
}) {
  const { loading, creating, hasDocs, onStartWriting, onPickExisting } = props;
  if (loading) {
    return (
      <div style={{ ...CARD, padding: 32, textAlign: 'center', color: C.muted, margin: 'auto' }}>
        加载中…
      </div>
    );
  }
  return (
    <div
      style={{
        flex: 1,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 20,
        padding: 24,
      }}
    >
      <BigActionCard
        title="开始写作"
        subtitle="创建一篇新的空白文档"
        primary
        disabled={creating}
        onClick={onStartWriting}
        icon="✎"
      />
      <BigActionCard
        title="编辑文档"
        subtitle={hasDocs ? '从已有文档中选一篇打开' : '暂无文档，先点开始写作'}
        disabled={!hasDocs}
        onClick={onPickExisting}
        icon="≡"
      />
    </div>
  );
}

function BigActionCard(props: {
  title: string;
  subtitle: string;
  icon: string;
  primary?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  const { title, subtitle, icon, primary, disabled, onClick } = props;
  return (
    <button
      type="button"
      className="big-action-card"
      onClick={onClick}
      disabled={disabled}
      style={{
        width: 260,
        height: 240,
        borderRadius: 16,
        border: `1px solid ${primary ? C.borderStrong : C.border}`,
        background: primary ? C.card : C.panel,
        color: C.text,
        cursor: disabled ? 'not-allowed' : 'pointer',
        opacity: disabled ? 0.5 : 1,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 14,
        padding: 28,
      }}
    >
      <div
        style={{
          fontSize: 44,
          color: primary ? C.text : C.muted,
          lineHeight: 1,
          fontFamily: "'Newsreader', Georgia, serif",
          fontWeight: 500,
        }}
      >
        {icon}
      </div>
      <div style={{ fontSize: 20, fontWeight: 600, letterSpacing: '-0.01em' }}>{title}</div>
      <div style={{ fontSize: 12, color: C.muted, textAlign: 'center', lineHeight: 1.5 }}>
        {subtitle}
      </div>
    </button>
  );
}

function DocumentPickerModal(props: {
  docs: DocumentSummary[];
  onCancel: () => void;
  onPick: (id: string) => void;
}) {
  const { docs, onCancel, onPick } = props;
  return (
    <Modal onCancel={onCancel} width={520}>
      <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 12 }}>选择要编辑的文档</div>
      {docs.length === 0 ? (
        <div style={{ color: C.muted, fontSize: 12, padding: 12 }}>暂无文档。</div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 420, overflowY: 'auto' }}>
          {docs.map((d) => (
            <button
              key={d.id}
              type="button"
              onClick={() => onPick(d.id)}
              style={{
                display: 'block',
                width: '100%',
                textAlign: 'left',
                background: C.panel,
                border: `1px solid ${C.border}`,
                borderRadius: 8,
                padding: '10px 12px',
                color: C.text,
                fontSize: 13,
                cursor: 'pointer',
              }}
            >
              <div style={{ fontWeight: 600 }}>{d.title}</div>
              <div style={{ color: C.muted, fontSize: 11, marginTop: 4 }}>
                {d.section_count} 节 · {d.citation_count} 引用
              </div>
            </button>
          ))}
        </div>
      )}
      <div style={{ marginTop: 12, display: 'flex', justifyContent: 'flex-end' }}>
        <button type="button" style={BTN_GHOST} onClick={onCancel}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function buildWritingContext(
  workspaceId: string,
  doc: PaperDocument | null,
  refresh: () => Promise<void>,
): DockContext {
  if (!doc) {
    return {
      preamble:
        `[写作区上下文]\n` +
        `- 工作区 ID: ${workspaceId}\n` +
        `- 当前没有打开任何文档。要操作文档，先让用户从右侧选一篇，或建议新建。\n`,
      refresh,
      label: '写作 · 未选中文档',
    };
  }
  const sectionLines = doc.sections
    .map((s) => `  - ${s.id} / ${s.title || s.kind} / ${(s.content || '').length} 字`)
    .join('\n');
  const citationLines = doc.citations.length
    ? doc.citations
        .map((c) => `  - [${c.number}] paper_id=${c.paper_id} title="${c.title.slice(0, 50)}"`)
        .join('\n')
    : '  （无）';
  const preamble =
    `[写作区上下文]\n` +
    `- 工作区 ID: ${workspaceId}\n` +
    `- 当前文档 ID: ${doc.id}\n` +
    `- 当前文档标题: ${doc.title}\n` +
    `- 章节（section_id / 标题 / 当前字数）:\n${sectionLines}\n` +
    `- 已有引用编号:\n${citationLines}\n` +
    `当用户要求改写 / 加引用 / 审稿时，请用 read_document / update_document_section / ` +
    `append_to_document_section / add_document_citation 工具直接操作，` +
    `操作前用一句话告诉用户你要改哪节。\n`;
  return {
    preamble,
    refresh,
    label: `写作 · ${doc.title}`,
  };
}

type SaveState = 'idle' | 'saving' | 'saved';

function DocumentEditor(props: {
  doc: PaperDocument;
  onDocChange: (doc: PaperDocument) => void;
  onRename: () => void;
  onDelete: () => void;
  onClose: () => void;
}) {
  const { doc, onDocChange, onRename, onDelete, onClose } = props;
  const [activeEditor, setActiveEditor] = useState<Editor | null>(null);
  const [saveState, setSaveState] = useState<SaveState>('idle');
  const [lastSavedAt, setLastSavedAt] = useState<number | null>(null);
  const [, forceTick] = useState(0);

  // 订阅 active editor 的选区/事务，强刷工具条按钮的 active 高亮
  useEffect(() => {
    if (!activeEditor) return;
    const bump = () => forceTick((t) => t + 1);
    activeEditor.on('selectionUpdate', bump);
    activeEditor.on('transaction', bump);
    return () => {
      activeEditor.off('selectionUpdate', bump);
      activeEditor.off('transaction', bump);
    };
  }, [activeEditor]);

  const wordCount = useMemo(() => {
    return doc.sections.reduce((sum, s) => sum + countChars(s.content), 0);
  }, [doc.sections]);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12, minHeight: 0, height: '100%' }}>
      {/* 文档头部操作条（打印时隐藏） */}
      <div
        className="writing-doc-header"
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          flexShrink: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, minWidth: 0 }}>
          <button type="button" style={BTN_GHOST} onClick={onClose} title="返回">
            ← 返回
          </button>
          <div
            style={{
              fontSize: 16,
              fontWeight: 600,
              letterSpacing: '-0.01em',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
            title={doc.title}
          >
            {doc.title}
          </div>
          <button type="button" style={BTN_GHOST} onClick={onRename}>
            重命名
          </button>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
          <StatusBar state={saveState} lastSavedAt={lastSavedAt} wordCount={wordCount} />
          <button type="button" style={{ ...BTN_GHOST, color: C.err }} onClick={onDelete}>
            删除文档
          </button>
        </div>
      </div>

      {/* 滚动容器 —— A4 纸张样式 + 浮动格式工具条 */}
      <div
        className="paper-scroll"
        style={{
          flex: 1,
          minHeight: 0,
          overflowY: 'auto',
          padding: '12px 0 24px',
        }}
      >
        <FormatToolbar editor={activeEditor} />
        <div className="paper-page">
          <div className="paper-page-inner">
            <div className="paper-title">{doc.title}</div>
            {doc.sections.map((s) => (
              <SectionEditor
                key={s.id}
                doc={doc}
                section={s}
                onDocChange={onDocChange}
                onFocus={(ed) => setActiveEditor(ed)}
                onSaveStateChange={(state) => {
                  setSaveState(state);
                  if (state === 'saved') setLastSavedAt(Date.now());
                }}
              />
            ))}
            <ReferencesSection doc={doc} onDocChange={onDocChange} />
          </div>
        </div>
      </div>
    </div>
  );
}

function StatusBar(props: { state: SaveState; lastSavedAt: number | null; wordCount: number }) {
  const { state, lastSavedAt, wordCount } = props;
  // 让"几秒前"自动刷新
  const [, tick] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => tick((n) => n + 1), 15000);
    return () => window.clearInterval(id);
  }, []);

  let dotClass = 'dot idle';
  let label = '草稿';
  if (state === 'saving') {
    dotClass = 'dot saving';
    label = '保存中…';
  } else if (state === 'saved') {
    dotClass = 'dot saved';
    label = lastSavedAt ? `已保存 · ${formatRelative(lastSavedAt)}` : '已保存';
  }
  return (
    <div className="doc-status-bar">
      <span>
        <span className={dotClass} />
        {label}
      </span>
      <span style={{ color: C.borderStrong }}>·</span>
      <span>{wordCount.toLocaleString()} 字</span>
    </div>
  );
}

function formatRelative(ts: number): string {
  const diff = Math.max(0, Date.now() - ts);
  const sec = Math.floor(diff / 1000);
  if (sec < 5) return '刚刚';
  if (sec < 60) return `${sec} 秒前`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} 分钟前`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr} 小时前`;
  return new Date(ts).toLocaleString('zh-CN');
}

function countChars(content: string): number {
  return (content || '')
    .replace(/<[^>]+>/g, '')
    .replace(/\[\d+\]/g, '')
    .replace(/\s+/g, '')
    .length;
}

function FormatToolbar(props: { editor: Editor | null }) {
  const { editor } = props;
  const can = editor;
  const fire = (fn: (chain: ReturnType<Editor['chain']>) => unknown) => {
    if (!editor) return;
    fn(editor.chain().focus());
  };
  // 用 mousedown preventDefault 防止失焦
  const guard = (e: React.MouseEvent) => e.preventDefault();

  const btn = (key: string, label: string, isActive: boolean, onClick: () => void) => (
    <button
      key={key}
      type="button"
      className={isActive ? 'is-active' : ''}
      disabled={!can}
      onMouseDown={guard}
      onClick={onClick}
      title={label}
    >
      {label}
    </button>
  );

  return (
    <div className="format-toolbar paper-print-hide">
      {btn('b', 'B', !!editor?.isActive('bold'), () => fire((c) => c.toggleBold().run()))}
      {btn('i', 'I', !!editor?.isActive('italic'), () => fire((c) => c.toggleItalic().run()))}
      <span className="sep" />
      {btn('h2', 'H2', !!editor?.isActive('heading', { level: 2 }), () =>
        fire((c) => c.toggleHeading({ level: 2 }).run()),
      )}
      {btn('h3', 'H3', !!editor?.isActive('heading', { level: 3 }), () =>
        fire((c) => c.toggleHeading({ level: 3 }).run()),
      )}
      <span className="sep" />
      {btn('ul', '• 列表', !!editor?.isActive('bulletList'), () =>
        fire((c) => c.toggleBulletList().run()),
      )}
      {btn('ol', '1. 列表', !!editor?.isActive('orderedList'), () =>
        fire((c) => c.toggleOrderedList().run()),
      )}
      <span className="sep" />
      {btn('quote', '引用块', !!editor?.isActive('blockquote'), () =>
        fire((c) => c.toggleBlockquote().run()),
      )}
      {btn('code', '代码', !!editor?.isActive('code'), () => fire((c) => c.toggleCode().run()))}
      <span className="sep" />
      {btn('math-inline', '∑ 公式', false, () => {
        if (!editor) return;
        const { from, to, empty } = editor.state.selection;
        const seed = empty ? '' : editor.state.doc.textBetween(from, to, ' ');
        void (async () => {
          const latex = await promptDialog({
            title: '插入行内公式',
            label: 'LaTeX',
            defaultValue: seed,
            placeholder: '例：x^2 + y^2',
            validate: (v) => (v ? null : '公式不能为空'),
          });
          if (latex == null) return;
          editor.chain().focus().insertContent({ type: 'mathInline', attrs: { latex } }).run();
        })();
      })}
      {btn('math-block', '∑ 公式块', false, () => {
        if (!editor) return;
        const { from, to, empty } = editor.state.selection;
        const seed = empty ? '' : editor.state.doc.textBetween(from, to, ' ');
        void (async () => {
          const latex = await promptDialog({
            title: '插入公式块',
            label: 'LaTeX',
            defaultValue: seed,
            placeholder: '例：\\sum_{i=1}^n x_i',
            validate: (v) => (v ? null : '公式不能为空'),
          });
          if (latex == null) return;
          editor.chain().focus().insertContent({ type: 'mathBlock', attrs: { latex } }).run();
        })();
      })}
    </div>
  );
}

function buildCitationMap(citations: DocumentCitation[]): Map<number, DocumentCitation> {
  return new Map(citations.map((c) => [c.number, c]));
}

/** 把数据库里的 markdown content 渲染到编辑器：
 *  我们用 `[N]`（方括号 + 数字）作为引用占位符，渲染时替换成 <citation-mark> 视觉单元；
 *  保存时再把视觉单元转回 `[N]`。简单直接，避免侵入 ProseMirror schema。
 */
function renderContentWithCitations(content: string, citations: DocumentCitation[]): string {
  const map = buildCitationMap(citations);
  return (content || '').replace(/\[(\d+)\]/g, (_match, num) => {
    const n = Number(num);
    const c = map.get(n);
    if (!c) return `[${n}]`;
    const safeTitle = c.title.replace(/"/g, '&quot;');
    return `<span class="cite-mark" data-cite="${n}" title="${safeTitle}">[${n}]</span>`;
  });
}

function serializeContentFromHtml(html: string): string {
  const parsed = html
    .replace(/<span[^>]*class="cite-mark"[^>]*>(\[\d+\])<\/span>/g, '$1')
    .replace(/&nbsp;/g, ' ');
  return parsed;
}

function SectionEditor(props: {
  doc: PaperDocument;
  section: DocumentSection;
  onDocChange: (doc: PaperDocument) => void;
  onFocus?: (editor: Editor) => void;
  onSaveStateChange?: (state: SaveState) => void;
}) {
  const { doc, section, onDocChange, onFocus, onSaveStateChange } = props;
  const lastSavedRef = useRef<string>(section.content);
  const debounceRef = useRef<number | null>(null);
  const [bubble, setBubble] = useState<BubbleState | null>(null);
  const [polishPreview, setPolishPreview] = useState<{
    original: string;
    polished: string;
    from: number;
    to: number;
  } | null>(null);
  const [suggestions, setSuggestions] = useState<{
    selectionText: string;
    items: CitationCandidate[];
    from: number;
    to: number;
  } | null>(null);
  const [suggestBusy, setSuggestBusy] = useState(false);
  const [polishBusy, setPolishBusy] = useState(false);

  const editor = useEditor({
    extensions: [
      StarterKit.configure({}),
      Placeholder.configure({
        placeholder: ({ node }) =>
          node.type.name === 'paragraph' ? `在此撰写「${section.title || SECTION_LABEL[section.kind] || '章节'}」…` : '',
      }),
      Citation,
      MathInline,
      MathBlock,
    ],
    content: renderContentWithCitations(section.content, doc.citations),
    editorProps: {
      attributes: {
        class: 'tiptap-prose paper-prose',
      },
    },
    onSelectionUpdate({ editor }) {
      const { from, to, empty } = editor.state.selection;
      if (empty || from === to) {
        setBubble(null);
        return;
      }
      const text = editor.state.doc.textBetween(from, to, ' ');
      if (!text.trim()) {
        setBubble(null);
        return;
      }
      const coord = editor.view.coordsAtPos(from);
      setBubble({
        text,
        from,
        to,
        x: Math.min(coord.left, window.innerWidth - 220),
        y: Math.max(coord.top - 44, 12),
      });
    },
    onBlur() {
      setBubble(null);
    },
    onFocus({ editor }) {
      onFocus?.(editor);
    },
    onUpdate({ editor }) {
      const html = editor.getHTML();
      const md = serializeContentFromHtml(html);
      if (md === lastSavedRef.current) return;
      if (debounceRef.current) window.clearTimeout(debounceRef.current);
      onSaveStateChange?.('saving');
      debounceRef.current = window.setTimeout(() => {
        lastSavedRef.current = md;
        void documentsApi
          .updateSection(doc.id, section.id, { content: md })
          .then((updated) => {
            onDocChange(updated);
            onSaveStateChange?.('saved');
          })
          .catch(() => {
            /* 拦截器已提示 */
            onSaveStateChange?.('idle');
          });
      }, DEBOUNCE_MS);
    },
  });

  useEffect(() => {
    if (!editor) return;
    const html = renderContentWithCitations(section.content, doc.citations);
    if (editor.getHTML() !== html) {
      editor.commands.setContent(html, false);
    }
    lastSavedRef.current = section.content;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.citations, editor]);

  useEffect(() => {
    if (!editor) return;
    if (section.content !== lastSavedRef.current) {
      const html = renderContentWithCitations(section.content, doc.citations);
      editor.commands.setContent(html, false);
      lastSavedRef.current = section.content;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [section.content, editor]);

  const onAskCitation = async () => {
    if (!bubble) return;
    setSuggestBusy(true);
    try {
      const items = await documentsApi.suggestCitations(doc.id, {
        selection_text: bubble.text,
        top_k: 5,
      });
      setSuggestions({ selectionText: bubble.text, items, from: bubble.from, to: bubble.to });
    } catch {
      /* 拦截器已提示 */
    } finally {
      setSuggestBusy(false);
    }
  };

  const onPickCitation = async (cand: CitationCandidate) => {
    if (!suggestions || !editor) return;
    const updated = await documentsApi.addCitation(doc.id, cand.paper_id);
    const cit = updated.citations.find((c) => c.paper_id === cand.paper_id);
    if (!cit) {
      onDocChange(updated);
      return;
    }
    const insertText = ` [${cit.number}]`;
    editor
      .chain()
      .focus()
      .insertContentAt(suggestions.to, insertText)
      .run();
    const html = editor.getHTML();
    const md = serializeContentFromHtml(html);
    lastSavedRef.current = md;
    const saved = await documentsApi.updateSection(doc.id, section.id, { content: md });
    onDocChange(saved);
    setSuggestions(null);
    setBubble(null);
    toast.success(`已添加引用 [${cit.number}]`);
  };

  const onPolish = async () => {
    if (!bubble) return;
    setPolishBusy(true);
    try {
      const res = await documentsApi.polish(doc.id, { selection_text: bubble.text });
      setPolishPreview({
        original: res.original,
        polished: res.polished,
        from: bubble.from,
        to: bubble.to,
      });
    } catch {
      /* 拦截器已提示 */
    } finally {
      setPolishBusy(false);
    }
  };

  const onAcceptPolish = async () => {
    if (!polishPreview || !editor) return;
    editor
      .chain()
      .focus()
      .insertContentAt({ from: polishPreview.from, to: polishPreview.to }, polishPreview.polished)
      .run();
    const html = editor.getHTML();
    const md = serializeContentFromHtml(html);
    lastSavedRef.current = md;
    const saved = await documentsApi.updateSection(doc.id, section.id, { content: md });
    onDocChange(saved);
    setPolishPreview(null);
    setBubble(null);
    toast.success('已替换为润色后版本');
  };

  return (
    <section className="paper-section">
      <div className="paper-section-heading">
        <div className="paper-section-title">
          {section.title || SECTION_LABEL[section.kind] || '章节'}
        </div>
        <div className="paper-section-kind">{SECTION_LABEL[section.kind] || section.kind}</div>
      </div>
      <EditorContent editor={editor} />

      {bubble && (
        <SelectionBubble
          bubble={bubble}
          suggestBusy={suggestBusy}
          polishBusy={polishBusy}
          onSuggestCitation={() => void onAskCitation()}
          onPolish={() => void onPolish()}
          onClose={() => setBubble(null)}
        />
      )}

      {suggestions && (
        <CitationSuggestionsModal
          selectionText={suggestions.selectionText}
          items={suggestions.items}
          existingCitations={doc.citations}
          onCancel={() => setSuggestions(null)}
          onPick={(c) => void onPickCitation(c)}
        />
      )}

      {polishPreview && (
        <PolishPreviewModal
          original={polishPreview.original}
          polished={polishPreview.polished}
          onCancel={() => setPolishPreview(null)}
          onAccept={() => void onAcceptPolish()}
        />
      )}
    </section>
  );
}

interface BubbleState {
  text: string;
  from: number;
  to: number;
  x: number;
  y: number;
}

function SelectionBubble(props: {
  bubble: BubbleState;
  suggestBusy: boolean;
  polishBusy: boolean;
  onSuggestCitation: () => void;
  onPolish: () => void;
  onClose: () => void;
}) {
  const { bubble, suggestBusy, polishBusy, onSuggestCitation, onPolish, onClose } = props;
  return (
    <div
      role="toolbar"
      className="writing-selection-bubble"
      onMouseDown={(e) => e.preventDefault()}
      style={{
        position: 'fixed',
        left: bubble.x,
        top: bubble.y,
        zIndex: 1000,
        display: 'flex',
        gap: 6,
        borderRadius: 999,
        padding: 4,
        background: C.card,
        border: `1px solid ${C.border}`,
        boxShadow: '0 8px 24px rgba(0,0,0,0.35)',
      }}
    >
      <button
        type="button"
        disabled={suggestBusy}
        onClick={onSuggestCitation}
        style={miniBtn(suggestBusy)}
      >
        {suggestBusy ? '检索中…' : '找引用'}
      </button>
      <button
        type="button"
        disabled={polishBusy}
        onClick={onPolish}
        style={miniBtn(polishBusy)}
      >
        {polishBusy ? '润色中…' : '润色'}
      </button>
      <button type="button" onClick={onClose} style={miniBtn(false, true)}>
        关闭
      </button>
    </div>
  );
}

function CitationSuggestionsModal(props: {
  selectionText: string;
  items: CitationCandidate[];
  existingCitations: DocumentCitation[];
  onCancel: () => void;
  onPick: (c: CitationCandidate) => void;
}) {
  const { selectionText, items, existingCitations, onCancel, onPick } = props;
  const existingPaperIds = useMemo(
    () => new Set(existingCitations.map((c) => c.paper_id)),
    [existingCitations],
  );
  return (
    <Modal onCancel={onCancel} width={640}>
      <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 8 }}>引用候选 · Allen 找到 {items.length} 篇</div>
      <blockquote
        style={{
          margin: '0 0 12px',
          padding: 10,
          borderLeft: `3px solid ${C.borderStrong}`,
          background: C.panel,
          color: C.text,
          fontSize: 12,
          maxHeight: 96,
          overflowY: 'auto',
        }}
      >
        {selectionText}
      </blockquote>
      {items.length === 0 ? (
        <div style={{ color: C.muted, fontSize: 12, padding: 12 }}>
          没有找到匹配文献。可能选段过短，或者库内尚未有相关向量。
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 360, overflowY: 'auto' }}>
          {items.map((c) => {
            const already = existingPaperIds.has(c.paper_id);
            return (
              <div
                key={c.paper_id}
                style={{
                  border: `1px solid ${C.border}`,
                  borderRadius: 8,
                  padding: 10,
                  background: C.panel,
                  color: C.text,
                  fontSize: 12,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{c.title || '(无标题)'}</div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    {c.in_workspace ? (
                      <span style={{ color: C.ok, fontSize: 10 }}>本工作区</span>
                    ) : null}
                    <span style={{ color: C.muted, fontSize: 10 }}>score {c.score.toFixed(2)}</span>
                  </div>
                </div>
                <div style={{ color: C.muted, fontSize: 11, marginTop: 4 }}>
                  {c.authors.slice(0, 4).join('；') || '—'}
                  {c.arxiv_id ? `  ·  arXiv:${c.arxiv_id}` : ''}
                  {c.year ? `  ·  ${c.year}` : ''}
                </div>
                {c.matched_text ? (
                  <div
                    style={{
                      color: C.muted,
                      fontSize: 11,
                      marginTop: 6,
                      borderLeft: `2px solid ${C.border}`,
                      paddingLeft: 8,
                      maxHeight: 64,
                      overflow: 'hidden',
                    }}
                  >
                    {c.matched_text}
                  </div>
                ) : null}
                <div style={{ marginTop: 8, display: 'flex', justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    style={{ ...BTN_PRIMARY, opacity: already ? 0.6 : 1 }}
                    onClick={() => onPick(c)}
                  >
                    {already ? '复用编号并插入' : '采纳引用 + 加入参考文献'}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
      <div style={{ marginTop: 12, display: 'flex', justifyContent: 'flex-end' }}>
        <button type="button" style={BTN_GHOST} onClick={onCancel}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function PolishPreviewModal(props: {
  original: string;
  polished: string;
  onCancel: () => void;
  onAccept: () => void;
}) {
  const { original, polished, onCancel, onAccept } = props;
  return (
    <Modal onCancel={onCancel} width={720}>
      <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 8 }}>润色对比</div>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
        <div>
          <div style={{ color: C.muted, fontSize: 11, marginBottom: 4 }}>原文</div>
          <div style={previewBox()}>{original}</div>
        </div>
        <div>
          <div style={{ color: C.muted, fontSize: 11, marginBottom: 4 }}>润色后</div>
          <div style={previewBox(true)}>{polished}</div>
        </div>
      </div>
      <div style={{ marginTop: 12, display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
        <button type="button" style={BTN_GHOST} onClick={onCancel}>
          拒绝
        </button>
        <button type="button" style={BTN_PRIMARY} onClick={onAccept}>
          接受并覆盖选段
        </button>
      </div>
    </Modal>
  );
}

function ReferencesSection(props: {
  doc: PaperDocument;
  onDocChange: (doc: PaperDocument) => void;
}) {
  const { doc, onDocChange } = props;
  const refsSection = doc.sections.find((s) => s.kind === 'references');
  if (doc.citations.length === 0 && !refsSection) return null;
  return (
    <section className="paper-section paper-references">
      <div className="paper-section-heading">
        <div className="paper-section-title">参考文献</div>
        <div className="paper-section-kind">自动维护 · 按引用顺序编号</div>
      </div>
      {doc.citations.length === 0 ? (
        <div style={{ color: C.muted, fontSize: 12 }}>暂无引用。选中段落点"找引用"按钮即可添加。</div>
      ) : (
        <ol style={{ margin: 0, paddingLeft: 24, lineHeight: 1.8, fontSize: 13 }}>
          {doc.citations.map((c) => (
            <li key={c.id} style={{ marginBottom: 4 }}>
              <span style={{ color: '#1a1a1a' }}>{c.title || '(无标题)'}</span>
              {c.authors.length > 0 ? (
                <span style={{ color: '#525252', marginLeft: 6 }}>· {c.authors.slice(0, 4).join('；')}</span>
              ) : null}
              {c.year ? <span style={{ color: '#525252', marginLeft: 6 }}>· {c.year}</span> : null}
              {c.arxiv_id ? <span style={{ color: '#525252', marginLeft: 6 }}>· arXiv:{c.arxiv_id}</span> : null}
              <button
                type="button"
                className="paper-print-hide"
                onClick={async () => {
                  const ok = await confirmDialog({
                    title: `移除引用 [${c.number}]`,
                    message: '这不会自动删除正文里的标号，请手动调整。',
                    confirmText: '移除',
                    danger: true,
                  });
                  if (!ok) return;
                  const updated = await documentsApi.removeCitation(doc.id, c.id);
                  onDocChange(updated);
                }}
                style={{ ...BTN_GHOST, marginLeft: 8, fontSize: 10, padding: '2px 6px' }}
              >
                移除
              </button>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Modal(props: { onCancel: () => void; width: number; children: React.ReactNode }) {
  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0,0,0,0.55)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 1100,
      }}
      onClick={props.onCancel}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: C.card,
          border: `1px solid ${C.border}`,
          borderRadius: 12,
          padding: 18,
          width: props.width,
          maxWidth: '92vw',
          maxHeight: '85vh',
          overflow: 'auto',
          color: C.text,
        }}
      >
        {props.children}
      </div>
    </div>
  );
}

function miniBtn(disabled: boolean, ghost = false): React.CSSProperties {
  return {
    border: ghost ? `1px solid ${C.border}` : 'none',
    background: ghost ? 'transparent' : C.borderStrong,
    color: C.text,
    padding: '6px 10px',
    borderRadius: 999,
    fontSize: 12,
    cursor: disabled ? 'not-allowed' : 'pointer',
    opacity: disabled ? 0.6 : 1,
  };
}

function previewBox(emphasis = false): React.CSSProperties {
  return {
    background: C.panel,
    border: `1px solid ${C.border}`,
    borderRadius: 8,
    padding: 10,
    fontSize: 12,
    lineHeight: 1.6,
    maxHeight: 280,
    overflowY: 'auto',
    color: emphasis ? C.text : C.muted,
    whiteSpace: 'pre-wrap',
  };
}
