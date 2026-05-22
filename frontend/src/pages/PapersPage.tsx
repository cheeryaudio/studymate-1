// 文献库：筛选、本地搜索、卡片与分页、按状态操作与 PDF 预览。
import type { ReactNode } from 'react';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { papersApi, tasksApi } from '../api/client';
import PdfModal from '../components/PdfModal';
import { useLayoutShell } from '../components/Layout';
import { useChatStore } from '../stores/chatStore';
import { usePapersStore } from '../stores/papersStore';
import { toast } from '../stores/toastStore';
import type { Paper, PaperStatus } from '../types';
import { librarySearchChatPrompt, paperChatPrompt } from '../utils/paperChatPrompts';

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

type BusyKey = 'download' | 'analyze' | 'vectorize' | 'preprocess';

const STATUS_TABS: { key: PaperStatus | 'all'; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'pending_review', label: '待审' },
  { key: 'vectorized', label: '已向量化' },
  { key: 'rejected', label: '已拒绝' },
];

function statusColor(st: PaperStatus): string {
  if (st === 'vectorized') return C.ok;
  if (st === 'pending_review') return C.warn;
  if (st === 'rejected') return C.err;
  if (st === 'analyzing' || st === 'downloading') return C.accent;
  return C.muted;
}

function sourceLabel(src: string): string {
  const m = src?.toLowerCase() || '';
  if (m.includes('arxiv')) return 'arXiv';
  if (m.includes('pubmed')) return 'PubMed';
  if (m.includes('semantic')) return 'Semantic Scholar';
  return src || '—';
}

