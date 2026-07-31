// 主题管理：列表筛选 + 详情编辑 + 合并 + 查看主题下的论文。
import { useEffect, useMemo, useState } from 'react';
import { Lightbulb, Plus } from 'lucide-react';

import { SlideOutOnDelete } from '../components/SlideOutOnDelete';
import { TopicBadge } from '../components/TopicBadge';
import { useLayoutShell } from '../components/Layout';
import { useTopicStore } from '../stores/topicStore';
import type { TopicSourceFilter } from '../stores/topicStore';
import type { Topic } from '../api/topicApi';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';

import { Button, EmptyState, PageHeader, PageShell } from '../components/ui';
import { C } from '../theme/colors';

const TABS: { key: TopicSourceFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'user', label: '我建的' },
  { key: 'auto', label: 'Agent 自动 🤖' },
];

const PRESET_COLORS = [
  '3b82f6', // blue
  '8b5cf6', // violet
  'a855f7', // purple
  'ec4899', // pink
  'ef4444', // red
  'f59e0b', // amber
  '10b981', // emerald
  '14b8a6', // teal
  '6b7280', // gray
];

export function TopicsPage() {
  const { setRightPanel } = useLayoutShell();
  const topics = useTopicStore((s) => s.topics);
  const sourceFilter = useTopicStore((s) => s.sourceFilter);
  const search = useTopicStore((s) => s.search);
  const isLoading = useTopicStore((s) => s.isLoading);
  const selectedId = useTopicStore((s) => s.selectedId);
  const selectedPapers = useTopicStore((s) => s.selectedPapers);
  const loadingPapers = useTopicStore((s) => s.loadingPapers);
  const setSourceFilter = useTopicStore((s) => s.setSourceFilter);
  const setSearch = useTopicStore((s) => s.setSearch);
  const select = useTopicStore((s) => s.select);
  const reload = useTopicStore((s) => s.reload);
  const createTopic = useTopicStore((s) => s.create);
  const updateTopic = useTopicStore((s) => s.update);
  const removeTopic = useTopicStore((s) => s.remove);
  const mergeTopic = useTopicStore((s) => s.merge);

  const [creating, setCreating] = useState(false);
  const [deletingTopicId, setDeletingTopicId] = useState<string | null>(null);
  const [draft, setDraft] = useState<{ name: string; description: string; color: string }>({
    name: '',
    description: '',
    color: '6b7280',
  });
  const [mergeTarget, setMergeTarget] = useState<string>('');

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    setRightPanel(
      <div style={{ padding: 12, fontSize: 13, color: C.muted, borderTop: `1px solid ${C.border}`, lineHeight: 1.6 }}>
        <div style={{ color: C.text, fontWeight: 600, marginBottom: 6 }}>研究主题</div>
        <div>用户主动建的或 Agent 自动建（🤖）的主题；论文按主题分类避免跨领域污染。</div>
        <div style={{ marginTop: 8 }}>对话里 Allen 可调 list_topics / create_topic / auto_classify_paper 等工具，跟这里同步。</div>
        <div style={{ marginTop: 8 }}>重复的自动主题可点「合并到」整理掉。</div>
      </div>,
    );
    return () => setRightPanel(null);
  }, [setRightPanel]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return topics.filter((t) => {
      if (sourceFilter === 'user' && t.is_auto) return false;
      if (sourceFilter === 'auto' && !t.is_auto) return false;
      if (!q) return true;
      return (
        t.name.toLowerCase().includes(q) ||
        t.slug.toLowerCase().includes(q) ||
        t.description.toLowerCase().includes(q)
      );
    });
  }, [topics, sourceFilter, search]);

  const selected = useMemo(
    () => topics.find((t) => t.id === selectedId) || null,
    [topics, selectedId],
  );

  const openCreate = () => {
    setCreating(true);
    void select(null);
    setDraft({ name: '', description: '', color: '6b7280' });
  };

  const submitCreate = async () => {
    if (!draft.name.trim()) {
      toast.error('name 不能为空');
      return;
    }
    const t = await createTopic({
      name: draft.name.trim(),
      description: draft.description,
      color: draft.color,
    });
    if (t) {
      setCreating(false);
      void select(t.id);
    }
  };

  const saveSelected = async (patch: Partial<Topic>) => {
    if (!selected) return;
    await updateTopic(selected.id, {
      name: patch.name,
      description: patch.description,
      color: patch.color,
      is_auto: patch.is_auto,
    });
  };

  const doDelete = async () => {
    if (!selected) return;
    const ok = await confirmDialog({
      title: '删除主题',
      message: `将删除「${selected.name}」。关联论文本身不会被删，仅丢失归属关系。`,
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    const id = selected.id;
    setDeletingTopicId(id);
    window.setTimeout(() => {
      void (async () => {
        try {
          await removeTopic(id);
        } finally {
          setDeletingTopicId((cur) => (cur === id ? null : cur));
        }
      })();
    }, 350);
  };

  const doMerge = async () => {
    if (!selected || !mergeTarget) return;
    if (mergeTarget === selected.id) {
      toast.error('不能合并到自己');
      return;
    }
    const tgt = topics.find((t) => t.id === mergeTarget);
    if (!tgt) return;
    const ok = await confirmDialog({
      title: '合并主题',
      message: `把「${selected.name}」合并到「${tgt.name}」：源主题的论文关联会迁移到目标主题，源主题随后被删除。`,
      confirmText: '合并',
      danger: true,
    });
    if (!ok) return;
    const result = await mergeTopic(selected.id, mergeTarget);
    if (result) {
      setMergeTarget('');
      void select(result.id);
    }
  };

  return (
    <PageShell width="wide" fill>
      <PageHeader
        icon={<Lightbulb size={19} strokeWidth={2} />}
        title="研究主题"
        description="按领域分类的论文集合；Allen 在对话里也能新建/归类/合并，跟这里同步。"
        actions={
          <Button size="lg" variant="primary" icon={<Plus size={14} />} onClick={openCreate}>
            新建主题
          </Button>
        }
      />

      {/* 筛选 */}
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: 14 }}>
        <div style={{ display: 'flex', gap: 4 }}>
          {TABS.map((t) => {
            const active = sourceFilter === t.key;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => setSourceFilter(t.key)}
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
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="搜 name / description…"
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
      </div>

      <div style={{ flex: 1, display: 'flex', gap: 14, minHeight: 0 }}>
        {/* 左：列表 */}
        <div
          style={{
            width: 340,
            flexShrink: 0,
            overflowY: 'auto',
            borderRight: `1px solid ${C.border}`,
            paddingRight: 14,
          }}
        >
          {isLoading && topics.length === 0 ? (
            <div style={{ color: C.muted }}>加载中…</div>
          ) : filtered.length === 0 ? (
            <div style={{ color: C.placeholder }}>暂无主题。点「+ 新建主题」开始。</div>
          ) : (
            filtered.map((t) => (
              <SlideOutOnDelete
                key={t.id}
                deleting={deletingTopicId === t.id}
                style={{
                  marginBottom: 6,
                }}
              >
              <div
                onClick={() => void select(t.id)}
                style={{
                  cursor: 'pointer',
                  padding: 10,
                  borderRadius: 8,
                  border: `1px solid ${selectedId === t.id ? C.borderStrong : C.border}`,
                  background: selectedId === t.id ? C.card : 'transparent',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span
                    style={{
                      width: 10, height: 10, borderRadius: 5,
                      background: `#${t.color.replace(/^#/, '')}`,
                      flexShrink: 0,
                    }}
                  />
                  <span style={{ fontSize: 14, fontWeight: 600, color: C.text }}>{t.name}</span>
                  {t.is_auto && <span title="agent 自动" style={{ fontSize: 11 }}>🤖</span>}
                  <span style={{ marginLeft: 'auto', fontSize: 11, color: C.muted }}>{t.paper_count} 篇</span>
                </div>
                <div style={{ fontSize: 11, color: C.placeholder }}>{t.slug}</div>
                {t.description && (
                  <div style={{ fontSize: 12, color: C.muted, lineHeight: 1.4 }}>
                    {t.description.slice(0, 120)}
                  </div>
                )}
              </div>
              </SlideOutOnDelete>
            ))
          )}
        </div>

        {/* 右：编辑器 / 创建表单 */}
        <div style={{ flex: 1, overflowY: 'auto', minWidth: 0 }}>
          {creating ? (
            <CreateForm
              draft={draft}
              setDraft={setDraft}
              onCancel={() => setCreating(false)}
              onSubmit={() => void submitCreate()}
            />
          ) : selected ? (
            <SelectedEditor
              topic={selected}
              papers={selectedPapers}
              loadingPapers={loadingPapers}
              allTopics={topics}
              mergeTarget={mergeTarget}
              setMergeTarget={setMergeTarget}
              onSave={(patch) => void saveSelected(patch)}
              onDelete={doDelete}
              onMerge={() => void doMerge()}
              onUnassignPaper={async (paperId) => {
                await useTopicStore.getState().unassignPaper(selected.id, paperId);
              }}
            />
          ) : (
            <EmptyState
              icon={<Lightbulb size={28} strokeWidth={1.4} />}
              title="选一个主题查看详情"
              description="主题是按领域分类的论文集合，Allen 在对话里新建/归类/合并会同步到这里。"
              action={
                <Button variant="primary" icon={<Plus size={14} />} onClick={openCreate}>
                  新建主题
                </Button>
              }
            />
          )}
        </div>
      </div>
    </PageShell>
  );
}

function CreateForm({
  draft,
  setDraft,
  onCancel,
  onSubmit,
}: {
  draft: { name: string; description: string; color: string };
  setDraft: (d: { name: string; description: string; color: string }) => void;
  onCancel: () => void;
  onSubmit: () => void;
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <h2 style={{ fontSize: 16, color: C.text, margin: 0 }}>新建主题</h2>
      <input
        type="text"
        value={draft.name}
        onChange={(e) => setDraft({ ...draft, name: e.target.value })}
        placeholder="主题名（例：代谢组学 / Adversarial Attacks）"
        style={inputStyle}
      />
      <textarea
        value={draft.description}
        onChange={(e) => setDraft({ ...draft, description: e.target.value })}
        placeholder="一句话描述（agent 归类时会参考）"
        rows={3}
        style={textareaStyle}
      />
      <ColorPicker color={draft.color} onChange={(c) => setDraft({ ...draft, color: c })} />
      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
        <button type="button" onClick={onCancel} style={btnGhost}>取消</button>
        <button type="button" onClick={onSubmit} style={btnPrimary}>保存</button>
      </div>
    </div>
  );
}

function SelectedEditor({
  topic,
  papers,
  loadingPapers,
  allTopics,
  mergeTarget,
  setMergeTarget,
  onSave,
  onDelete,
  onMerge,
  onUnassignPaper,
}: {
  topic: Topic;
  papers: { paper_id: string; title: string; status: string; relevance_to_topic: number; classification_source: string }[];
  loadingPapers: boolean;
  allTopics: Topic[];
  mergeTarget: string;
  setMergeTarget: (id: string) => void;
  onSave: (patch: Partial<Topic>) => void;
  onDelete: () => void;
  onMerge: () => void;
  onUnassignPaper: (paperId: string) => Promise<void>;
}) {
  const [name, setName] = useState(topic.name);
  const [description, setDescription] = useState(topic.description);
  const [color, setColor] = useState(topic.color);
  const [isAuto, setIsAuto] = useState(topic.is_auto);

  // 当 selected topic 切换，重置本地编辑值
  useEffect(() => {
    setName(topic.name);
    setDescription(topic.description);
    setColor(topic.color);
    setIsAuto(topic.is_auto);
  }, [topic.id, topic.name, topic.description, topic.color, topic.is_auto]);

  const dirty =
    name.trim() !== topic.name ||
    description !== topic.description ||
    color !== topic.color ||
    isAuto !== topic.is_auto;

  const otherTopics = allTopics.filter((t) => t.id !== topic.id);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
        <TopicBadge color={color} is_auto={isAuto}>{name || topic.slug}</TopicBadge>
        <span style={{ fontSize: 12, color: C.placeholder }}>{topic.slug}</span>
        <span style={{ marginLeft: 'auto', fontSize: 12, color: C.muted }}>{topic.paper_count} 篇论文</span>
      </div>

      <input
        type="text"
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="主题名"
        style={inputStyle}
      />
      <textarea
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        placeholder="描述"
        rows={3}
        style={textareaStyle}
      />
      <ColorPicker color={color} onChange={setColor} />
      <label style={{ color: C.muted, fontSize: 13, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
        <input type="checkbox" checked={isAuto} onChange={(e) => setIsAuto(e.target.checked)} />
        标记为 agent 自动创建（取消勾选表示已用户确认）
      </label>
      <div style={{ display: 'flex', gap: 8 }}>
        <button
          type="button"
          disabled={!dirty}
          onClick={() => onSave({ name, description, color, is_auto: isAuto })}
          style={{ ...btnPrimary, opacity: dirty ? 1 : 0.5, cursor: dirty ? 'pointer' : 'not-allowed' }}
        >
          保存修改
        </button>
        <button type="button" onClick={onDelete} style={btnDanger}>删除主题</button>
      </div>

      {/* 合并区 */}
      <div style={{
        marginTop: 8,
        padding: 12,
        borderRadius: 8,
        border: `1px solid ${C.border}`,
        background: C.card,
        display: 'flex',
        gap: 8,
        alignItems: 'center',
        flexWrap: 'wrap',
      }}>
        <span style={{ color: C.muted, fontSize: 13 }}>合并到：</span>
        <select
          value={mergeTarget}
          onChange={(e) => setMergeTarget(e.target.value)}
          style={selectStyle}
        >
          <option value="">（选择目标主题）</option>
          {otherTopics.map((t) => (
            <option key={t.id} value={t.id}>{t.name}</option>
          ))}
        </select>
        <button
          type="button"
          disabled={!mergeTarget}
          onClick={onMerge}
          style={{ ...btnGhost, opacity: mergeTarget ? 1 : 0.5 }}
        >
          执行合并
        </button>
      </div>

      {/* 论文列表 */}
      <div style={{ marginTop: 8 }}>
        <div style={{ color: C.muted, fontSize: 13, marginBottom: 6 }}>
          归属此主题的论文 {loadingPapers ? '(加载中)' : `(${papers.length})`}：
        </div>
        {!loadingPapers && papers.length === 0 ? (
          <div style={{ color: C.placeholder, fontSize: 13, padding: '8px 0' }}>
            还没有论文。Agent 在分析完新论文时会自动归类，你也可以在文献库页里手动添加。
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {papers.map((p) => (
              <div
                key={p.paper_id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '6px 10px',
                  borderRadius: 6,
                  background: C.card,
                  border: `1px solid ${C.border}`,
                  fontSize: 12,
                }}
              >
                <span style={{ flex: 1, color: C.text, lineHeight: 1.3 }}>{p.title || '(无标题)'}</span>
                <span style={{ color: C.muted, fontSize: 11 }}>{p.status}</span>
                <span title="归类置信度" style={{ color: C.placeholder, fontSize: 11 }}>
                  {p.relevance_to_topic.toFixed(2)} · {p.classification_source}
                </span>
                <button
                  type="button"
                  onClick={() => void onUnassignPaper(p.paper_id)}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: C.muted,
                    cursor: 'pointer',
                    fontSize: 14,
                    padding: 0,
                  }}
                  title="从主题移除"
                >×</button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function ColorPicker({ color, onChange }: { color: string; onChange: (c: string) => void }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <span style={{ color: C.muted, fontSize: 13 }}>颜色：</span>
      {PRESET_COLORS.map((c) => (
        <button
          key={c}
          type="button"
          onClick={() => onChange(c)}
          aria-label={`color #${c}`}
          style={{
            width: 22, height: 22, borderRadius: 6,
            background: `#${c}`,
            border: color === c ? `2px solid ${C.text}` : `1px solid ${C.border}`,
            cursor: 'pointer',
          }}
        />
      ))}
      <input
        type="text"
        value={color}
        onChange={(e) => onChange(e.target.value.replace(/^#/, '').trim())}
        placeholder="hex"
        style={{ ...inputStyle, width: 80 }}
      />
    </div>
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
const textareaStyle: React.CSSProperties = { ...inputStyle, fontFamily: 'inherit', resize: 'vertical' };
const selectStyle: React.CSSProperties = {
  padding: '6px 10px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: C.bg,
  color: C.text,
  fontSize: 13,
};
const btnGhost: React.CSSProperties = {
  padding: '8px 14px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 13,
};
const btnPrimary: React.CSSProperties = {
  padding: '8px 14px',
  borderRadius: 8,
  border: 'none',
  background: C.accentBtn,
  color: C.accentBtnText,
  cursor: 'pointer',
  fontSize: 13,
  fontWeight: 600,
};
const btnDanger: React.CSSProperties = {
  padding: '8px 14px',
  borderRadius: 8,
  border: `1px solid ${C.err}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 13,
};
