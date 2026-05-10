// 文献库：筛选、本地搜索、卡片与分页。
import React, { useEffect, useMemo, useState } from 'react';

import { useLayoutShell } from '../components/Layout';
import { usePapersStore } from '../stores/papersStore';
import type { PaperStatus } from '../types';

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

  useEffect(() => {
    void loadPapers(1);
    void loadPendingPapers();
  }, [loadPapers, loadPendingPapers]);

  useEffect(() => {
    setRightPanel(
      <div style={{ padding: 12, fontSize: 13, color: C.muted }}>
        在此页使用筛选与分页管理文献；待定文献请在「对话」页侧栏处理。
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

  const toggleEx = (id: string) =>
    setExpanded((prev) => ({ ...prev, [id]: !prev[id] }));

  return (
    <div style={{ padding: 24, height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <div style={{ marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, color: C.text, margin: '0 0 8px' }}>文献库</h1>
        <p style={{ margin: 0, color: C.muted, fontSize: 13 }}>浏览、筛选与更新文献处理状态</p>
      </div>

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
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <h2
                    style={{
                      margin: 0,
                      fontSize: 15,
                      fontWeight: 600,
                      color: C.text,
                      lineHeight: 1.35,
                      flex: 1,
                    }}
                  >
                    {p.title || '(无标题)'}
                  </h2>
                  <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
                    {p.status === 'pending_review' && (
                      <>
                        <button
                          type="button"
                          title="确认入库"
                          onClick={() => void updatePaperStatus(p.id, 'preprocessing')}
                          style={iconBtn(C.ok)}
                        >
                          ✓
                        </button>
                        <button
                          type="button"
                          title="拒绝"
                          onClick={() => void updatePaperStatus(p.id, 'rejected')}
                          style={iconBtn(C.err)}
                        >
                          ✗
                        </button>
                      </>
                    )}
                    {p.status === 'downloaded' && (
                      <button
                        type="button"
                        title="开始分析"
                        onClick={() => void updatePaperStatus(p.id, 'analyzing')}
                        style={iconBtn(C.accent)}
                      >
                        ▶
                      </button>
                    )}
                    <button
                      type="button"
                      title="删除（软删除）"
                      onClick={() => void deletePaper(p.id)}
                      style={iconBtn(C.muted)}
                    >
                      🗑
                    </button>
                  </div>
                </div>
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

function iconBtn(color: string): React.CSSProperties {
  return {
    width: 32,
    height: 32,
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
