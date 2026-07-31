// 结构化抽取表（Elicit 式综述矩阵）：选论文 × 自定义列 → 后端逐格 LLM 抽取 + 证据回溯。
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { extractionsApi, papersApi } from '../api/client';
import { Button, EmptyState, PageHeader, PageShell } from '../components/ui';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import type {
  ExtractionCell,
  ExtractionStatus,
  ExtractionTable,
  ExtractionTableListItem,
  Paper,
} from '../types';
import { C } from '../theme/colors';
import { Plus, RefreshCw, Trash2, X, ArrowLeft, Table2 } from 'lucide-react';

// 拉全部已向量化文献。后端 page_size 上限 100，故分页累加（库可能 >100 篇）。
async function loadAllVectorized(): Promise<Paper[]> {
  const all: Paper[] = [];
  for (let page = 1; page <= 50; page++) {
    const res = await papersApi.getPapers({ status: 'vectorized', page, page_size: 100 });
    all.push(...res.items);
    if (res.items.length === 0 || all.length >= res.total) break;
  }
  return all;
}

const STATUS_LABEL: Record<ExtractionStatus, string> = {
  pending: '排队中',
  running: '抽取中',
  done: '完成',
  failed: '失败',
  partial: '部分完成',
};

function statusColor(s: ExtractionStatus): string {
  if (s === 'done') return C.text;
  if (s === 'failed') return C.errText;
  if (s === 'partial' || s === 'running' || s === 'pending') return C.muted;
  return C.muted;
}

const card: React.CSSProperties = {
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: 12,
};

const btn: React.CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  padding: '7px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.text,
  fontSize: 13,
  cursor: 'pointer',
};

const primaryBtn: React.CSSProperties = {
  ...btn,
  background: C.accentBtn,
  color: C.accentBtnText,
  border: 'none',
  fontWeight: 600,
};

const input: React.CSSProperties = {
  width: '100%',
  padding: '8px 10px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: C.panel,
  color: C.text,
  fontSize: 13,
  outline: 'none',
};