export function PapersPage() {
  const navigate = useNavigate();
  const setChatIntent = useChatStore((s) => s.setChatIntent);
  const { setRightPanel } = useLayoutShell();
  const papers = usePapersStore((s) => s.papers);
  const total = usePapersStore((s) => s.total);
  const currentPage = usePapersStore((s) => s.currentPage);
  const statusFilter = usePapersStore((s) => s.statusFilter);
  const isLoading = usePapersStore((s) => s.isLoading);
  const loadPapers = usePapersStore((s) => s.loadPapers);
  const loadPendingPapers = usePapersStore((s) => s.loadPendingPapers);
  const setStatusFilter = usePapersStore((s) => s.setStatusFilter);
  const updatePaperStatus = usePapersStore((s) => s.updatePaperStatus);
  const deletePaper = usePapersStore((s) => s.deletePaper);

  const [q, setQ] = useState('');
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [pdfPaper, setPdfPaper] = useState<Paper | null>(null);
  const [busy, setBusy] = useState<Record<string, BusyKey>>({});
  const [showImport, setShowImport] = useState(false);

  const scheduleRefresh = useCallback(
    (paperId: string, action: BusyKey) => {
      setBusy((b) => ({ ...b, [paperId]: action }));
      window.setTimeout(() => {
        void loadPapers().finally(() => {
          setBusy((b) => {
            const n = { ...b };
            delete n[paperId];
            return n;
          });
        });
      }, 5000);
    },
    [loadPapers],
  );

  const submitPaperTask = useCallback(
    async (paperId: string, action: BusyKey, run: () => Promise<unknown>) => {
      try {
        await run();
        toast.success('任务已提交，请在右侧任务动态查看进度');
        scheduleRefresh(paperId, action);
      } catch {
        /* axios 拦截器已提示 */
      }
    },
    [scheduleRefresh],
  );

  useEffect(() => {
    void loadPapers(1);
    void loadPendingPapers();
  }, [loadPapers, loadPendingPapers]);

  useEffect(() => {
    setRightPanel(
      <div style={{ padding: 12, fontSize: 13, color: C.muted, borderTop: `1px solid ${C.border}` }}>
        检索与分析请用「在对话中继续」；手动下载/向量化见卡片内「高级」。
      </div>,
    );
    return () => setRightPanel(null);
  }, [setRightPanel]);

  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase();
    if (!s) return papers;
    return papers.filter(
      (p) =>
        p.title.toLowerCase().includes(s) ||
        p.abstract.toLowerCase().includes(s) ||
        p.authors.some((a) => a.toLowerCase().includes(s)),
    );
  }, [papers, q]);

  const pageSize = 12;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const preprocessingCount = useMemo(
    () => papers.filter((p) => p.status === 'preprocessing').length,
    [papers],
  );

  const toggleEx = (id: string) =>
    setExpanded((prev) => ({ ...prev, [id]: !prev[id] }));

  const goLibraryChat = () => {
    setChatIntent(librarySearchChatPrompt(q), 'ask');
    navigate('/chat');
  };

  const goPaperChat = (paper: Paper) => {
    const { message, mode } = paperChatPrompt(paper);
    setChatIntent(message, mode);
    navigate('/chat');
  };

  return (
    <div style={{ padding: 24, height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      {pdfPaper ? <PdfModal paper={pdfPaper} onClose={() => setPdfPaper(null)} /> : null}
      {showImport ? (
        <ImportPapersModal
          onClose={() => setShowImport(false)}
          onImported={() => {
            void loadPapers(1);
            void loadPendingPapers();
          }}
        />
      ) : null}
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'center' }}>
        <div>
          <h1 style={{ fontSize: 20, fontWeight: 600, color: C.text, margin: '0 0 8px' }}>文献库</h1>
          <p style={{ margin: 0, color: C.muted, fontSize: 13 }}>
            检索与深度分析请优先在对话中进行；本页用于浏览与高级手动任务。
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <button
          type="button"
          onClick={goLibraryChat}
          style={{
            border: `1px solid ${C.accent}`,
            borderRadius: 10,
            background: 'transparent',
            color: C.accent,
            cursor: 'pointer',
            padding: '10px 14px',
            fontWeight: 600,
          }}
        >
          在对话中检索
        </button>
        <button
          type="button"
          onClick={() => setShowImport(true)}
          style={{
            border: 'none',
            borderRadius: 10,
            background: C.accent,
            color: '#fff',
            cursor: 'pointer',
            padding: '10px 14px',
            fontWeight: 600,
          }}
        >
          导入文献
        </button>
        </div>
      </div>
      {preprocessingCount > 0 && (
        <div
          style={{
            marginBottom: 14,
            border: `1px solid ${C.warn}`,
            background: '#3a2a12',
            color: '#fde68a',
            borderRadius: 10,
            padding: '10px 12px',
            display: 'flex',
            alignItems: 'center',
            gap: 12,
          }}
        >
          <span>有 {preprocessingCount} 篇文献卡在预处理阶段</span>
          <button
            type="button"
            onClick={() =>
              void (async () => {
                try {
                  const res = await papersApi.fixStuckPapers();
                  toast.success(`已重新触发 ${res.triggered} 篇`);
                  await loadPapers(currentPage);
                } catch {
                  toast.error('一键修复失败');
                }
              })()
            }
            style={{
              border: `1px solid ${C.warn}`,
              background: 'transparent',
              color: '#fde68a',
              borderRadius: 8,
              cursor: 'pointer',
              padding: '4px 10px',
              fontSize: 12,
            }}
          >
            一键修复
          </button>
        </div>
      )}

      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          gap: 12,
          alignItems: 'center',
          marginBottom: 16,
        }}
      >
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          {STATUS_TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              onClick={() => setStatusFilter(t.key)}
              style={{
                padding: '8px 14px',
                borderRadius: 8,
                border: `1px solid ${statusFilter === t.key ? C.accent : C.border}`,
                background: statusFilter === t.key ? '#242736' : 'transparent',
                color: statusFilter === t.key ? C.text : C.muted,
                cursor: 'pointer',
                fontSize: 13,
              }}
            >
              {t.label}
            </button>
          ))}
        </div>
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="本地搜索标题 / 作者 / 摘要…"
          style={{
            marginLeft: 'auto',
            minWidth: 200,
            flex: '1 1 200px',
            maxWidth: 360,
            padding: '10px 12px',
            borderRadius: 8,
            border: `1px solid ${C.border}`,
            background: C.card,
            color: C.text,
            outline: 'none',
          }}
        />
      </div>

      <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
        {isLoading && papers.length === 0 ? (
          <div style={{ color: C.muted }}>加载中…</div>
        ) : filtered.length === 0 ? (
          <div style={{ color: C.placeholder, padding: 32, textAlign: 'center' }}>暂无文献</div>
        ) : (
          <div
            style={{
              display: 'grid',
              gap: 14,
              gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))',
            }}
          >
            {filtered.map((p) => (
              <article
                key={p.id}
                style={{
                  background: C.panel,
                  border: `1px solid ${C.border}`,
                  borderRadius: 12,
                  padding: 14,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'flex-start' }}>
                  <div style={{ display: 'flex', gap: 8, flex: 1, minWidth: 0, alignItems: 'flex-start' }}>
                    <h2
                      style={{
                        margin: 0,
                        fontSize: 15,
                        fontWeight: 600,
                        color: C.text,
                        lineHeight: 1.35,
                        flex: 1,
                        minWidth: 0,
                      }}
                    >
                      {p.title || '(无标题)'}
                    </h2>
                    {p.local_path != null && String(p.local_path).trim() ? (
                      <>
                        <button
                          type="button"
                          title="阅读与翻译"
                          onClick={() => navigate(`/papers/${encodeURIComponent(p.id)}/read`)}
                          style={{
                            ...iconBtn(C.ok),
                            flexShrink: 0,
                          }}
                        >
                          阅读
                        </button>
                        <button
                          type="button"
                          title="预览 PDF"
                          onClick={() => setPdfPaper(p)}
                          style={{
                            ...iconBtn(C.accent),
                            flexShrink: 0,
                          }}
                        >
                          PDF
                        </button>
                      </>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    title="删除（软删除）"
                    onClick={() => void deletePaper(p.id)}
                    style={{ ...iconBtn(C.muted), flexShrink: 0 }}
                  >
                    删除
                  </button>
                </div>
                <PaperActions
                  paper={p}
                  busy={busy[p.id]}
                  onContinueInChat={() => goPaperChat(p)}
                  onDownload={() => void submitPaperTask(p.id, 'download', () => tasksApi.triggerDownload(p.id))}
                  onAnalyze={() => void submitPaperTask(p.id, 'analyze', () => tasksApi.triggerAnalyze(p.id))}
                  onVectorize={() =>
                    void submitPaperTask(p.id, 'vectorize', () => tasksApi.triggerVectorize(p.id))
                  }
                  onApprove={() => void updatePaperStatus(p.id, 'preprocessing')}
                  onReject={() => void updatePaperStatus(p.id, 'rejected')}
                  onReanalyze={() => void updatePaperStatus(p.id, 'downloaded')}
                  onRetryPreprocess={() =>
                    void submitPaperTask(p.id, 'preprocess', () => papersApi.triggerPreprocess(p.id))
                  }
                />
                <div style={{ fontSize: 12, color: C.muted }}>
                  {(p.authors || []).slice(0, 3).join(' · ')}
                  {(p.authors || []).length > 3 ? ' …' : ''}
                </div>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                  <span
                    style={{
                      fontSize: 11,
                      padding: '2px 8px',
                      borderRadius: 6,
                      background: '#242736',
                      color: C.muted,
                    }}
                  >
                    {sourceLabel(p.source)}
                  </span>
                  <span
                    style={{
                      fontSize: 11,
                      padding: '2px 8px',
                      borderRadius: 6,
                      background: '#242736',
                      color: statusColor(p.status),
                      border: `1px solid ${C.border}`,
                    }}
                  >
                    {p.status}
                  </span>
                  {p.relevance_score != null && (
                    <span style={{ fontSize: 11, color: C.muted }}>
                      相关性 {p.relevance_score.toFixed(2)}
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => toggleEx(p.id)}
                  style={{
                    alignSelf: 'flex-start',
                    border: 'none',
                    background: 'transparent',
                    color: C.accent,
                    cursor: 'pointer',
                    fontSize: 12,
                    padding: 0,
                  }}
                >
                  {expanded[p.id] ? '收起摘要' : '展开摘要'}
                </button>
                {expanded[p.id] && (
                  <p
                    style={{
                      margin: 0,
                      fontSize: 13,
                      color: C.muted,
                      lineHeight: 1.5,
                      whiteSpace: 'pre-wrap',
                    }}
                  >
                    {p.abstract || '（无摘要）'}
                  </p>
                )}
              </article>
            ))}
          </div>
        )}
      </div>

      <div
        style={{
          marginTop: 16,
          paddingTop: 12,
          borderTop: `1px solid ${C.border}`,
          display: 'flex',
          alignItems: 'center',
          gap: 12,
          justifyContent: 'center',
          color: C.muted,
          fontSize: 13,
        }}
      >
        <button
          type="button"
          disabled={currentPage <= 1}
          onClick={() => void loadPapers(currentPage - 1)}
          style={pageBtn(currentPage <= 1)}
        >
          上一页
        </button>
        <span>
          第 {currentPage} / {totalPages} 页（共 {total} 条）
        </span>
        <button
          type="button"
          disabled={currentPage >= totalPages}
          onClick={() => void loadPapers(currentPage + 1)}
          style={pageBtn(currentPage >= totalPages)}
        >
          下一页
        </button>
      </div>
    </div>
  );
}

