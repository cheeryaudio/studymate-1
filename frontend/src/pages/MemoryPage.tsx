// 长期记忆：列表 / 筛选 / 创建 / 行内编辑 / 固定 / 删除。
import { useEffect, useMemo, useState } from 'react';
import { BrainCircuit, Plus } from 'lucide-react';

import { useLayoutShell } from '../components/Layout';
import { SlideOutOnDelete } from '../components/SlideOutOnDelete';
import { useMemoryStore } from '../stores/memoryStore';
import type { MemoryKindFilter } from '../stores/memoryStore';
import type { Memory, MemoryKind } from '../api/memoryApi';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';

import { Button, EmptyState, PageHeader, PageShell } from '../components/ui';
import { C } from '../theme/colors';

const KIND_TABS: { key: MemoryKindFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'fact', label: '事实' },
  { key: 'preference', label: '偏好' },
  { key: 'goal', label: '目标' },
  { key: 'note', label: '笔记' },
];

const KIND_LABEL: Record<MemoryKind, string> = {
  fact: '事实',
  preference: '偏好',
  goal: '目标',
  note: '笔记',
};

function fmtDate(iso?: string | null): string {
  if (!iso) return '—';
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '—';
    return d.toLocaleString();
  } catch {
    return '—';
  }
}

function tagsToInput(tags: string[]): string {
  return tags.join(', ');
}

function inputToTags(s: string): string[] {
  return s
    .split(/[,，;；]/)
    .map((t) => t.trim())
    .filter(Boolean);
}