export function ExtractionsPage() {
  const [list, setList] = useState<ExtractionTableListItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const loadList = useCallback(async () => {
    try {
      setList(await extractionsApi.list());
    } catch {
      toast.error('加载抽取表列表失败');
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  return (
    <PageShell width="normal">
      <PageHeader
        icon={<Table2 size={19} strokeWidth={2} />}
        title="结构化抽取表"
        description="选一组文献、定义要抽取的列（如样本量、方法、结论），系统逐篇 LLM 抽取并附原文证据。"
        actions={
          selectedId || creating ? null : (
            <Button variant="primary" icon={<Plus size={14} />} onClick={() => setCreating(true)}>
              新建抽取表
            </Button>
          )
        }
      />

      {selectedId ? (
        <ExtractionDetail
          id={selectedId}
          onBack={() => {
            setSelectedId(null);
            void loadList();
          }}
          onDeleted={() => {
            setSelectedId(null);
            void loadList();
          }}
        />
      ) : creating ? (
        <CreateForm
          onCancel={() => setCreating(false)}
          onCreated={(t) => {
            setCreating(false);
            void loadList();
            setSelectedId(t.id);
          }}
        />
      ) : (
        <>
          {list.length === 0 ? (
            <EmptyState
              icon={<Table2 size={28} strokeWidth={1.4} />}
              title="还没有抽取表"
              description="选一组文献、定义几列（样本量、方法、结论…），系统逐篇抽取并附原文证据。"
              action={
                <Button variant="primary" icon={<Plus size={14} />} onClick={() => setCreating(true)}>
                  新建抽取表
                </Button>
              }
            />
          ) : (
            <div style={{ display: 'grid', gap: 10 }}>
              {list.map((t) => (
                <button
                  key={t.id}
                  onClick={() => setSelectedId(t.id)}
                  style={{
                    ...card,
                    padding: '14px 16px',
                    textAlign: 'left',
                    cursor: 'pointer',
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 12,
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>{t.name}</div>
                    <div style={{ fontSize: 12, color: C.muted, marginTop: 3 }}>
                      {t.paper_count} 篇 · {t.column_count} 列 ·{' '}
                      {new Date(t.created_at).toLocaleString()}
                    </div>
                  </div>
                  <span style={{ fontSize: 12, color: statusColor(t.status), flexShrink: 0 }}>
                    {STATUS_LABEL[t.status]}
                  </span>
                </button>
              ))}
            </div>
          )}
        </>
      )}
    </PageShell>
  );
}

// ---------------- 新建表单 ----------------

const DEFAULT_COLUMNS = [
  { name: '研究问题', prompt: '这篇论文要解决的核心研究问题是什么？' },
  { name: '方法', prompt: '论文采用了什么方法、模型或实验/观测手段？' },
  { name: '主要结论', prompt: '论文得出的主要结论或发现是什么？' },
];

function CreateForm({
  onCancel,
  onCreated,
}: {
  onCancel: () => void;
  onCreated: (t: ExtractionTable) => void;
}) {
  const [name, setName] = useState('未命名抽取表');
  const [papers, setPapers] = useState<Paper[]>([]);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [search, setSearch] = useState('');
  const [columns, setColumns] = useState(DEFAULT_COLUMNS.map((c) => ({ ...c })));
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        setPapers(await loadAllVectorized());
      } catch {
        toast.error('加载文献失败');
      }
    })();
  }, []);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return papers;
    return papers.filter((p) => p.title.toLowerCase().includes(q));
  }, [papers, search]);

  const togglePaper = (id: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });

  const setCol = (i: number, patch: Partial<{ name: string; prompt: string }>) =>
    setColumns((cols) => cols.map((c, idx) => (idx === i ? { ...c, ...patch } : c)));

  const submit = async () => {
    const cols = columns.filter((c) => c.name.trim() && c.prompt.trim());
    if (picked.size === 0) return toast.error('请至少选择一篇文献');
    if (cols.length === 0) return toast.error('请至少定义一列（含名称与抽取要求）');
    setSubmitting(true);
    try {
      const t = await extractionsApi.create({
        name: name.trim() || '未命名抽取表',
        paper_ids: [...picked],
        columns: cols,
      });
      toast.success('已开始抽取');
      onCreated(t);
    } catch {
      toast.error('创建失败');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div style={{ ...card, padding: 18 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
        <h2 style={{ fontSize: 16, fontWeight: 600, margin: 0 }}>新建抽取表</h2>
        <button style={btn} onClick={onCancel}>
          <X size={14} /> 取消
        </button>
      </div>

      <label style={{ fontSize: 12, color: C.muted }}>表名</label>
      <input style={{ ...input, margin: '6px 0 16px' }} value={name} onChange={(e) => setName(e.target.value)} />

      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 18 }}>
        {/* 论文选择 */}
        <div>
          <div style={{ fontSize: 12, color: C.muted, marginBottom: 6 }}>
            选择文献（已向量化）· 已选 {picked.size}
          </div>
          <input
            style={{ ...input, marginBottom: 8 }}
            placeholder="搜索标题…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <div style={{ maxHeight: 320, overflowY: 'auto', display: 'grid', gap: 4 }}>
            {filtered.map((p) => (
              <label
                key={p.id}
                style={{
                  display: 'flex',
                  gap: 8,
                  alignItems: 'flex-start',
                  padding: '7px 9px',
                  borderRadius: 8,
                  background: picked.has(p.id) ? 'rgba(255,255,255,0.06)' : C.panel,
                  border: `1px solid ${C.border}`,
                  cursor: 'pointer',
                  fontSize: 12.5,
                }}
              >
                <input
                  type="checkbox"
                  checked={picked.has(p.id)}
                  onChange={() => togglePaper(p.id)}
                  style={{ marginTop: 2 }}
                />
                <span style={{ color: C.textSecondary, lineHeight: 1.35 }}>{p.title}</span>
              </label>
            ))}
            {filtered.length === 0 && (
              <div style={{ color: C.muted, fontSize: 12, padding: 8 }}>没有已向量化的文献。</div>
            )}
          </div>
        </div>

        {/* 列定义 */}
        <div>
          <div style={{ fontSize: 12, color: C.muted, marginBottom: 6 }}>抽取列</div>
          <div style={{ display: 'grid', gap: 10 }}>
            {columns.map((col, i) => (
              <div key={i} style={{ border: `1px solid ${C.border}`, borderRadius: 8, padding: 10 }}>
                <div style={{ display: 'flex', gap: 6, marginBottom: 6 }}>
                  <input
                    style={{ ...input, flex: 1 }}
                    placeholder="列名（如：样本量）"
                    value={col.name}
                    onChange={(e) => setCol(i, { name: e.target.value })}
                  />
                  {columns.length > 1 && (
                    <button
                      style={{ ...btn, padding: '6px 8px' }}
                      onClick={() => setColumns((cols) => cols.filter((_, idx) => idx !== i))}
                      title="删除此列"
                    >
                      <Trash2 size={13} />
                    </button>
                  )}
                </div>
                <textarea
                  style={{ ...input, minHeight: 52, resize: 'vertical' }}
                  placeholder="抽取要求（向 LLM 提问，如：该研究的样本量是多少？）"
                  value={col.prompt}
                  onChange={(e) => setCol(i, { prompt: e.target.value })}
                />
              </div>
            ))}
          </div>
          <button
            style={{ ...btn, marginTop: 10 }}
            onClick={() => setColumns((cols) => [...cols, { name: '', prompt: '' }])}
          >
            <Plus size={14} /> 添加列
          </button>
        </div>
      </div>

      <div style={{ marginTop: 18, display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
        <button style={btn} onClick={onCancel}>
          取消
        </button>
        <button style={{ ...primaryBtn, opacity: submitting ? 0.6 : 1 }} disabled={submitting} onClick={submit}>
          {submitting ? '创建中…' : '开始抽取'}
        </button>
      </div>
    </div>
  );
}

// ---------------- 详情（矩阵 + 轮询 + 证据） ----------------

function ExtractionDetail({
  id,
  onBack,
  onDeleted,
}: {
  id: string;
  onBack: () => void;
  onDeleted: () => void;
}) {
  const [table, setTable] = useState<ExtractionTable | null>(null);
  const [titles, setTitles] = useState<Record<string, string>>({});
  const [activeCell, setActiveCell] = useState<ExtractionCell | null>(null);
  const [addingCol, setAddingCol] = useState(false);
  const [newCol, setNewCol] = useState({ name: '', prompt: '' });
  const pollRef = useRef<number | null>(null);

  const fetchTable = useCallback(async () => {
    try {
      const t = await extractionsApi.get(id);
      setTable(t);
      return t;
    } catch {
      toast.error('加载抽取表失败');
      return null;
    }
  }, [id]);

  // 拉论文标题映射（用于行头）
  useEffect(() => {
    (async () => {
      try {
        const m: Record<string, string> = {};
        (await loadAllVectorized()).forEach((p) => (m[p.id] = p.title));
        setTitles(m);
      } catch {
        /* 标题缺失时回退显示 paper_id */
      }
    })();
  }, []);

  // 轮询：running/pending 时每 3s 刷新，完成即停
  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      const t = await fetchTable();
      if (cancelled) return;
      const running = t && (t.status === 'running' || t.status === 'pending');
      if (running) {
        pollRef.current = window.setTimeout(tick, 3000);
      }
    };
    void tick();
    return () => {
      cancelled = true;
      if (pollRef.current) window.clearTimeout(pollRef.current);
    };
  }, [fetchTable]);

  const cellMap = useMemo(() => {
    const m: Record<string, ExtractionCell> = {};
    table?.cells.forEach((c) => (m[`${c.paper_id}::${c.column_key}`] = c));
    return m;
  }, [table]);

  if (!table) {
    return <div style={{ color: C.muted, fontSize: 13 }}>加载中…</div>;
  }

  const rerun = async () => {
    try {
      await extractionsApi.rerun(id);
      toast.success('已重跑未完成单元格');
      void fetchTable();
    } catch {
      toast.error('重跑失败');
    }
  };

  const remove = async () => {
    const ok = await confirmDialog({
      title: '删除抽取表',
      message: `将删除「${table.name}」及其所有抽取结果。`,
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    try {
      await extractionsApi.remove(id);
      onDeleted();
    } catch {
      toast.error('删除失败');
    }
  };

  const submitNewCol = async () => {
    if (!newCol.name.trim() || !newCol.prompt.trim()) return toast.error('列名与抽取要求不能为空');
    try {
      await extractionsApi.addColumn(id, newCol);
      setAddingCol(false);
      setNewCol({ name: '', prompt: '' });
      void fetchTable();
    } catch {
      toast.error('添加列失败');
    }
  };

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
        <button style={btn} onClick={onBack}>
          <ArrowLeft size={14} /> 返回
        </button>
        <div style={{ fontSize: 16, fontWeight: 600 }}>{table.name}</div>
        <span style={{ fontSize: 12, color: statusColor(table.status) }}>
          {STATUS_LABEL[table.status]} · {table.cells_done}/{table.cells_total}
          {table.cells_failed > 0 ? ` · 失败 ${table.cells_failed}` : ''}
        </span>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
          <button style={btn} onClick={() => setAddingCol((v) => !v)}>
            <Plus size={14} /> 加列
          </button>
          <button style={btn} onClick={rerun}>
            <RefreshCw size={14} /> 重跑
          </button>
          <button style={{ ...btn, color: C.errText }} onClick={remove}>
            <Trash2 size={14} /> 删除
          </button>
        </div>
      </div>

      {table.error_message && (
        <div style={{ fontSize: 12, color: C.errText, marginBottom: 10 }}>{table.error_message}</div>
      )}

      {addingCol && (
        <div style={{ ...card, padding: 12, marginBottom: 12, display: 'flex', gap: 8, alignItems: 'center' }}>
          <input
            style={{ ...input, maxWidth: 180 }}
            placeholder="列名"
            value={newCol.name}
            onChange={(e) => setNewCol((c) => ({ ...c, name: e.target.value }))}
          />
          <input
            style={{ ...input, flex: 1 }}
            placeholder="抽取要求（向 LLM 提问）"
            value={newCol.prompt}
            onChange={(e) => setNewCol((c) => ({ ...c, prompt: e.target.value }))}
          />
          <button style={primaryBtn} onClick={submitNewCol}>
            添加
          </button>
        </div>
      )}

      {/* 矩阵 */}
      <div style={{ ...card, overflow: 'auto', maxHeight: '62vh' }}>
        <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: 12.5 }}>
          <thead>
            <tr>
              <th style={thStyle(true)}>文献</th>
              {table.columns.map((col) => (
                <th key={col.key} style={thStyle(false)} title={col.prompt}>
                  {col.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.paper_ids.map((pid) => (
              <tr key={pid}>
                <td style={{ ...tdStyle, ...stickyCol, fontWeight: 500, color: C.textSecondary }}>
                  {titles[pid] || pid}
                </td>
                {table.columns.map((col) => {
                  const cell = cellMap[`${pid}::${col.key}`];
                  return (
                    <td
                      key={col.key}
                      style={{
                        ...tdStyle,
                        cursor: cell ? 'pointer' : 'default',
                        color: cell?.status === 'failed' ? C.errText : C.text,
                      }}
                      onClick={() => cell && setActiveCell(cell)}
                    >
                      {!cell || cell.status === 'pending' || cell.status === 'running' ? (
                        <span style={{ color: C.muted }}>抽取中…</span>
                      ) : cell.status === 'failed' ? (
                        <span title={cell.error_message || ''}>失败</span>
                      ) : (
                        <span>{cell.value}</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {activeCell && (
        <EvidencePanel cell={activeCell} titles={titles} onClose={() => setActiveCell(null)} />
      )}
    </div>
  );
}

function EvidencePanel({
  cell,
  titles,
  onClose,
}: {
  cell: ExtractionCell;
  titles: Record<string, string>;
  onClose: () => void;
}) {
  return (
    <div
      style={{
        position: 'fixed',
        right: 0,
        top: 0,
        bottom: 0,
        width: 400,
        maxWidth: '90vw',
        background: C.panel,
        borderLeft: `1px solid ${C.borderStrong}`,
        padding: 18,
        overflowY: 'auto',
        zIndex: 50,
        boxShadow: '-12px 0 40px rgba(0,0,0,0.5)',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <div style={{ fontSize: 13, fontWeight: 600 }}>单元格详情</div>
        <button style={btn} onClick={onClose}>
          <X size={14} />
        </button>
      </div>
      <div style={{ fontSize: 12, color: C.muted, marginBottom: 4 }}>{titles[cell.paper_id] || cell.paper_id}</div>
      <div style={{ fontSize: 14, color: C.text, marginBottom: 16, lineHeight: 1.5 }}>
        {cell.value || (cell.error_message ? `失败：${cell.error_message}` : '—')}
      </div>
      <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>
        证据片段 {cell.evidence?.length ? `(${cell.evidence.length})` : '（无：来自正文回退）'}
      </div>
      <div style={{ display: 'grid', gap: 8 }}>
        {(cell.evidence || []).map((ev, i) => (
          <div
            key={i}
            style={{
              background: C.card,
              border: `1px solid ${C.border}`,
              borderRadius: 8,
              padding: 10,
              fontSize: 12,
              color: C.textSecondary,
              lineHeight: 1.45,
            }}
          >
            <div style={{ color: C.muted, fontSize: 11, marginBottom: 4 }}>
              相关度 {ev.score.toFixed(3)}
            </div>
            {ev.text}
          </div>
        ))}
      </div>
    </div>
  );
}

const thStyleBase: React.CSSProperties = {
  textAlign: 'left',
  padding: '10px 12px',
  borderBottom: `1px solid ${C.border}`,
  background: C.card,
  color: C.muted,
  fontWeight: 600,
  position: 'sticky',
  top: 0,
  zIndex: 2,
  whiteSpace: 'nowrap',
};

function thStyle(first: boolean): React.CSSProperties {
  return first
    ? { ...thStyleBase, left: 0, zIndex: 3, minWidth: 220, maxWidth: 320 }
    : { ...thStyleBase, minWidth: 160 };
}

const tdStyle: React.CSSProperties = {
  padding: '9px 12px',
  borderBottom: `1px solid ${C.border}`,
  verticalAlign: 'top',
  lineHeight: 1.4,
};

const stickyCol: React.CSSProperties = {
  position: 'sticky',
  left: 0,
  background: C.panel,
  zIndex: 1,
  minWidth: 220,
  maxWidth: 320,
};