function PaperActions({
  paper: p,
  busy,
  onContinueInChat,
  onDownload,
  onAnalyze,
  onVectorize,
  onApprove,
  onReject,
  onReanalyze,
  onRetryPreprocess,
}: {
  paper: Paper;
  busy?: BusyKey;
  onContinueInChat: () => void;
  onDownload: () => void;
  onAnalyze: () => void;
  onVectorize: () => void;
  onApprove: () => void;
  onReject: () => void;
  onReanalyze: () => void;
  onRetryPreprocess: () => void;
}) {
  const st = p.status;
  const hasPath = !!(p.local_path && String(p.local_path).trim());

  const row = (children: ReactNode) => (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>{children}</div>
  );

  const actBtn = (label: string, onClick: () => void, opts?: { disabled?: boolean; color?: string }) => (
    <button
      type="button"
      disabled={opts?.disabled}
      onClick={onClick}
      style={textActBtn(opts?.disabled ?? false, opts?.color ?? C.text)}
    >
      {label}
    </button>
  );

  const manualBody = (() => {
  if (st === 'found') {
    const loading = busy === 'download';
    return row(
      actBtn(loading ? '下载中...' : '下载 PDF', onDownload, {
        disabled: loading,
        color: C.accent,
      }),
    );
  }
  if (st === 'downloading') {
    return row(actBtn('下载中...', () => {}, { disabled: true }));
  }
  if (st === 'downloaded') {
    const loading = busy === 'analyze';
    return row(
      actBtn(loading ? '分析中...' : '开始分析', onAnalyze, {
        disabled: loading,
        color: C.accent,
      }),
    );
  }
  if (st === 'analyzing') {
    return row(actBtn('分析中...', () => {}, { disabled: true }));
  }
  if (st === 'pending_review') {
    return row(
      <>
        {actBtn('确认入库', onApprove, { color: C.ok })}
        {actBtn('拒绝', onReject, { color: C.err })}
      </>,
    );
  }
  if (st === 'preprocessing') {
    const loading = busy === 'preprocess';
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {row(actBtn('预处理中...', () => {}, { disabled: true }))}
        <button
          type="button"
          onClick={onRetryPreprocess}
          disabled={loading}
          style={{
            alignSelf: 'flex-start',
            border: 'none',
            background: 'transparent',
            color: loading ? C.placeholder : C.muted,
            cursor: loading ? 'not-allowed' : 'pointer',
            fontSize: 11,
            padding: 0,
            textDecoration: 'underline',
          }}
        >
          {loading ? '重新触发中...' : '重新触发'}
        </button>
      </div>
    );
  }
  if (st === 'pending_vectorize') {
    const loading = busy === 'vectorize';
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {row(
          actBtn(loading ? '向量化中...' : '立即向量化', onVectorize, {
            disabled: loading,
            color: C.warn,
          }),
        )}
        <span style={{ fontSize: 11, color: C.muted }}>或等待自动处理（每 60 秒）</span>
      </div>
    );
  }
  if (st === 'vectorized') {
    return row(actBtn('已入库', () => {}, { disabled: true, color: C.ok }));
  }
  if (st === 'rejected') {
    if (hasPath) {
      return row(actBtn('重新分析', onReanalyze, { color: C.accent }));
    }
    const loading = busy === 'download';
    return row(
      actBtn(loading ? '下载中...' : '重新下载', onDownload, {
        disabled: loading,
        color: C.accent,
      }),
    );
  }
  return null;
  })();

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <button
        type="button"
        onClick={onContinueInChat}
        style={{
          alignSelf: 'flex-start',
          border: 'none',
          borderRadius: 8,
          background: C.accent,
          color: '#fff',
          cursor: 'pointer',
          padding: '6px 12px',
          fontSize: 12,
          fontWeight: 600,
        }}
      >
        在对话中继续
      </button>
      {manualBody ? (
        <details style={{ fontSize: 12, color: C.muted }}>
          <summary style={{ cursor: 'pointer', color: C.muted, userSelect: 'none' }}>
            高级：手动任务
          </summary>
          <div style={{ marginTop: 8 }}>{manualBody}</div>
        </details>
      ) : null}
    </div>
  );
}