export function MemoryPage() {
  const { setRightPanel } = useLayoutShell();

  const memories = useMemoryStore((s) => s.memories);
  const kindFilter = useMemoryStore((s) => s.kindFilter);
  const pinnedOnly = useMemoryStore((s) => s.pinnedOnly);
  const search = useMemoryStore((s) => s.search);
  const isLoading = useMemoryStore((s) => s.isLoading);
  const setKindFilter = useMemoryStore((s) => s.setKindFilter);
  const setPinnedOnly = useMemoryStore((s) => s.setPinnedOnly);
  const setSearch = useMemoryStore((s) => s.setSearch);
  const reload = useMemoryStore((s) => s.reload);
  const createMemory = useMemoryStore((s) => s.create);
  const updateMemory = useMemoryStore((s) => s.update);
  const togglePin = useMemoryStore((s) => s.togglePin);
  const removeMemory = useMemoryStore((s) => s.remove);

  const [showCreate, setShowCreate] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [deletingMemoryId, setDeletingMemoryId] = useState<string | null>(null);
  const [draft, setDraft] = useState<{
    content: string;
    kind: MemoryKind;
    tags: string;
    pinned: boolean;
  }>({ content: '', kind: 'note', tags: '', pinned: false });

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    setRightPanel(
      <div style={{ padding: 12, fontSize: 13, color: C.muted, borderTop: `1px solid ${C.border}`, lineHeight: 1.6 }}>
        <div style={{ color: C.text, fontWeight: 600, marginBottom: 6 }}>长期记忆</div>
        <div>固定（📌）的记忆每次对话都会注入到 Agent 的 system prompt。</div>
        <div style={{ marginTop: 8 }}>未固定的记忆按当前问题语义检索 top-K 注入。</div>
        <div style={{ marginTop: 8 }}>Agent 也会在对话中主动用 remember 工具新增条目。</div>
      </div>,
    );
    return () => setRightPanel(null);
  }, [setRightPanel]);

  const filtered = useMemo(() => {
    // 后端 list/search 已按 kind + pinned 过滤；这里只做客户端二次关键词高亮（可选）。
    return memories;
  }, [memories]);

  const startEdit = (m: Memory) => {
    setEditingId(m.id);
    setDraft({
      content: m.content,
      kind: m.kind,
      tags: tagsToInput(m.tags),
      pinned: m.pinned,
    });
  };
  const cancelEdit = () => {
    setEditingId(null);
  };
  const saveEdit = async (id: string) => {
    const c = draft.content.trim();
    if (!c) {
      toast.error('内容不能为空');
      return;
    }
    await updateMemory(id, {
      content: c,
      kind: draft.kind,
      tags: inputToTags(draft.tags),
      pinned: draft.pinned,
    });
    setEditingId(null);
  };

  const openCreate = () => {
    setShowCreate(true);
    setDraft({ content: '', kind: 'note', tags: '', pinned: false });
  };
  const submitCreate = async () => {
    const c = draft.content.trim();
    if (!c) {
      toast.error('内容不能为空');
      return;
    }
    const m = await createMemory({
      content: c,
      kind: draft.kind,
      tags: inputToTags(draft.tags),
      pinned: draft.pinned,
    });
    if (m) {
      setShowCreate(false);
    }
  };

  const doDelete = async (m: Memory) => {
    const ok = await confirmDialog({
      title: '删除记忆',
      message: `[${KIND_LABEL[m.kind]}] ${m.content.slice(0, 80)}`,
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    setDeletingMemoryId(m.id);
    window.setTimeout(() => {
      void (async () => {
        try {
          await removeMemory(m.id);
        } finally {
          setDeletingMemoryId((cur) => (cur === m.id ? null : cur));
        }
      })();
    }, 350);
  };

  return (
    <PageShell width="normal" fill>
      <PageHeader
        icon={<BrainCircuit size={19} strokeWidth={2} />}
        title="长期记忆"
        description="跨会话保留的事实、偏好、目标与笔记；Agent 起手会按当前消息检索并注入相关条目。"
        actions={
          <Button size="lg" variant="primary" icon={<Plus size={14} />} onClick={openCreate}>
            新建
          </Button>
        }
      />

      {/* 筛选栏 */}
      <div
        style={{
          display: 'flex',
          gap: 10,
          alignItems: 'center',
          flexWrap: 'wrap',
          marginBottom: 14,
        }}
      >
        <div style={{ display: 'flex', gap: 4 }}>
          {KIND_TABS.map((t) => {
            const active = kindFilter === t.key;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => setKindFilter(t.key)}
                style={{
                  padding: '6px 12px',
                  borderRadius: 8,
                  border: `1px solid ${active ? C.accent : C.border}`,
                  background: active ? C.card : 'transparent',
                  color: active ? C.text : C.muted,
                  cursor: 'pointer',
                  fontSize: 13,
                  fontWeight: active ? 600 : 400,
                }}
              >
                {t.label}
              </button>
            );
          })}
        </div>
        <label
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            color: C.muted,
            fontSize: 13,
            cursor: 'pointer',
          }}
        >
          <input
            type="checkbox"
            checked={pinnedOnly}
            onChange={(e) => setPinnedOnly(e.target.checked)}
          />
          仅固定
        </label>
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') void reload();
          }}
          placeholder="语义+关键词搜索…（回车查询）"
          style={{
            flex: 1,
            minWidth: 220,
            padding: '8px 12px',
            borderRadius: 8,
            border: `1px solid ${C.border}`,
            background: C.card,
            color: C.text,
            fontSize: 13,
          }}
        />
        <button
          type="button"
          onClick={() => void reload()}
          style={{
            padding: '8px 12px',
            borderRadius: 8,
            border: `1px solid ${C.border}`,
            background: 'transparent',
            color: C.muted,
            cursor: 'pointer',
            fontSize: 13,
          }}
        >
          刷新
        </button>
      </div>

      {/* 创建表单 */}
      {showCreate ? (
        <div
          style={{
            marginBottom: 14,
            padding: 14,
            borderRadius: 10,
            border: `1px solid ${C.borderStrong}`,
            background: C.card,
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
          }}
        >
          <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
            <select
              value={draft.kind}
              onChange={(e) => setDraft((d) => ({ ...d, kind: e.target.value as MemoryKind }))}
              style={selectStyle}
            >
              {(Object.keys(KIND_LABEL) as MemoryKind[]).map((k) => (
                <option key={k} value={k}>
                  {KIND_LABEL[k]}
                </option>
              ))}
            </select>
            <label style={{ color: C.muted, fontSize: 13, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={draft.pinned}
                onChange={(e) => setDraft((d) => ({ ...d, pinned: e.target.checked }))}
              />
              固定（每次必注入）
            </label>
          </div>
          <textarea
            value={draft.content}
            onChange={(e) => setDraft((d) => ({ ...d, content: e.target.value }))}
            placeholder="记忆正文（一句话最好）"
            rows={3}
            style={textareaStyle}
          />
          <input
            type="text"
            value={draft.tags}
            onChange={(e) => setDraft((d) => ({ ...d, tags: e.target.value }))}
            placeholder="标签（用逗号分隔，可选）"
            style={inputStyle}
          />
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            <button type="button" onClick={() => setShowCreate(false)} style={btnGhost}>
              取消
            </button>
            <button type="button" onClick={() => void submitCreate()} style={btnPrimary}>
              保存
            </button>
          </div>
        </div>
      ) : null}

      {/* 列表 */}
      <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
        {isLoading && memories.length === 0 ? (
          <div style={{ color: C.muted, padding: 24 }}>加载中…</div>
        ) : filtered.length === 0 ? (
          <EmptyState
            icon={<BrainCircuit size={28} strokeWidth={1.4} />}
            title="还没有记忆条目"
            description="在对话里告诉 Allen 你的偏好或研究目标，它会自己记下来；也可以在这里手动新建。"
            action={
              <Button variant="primary" icon={<Plus size={14} />} onClick={openCreate}>
                新建记忆
              </Button>
            }
          />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {filtered.map((m) => {
              const editing = editingId === m.id;
              return (
                <SlideOutOnDelete
                  key={m.id}
                  deleting={deletingMemoryId === m.id}
                  style={{
                    border: `1px solid ${m.pinned ? C.borderStrong : C.border}`,
                    background: C.card,
                    borderRadius: 10,
                    padding: 12,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                  }}
                >
                  {/* 元信息与操作同处一行：操作按钮原本独占第三行，
                      内容只有一句话时整张卡片有一半是空的 */}
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: C.muted }}>
                    <span
                      style={{
                        padding: '2px 8px',
                        borderRadius: 6,
                        border: `1px solid ${C.border}`,
                        color: C.text,
                      }}
                    >
                      {KIND_LABEL[m.kind]}
                    </span>
                    {m.pinned && <span title="固定">📌</span>}
                    {m.vectorized ? (
                      <span title="已索引，可被检索">● 已索引</span>
                    ) : (
                      <span title="尚未索引" style={{ color: C.placeholder }}>○ 待索引</span>
                    )}
                    <span style={{ marginLeft: 'auto', color: C.placeholder, whiteSpace: 'nowrap' }}>
                      更新于 {fmtDate(m.updated_at)}
                    </span>
                    {!editing && (
                      <span style={{ display: 'flex', gap: 4, flexShrink: 0 }}>
                        <Button size="sm" variant="ghost" onClick={() => startEdit(m)}>
                          编辑
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => void togglePin(m.id, !m.pinned)}
                        >
                          {m.pinned ? '取消固定' : '固定'}
                        </Button>
                        <Button size="sm" variant="danger" onClick={() => doDelete(m)}>
                          删除
                        </Button>
                      </span>
                    )}
                  </div>

                  {editing ? (
                    <>
                      <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
                        <select
                          value={draft.kind}
                          onChange={(e) => setDraft((d) => ({ ...d, kind: e.target.value as MemoryKind }))}
                          style={selectStyle}
                        >
                          {(Object.keys(KIND_LABEL) as MemoryKind[]).map((k) => (
                            <option key={k} value={k}>
                              {KIND_LABEL[k]}
                            </option>
                          ))}
                        </select>
                        <label style={{ color: C.muted, fontSize: 13, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                          <input
                            type="checkbox"
                            checked={draft.pinned}
                            onChange={(e) => setDraft((d) => ({ ...d, pinned: e.target.checked }))}
                          />
                          固定
                        </label>
                      </div>
                      <textarea
                        value={draft.content}
                        onChange={(e) => setDraft((d) => ({ ...d, content: e.target.value }))}
                        rows={3}
                        style={textareaStyle}
                      />
                      <input
                        type="text"
                        value={draft.tags}
                        onChange={(e) => setDraft((d) => ({ ...d, tags: e.target.value }))}
                        placeholder="标签（逗号分隔）"
                        style={inputStyle}
                      />
                      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                        <button type="button" onClick={cancelEdit} style={btnGhost}>
                          取消
                        </button>
                        <button type="button" onClick={() => void saveEdit(m.id)} style={btnPrimary}>
                          保存
                        </button>
                      </div>
                    </>
                  ) : (
                    <>
                      <div style={{ color: C.text, fontSize: 14, lineHeight: 1.5, whiteSpace: 'pre-wrap' }}>
                        {m.content}
                      </div>
                      {m.tags.length > 0 && (
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          {m.tags.map((t) => (
                            <span
                              key={t}
                              style={{
                                fontSize: 11,
                                color: C.muted,
                                border: `1px solid ${C.border}`,
                                borderRadius: 6,
                                padding: '2px 8px',
                              }}
                            >
                              {t}
                            </span>
                          ))}
                        </div>
                      )}
                    </>
                  )}
                </SlideOutOnDelete>
              );
            })}
          </div>
        )}
      </div>
    </PageShell>
  );
}

const inputStyle: React.CSSProperties = {
  padding: '8px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: C.bg,
  color: C.text,
  fontSize: 13,
};

const textareaStyle: React.CSSProperties = {
  ...inputStyle,
  fontFamily: 'inherit',
  resize: 'vertical',
};

const selectStyle: React.CSSProperties = {
  padding: '6px 10px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: C.bg,
  color: C.text,
  fontSize: 13,
};

const btnGhost: React.CSSProperties = {
  padding: '6px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 13,
};

const btnPrimary: React.CSSProperties = {
  padding: '6px 12px',
  borderRadius: 8,
  border: 'none',
  background: C.accentBtn,
  color: C.accentBtnText,
  cursor: 'pointer',
  fontSize: 13,
  fontWeight: 600,
};