function ImportPapersModal({
  onClose,
  onImported,
}: {
  onClose: () => void;
  onImported: () => void;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);

  const addFiles = (list: FileList | File[]) => {
    const incoming = Array.from(list).filter((file) => file.name.toLowerCase().endsWith('.pdf'));
    setFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}`));
      return [...prev, ...incoming.filter((f) => !seen.has(`${f.name}:${f.size}`))];
    });
  };

  const submit = async () => {
    if (!files.length) {
      toast.error('请先选择 PDF 文件');
      return;
    }
    setUploading(true);
    try {
      const imported = await papersApi.importPapers(files);
      toast.success(`已导入 ${imported.length} 篇文献，可继续分析或入库`);
      onImported();
      onClose();
    } catch {
      /* axios 拦截器已提示 */
    } finally {
      setUploading(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1000,
        background: 'rgba(0,0,0,0.55)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 24,
      }}
      onClick={onClose}
    >
      <div
        style={{
          width: 'min(640px, 100%)',
          borderRadius: 14,
          border: `1px solid ${C.border}`,
          background: C.panel,
          padding: 18,
          color: C.text,
          boxShadow: '0 20px 60px rgba(0,0,0,0.35)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'center' }}>
          <div>
            <h2 style={{ margin: 0, fontSize: 18 }}>导入已有文献</h2>
            <p style={{ margin: '6px 0 0', color: C.muted, fontSize: 13 }}>
              拖入 PDF 后会自动预处理并向量化，完成后状态为「已向量化」，对话即可 RAG 检索。
            </p>
          </div>
          <button type="button" onClick={onClose} style={textActBtn(false, C.muted)}>
            关闭
          </button>
        </div>

        <label
          onDragEnter={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={(e) => {
            e.preventDefault();
            setDragging(false);
          }}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            addFiles(e.dataTransfer.files);
          }}
          style={{
            marginTop: 16,
            minHeight: 150,
            borderRadius: 12,
            border: `1px dashed ${dragging ? C.accent : C.border}`,
            background: dragging ? '#242736' : C.card,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 8,
            cursor: 'pointer',
            color: C.muted,
            textAlign: 'center',
            padding: 18,
          }}
        >
          <input
            type="file"
            accept="application/pdf,.pdf"
            multiple
            style={{ display: 'none' }}
            onChange={(e) => {
              if (e.target.files) addFiles(e.target.files);
              e.currentTarget.value = '';
            }}
          />
          <div style={{ color: C.text, fontWeight: 600 }}>拖拽 PDF 到这里</div>
          <div style={{ fontSize: 13 }}>或点击选择多个 PDF 文件</div>
        </label>

        {files.length ? (
          <div style={{ marginTop: 14, display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 180, overflowY: 'auto' }}>
            {files.map((file) => (
              <div
                key={`${file.name}:${file.size}`}
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  gap: 8,
                  alignItems: 'center',
                  padding: '8px 10px',
                  borderRadius: 8,
                  background: C.card,
                  border: `1px solid ${C.border}`,
                  fontSize: 13,
                }}
              >
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{file.name}</span>
                <button
                  type="button"
                  onClick={() => setFiles((prev) => prev.filter((f) => f !== file))}
                  style={{ ...textActBtn(false, C.err), flexShrink: 0 }}
                >
                  移除
                </button>
              </div>
            ))}
          </div>
        ) : null}

        <div style={{ marginTop: 16, display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
          <button type="button" onClick={onClose} disabled={uploading} style={textActBtn(uploading, C.muted)}>
            取消
          </button>
          <button
            type="button"
            onClick={() => void submit()}
            disabled={uploading || files.length === 0}
            style={{
              border: 'none',
              borderRadius: 10,
              background: uploading || files.length === 0 ? C.border : C.accent,
              color: '#fff',
              cursor: uploading || files.length === 0 ? 'not-allowed' : 'pointer',
              padding: '9px 14px',
              fontWeight: 600,
            }}
          >
            {uploading ? '导入中...' : `导入 ${files.length} 个文件`}
          </button>
        </div>
      </div>
    </div>
  );
}

function textActBtn(disabled: boolean, color: string): React.CSSProperties {
  return {
    padding: '6px 10px',
    borderRadius: 8,
    border: `1px solid ${C.border}`,
    background: disabled ? '#1a1d27' : '#242736',
    color: disabled ? C.placeholder : color,
    cursor: disabled ? 'not-allowed' : 'pointer',
    fontSize: 12,
  };
}

function iconBtn(color: string): React.CSSProperties {
  return {
    minWidth: 32,
    height: 32,
    padding: '0 8px',
    borderRadius: 8,
    border: `1px solid #2d3148`,
    background: '#242736',
    color,
    cursor: 'pointer',
    fontSize: 14,
  };
}

function pageBtn(dis: boolean): React.CSSProperties {
  return {
    padding: '8px 16px',
    borderRadius: 8,
    border: `1px solid ${C.border}`,
    background: dis ? '#1a1d27' : '#242736',
    color: dis ? C.placeholder : C.text,
    cursor: dis ? 'not-allowed' : 'pointer',
  };
}
