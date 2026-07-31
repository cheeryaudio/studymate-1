// Skill 管理：内置只读、用户可创建/编辑/删除；支持原始 SKILL.md 模式。
import { useEffect, useMemo, useState } from 'react';
import { Plus, Wrench } from 'lucide-react';

import { SlideOutOnDelete } from '../components/SlideOutOnDelete';
import { useLayoutShell } from '../components/Layout';
import { useSkillStore } from '../stores/skillStore';
import type { SkillSourceFilter } from '../stores/skillStore';
import type { FinishFrom, PlaybookStep, Skill } from '../api/skillApi';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';

import { Button, EmptyState, PageHeader, PageShell } from '../components/ui';
import { C } from '../theme/colors';

const SOURCE_TABS: { key: SkillSourceFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'user', label: '我的' },
  { key: 'builtin', label: '内置' },
];

const EMPTY_DRAFT = {
  skill_id: '',
  name: '',
  description: '',
  triggers: '',
  patterns: '',
  priority: 0,
  playbook_json: '[]',
  finish_from: 'llm_once' as FinishFrom,
  finish_template: '',
  body: '',
};

type Draft = typeof EMPTY_DRAFT;

function skillToDraft(s: Skill): Draft {
  return {
    skill_id: s.skill_id,
    name: s.name,
    description: s.description,
    triggers: s.triggers.join(', '),
    patterns: s.patterns.join(' | '),
    priority: s.priority,
    playbook_json: JSON.stringify(s.playbook, null, 2),
    finish_from: s.finish_from,
    finish_template: s.finish_template,
    body: s.body,
  };
}

export function SkillsPage() {
  const { setRightPanel } = useLayoutShell();
  const skills = useSkillStore((s) => s.skills);
  const sourceFilter = useSkillStore((s) => s.sourceFilter);
  const search = useSkillStore((s) => s.search);
  const isLoading = useSkillStore((s) => s.isLoading);
  const setSourceFilter = useSkillStore((s) => s.setSourceFilter);
  const setSearch = useSkillStore((s) => s.setSearch);
  const reload = useSkillStore((s) => s.reload);
  const createSkill = useSkillStore((s) => s.create);
  const updateSkill = useSkillStore((s) => s.update);
  const removeSkill = useSkillStore((s) => s.remove);
  const pushReload = useSkillStore((s) => s.pushReload);

  const [openId, setOpenId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [deletingSkillId, setDeletingSkillId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    setRightPanel(
      <div style={{ padding: 12, fontSize: 13, color: C.muted, borderTop: `1px solid ${C.border}`, lineHeight: 1.6 }}>
        <div style={{ color: C.text, fontWeight: 600, marginBottom: 6 }}>技能（Skill）</div>
        <div>Agent 每轮起手会按消息语义检索相关 skill（top-3），把"指南"塞进 system prompt。</div>
        <div style={{ marginTop: 8 }}>内置 skill 来自代码（只读），自定义 skill 存在 storage/skills/，跨容器重建保留。</div>
        <div style={{ marginTop: 8 }}>finish_from=llm_once 推荐：playbook 跑完让 LLM 写最终回复，不死板。</div>
      </div>,
    );
    return () => setRightPanel(null);
  }, [setRightPanel]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return skills.filter((s) => {
      if (sourceFilter !== 'all' && s.source !== sourceFilter) return false;
      if (!q) return true;
      return (
        s.skill_id.toLowerCase().includes(q) ||
        s.name.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.triggers.some((t) => t.toLowerCase().includes(q))
      );
    });
  }, [skills, sourceFilter, search]);

  const openCreate = () => {
    setCreating(true);
    setOpenId(null);
    setDraft({ ...EMPTY_DRAFT });
  };

  const openEdit = (s: Skill) => {
    setOpenId(s.skill_id);
    setCreating(false);
    setDraft(skillToDraft(s));
  };

  const cancel = () => {
    setOpenId(null);
    setCreating(false);
  };

  const parsePlaybook = (raw: string): PlaybookStep[] | null => {
    const t = raw.trim();
    if (!t) return [];
    try {
      const j = JSON.parse(t);
      if (!Array.isArray(j)) {
        toast.error('playbook 必须是 JSON 数组');
        return null;
      }
      return j.map((step) => ({
        tool: String((step as { tool?: unknown }).tool ?? ''),
        args: ((step as { args?: Record<string, unknown> }).args ?? {}) as Record<string, unknown>,
      }));
    } catch (e) {
      toast.error(`playbook JSON 解析失败：${(e as Error).message}`);
      return null;
    }
  };

  const submit = async () => {
    if (!draft.name.trim()) {
      toast.error('name 不能为空');
      return;
    }
    if (!creating && !openId) return;
    const skill_id = (creating ? draft.skill_id : (openId as string)).trim().toLowerCase();
    if (!skill_id) {
      toast.error('skill_id 不能为空');
      return;
    }
    const playbook = parsePlaybook(draft.playbook_json);
    if (playbook === null) return;
    const input = {
      skill_id,
      name: draft.name.trim(),
      description: draft.description.trim(),
      triggers: draft.triggers.split(/[,，;；]/).map((t) => t.trim()).filter(Boolean),
      patterns: draft.patterns.split('|').map((p) => p.trim()).filter(Boolean),
      priority: Number(draft.priority) || 0,
      playbook,
      finish_from: draft.finish_from,
      finish_template: draft.finish_template,
      body: draft.body,
    };
    const res = creating ? await createSkill(input) : await updateSkill(skill_id, input);
    if (res) {
      setOpenId(res.skill_id);
      setCreating(false);
    }
  };

  const doDelete = async (s: Skill) => {
    if (s.source === 'builtin') {
      toast.error('内置 skill 不可删除');
      return;
    }
    const ok = await confirmDialog({
      title: '删除技能',
      message: `将删除「${s.name}」（${s.skill_id}），不可恢复。`,
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    const sid = s.skill_id;
    setDeletingSkillId(sid);
    if (openId === sid) cancel();
    window.setTimeout(() => {
      void (async () => {
        try {
          await removeSkill(sid);
        } finally {
          setDeletingSkillId((cur) => (cur === sid ? null : cur));
        }
      })();
    }, 350);
  };

  return (
    <PageShell width="wide" fill>
      <PageHeader
        icon={<Wrench size={19} strokeWidth={2} />}
        title="技能"
        description="管理 Allen 可用的预设流程。"
        actions={
          <>
            <Button size="lg" variant="ghost" onClick={() => void pushReload()}>
              刷新缓存
            </Button>
            <Button size="lg" variant="primary" icon={<Plus size={14} />} onClick={openCreate}>
              新建
            </Button>
          </>
        }
      />

      {/* 筛选 */}
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: 14 }}>
        <div style={{ display: 'flex', gap: 4 }}>
          {SOURCE_TABS.map((t) => {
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
          placeholder="搜 skill_id / 名称 / 描述 / 触发词…"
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
            width: 360,
            flexShrink: 0,
            overflowY: 'auto',
            borderRight: `1px solid ${C.border}`,
            paddingRight: 14,
          }}
        >
          {isLoading && skills.length === 0 ? (
            <div style={{ color: C.muted }}>加载中…</div>
          ) : filtered.length === 0 ? (
            <div style={{ color: C.placeholder }}>无匹配的 skill。</div>
          ) : (
            filtered.map((s) => (
              <SlideOutOnDelete
                key={s.skill_id}
                deleting={deletingSkillId === s.skill_id}
                style={{ marginBottom: 6 }}
              >
              <div
                onClick={() => openEdit(s)}
                style={{
                  cursor: 'pointer',
                  padding: 10,
                  borderRadius: 8,
                  border: `1px solid ${openId === s.skill_id ? C.borderStrong : C.border}`,
                  background: openId === s.skill_id ? C.card : 'transparent',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
                  <span style={{ fontWeight: 600, color: C.text }}>{s.name}</span>
                  <span style={{ marginLeft: 'auto', fontSize: 10, color: C.placeholder }}>
                    {s.source === 'builtin' ? '内置' : '我的'} · p{s.priority}
                  </span>
                </div>
                <div style={{ fontSize: 11, color: C.muted, marginTop: 4 }}>{s.skill_id}</div>
                {s.description && (
                  <div style={{ fontSize: 12, color: C.muted, marginTop: 4, lineHeight: 1.4 }}>
                    {s.description.slice(0, 120)}
                  </div>
                )}
              </div>
              </SlideOutOnDelete>
            ))
          )}
        </div>

        {/* 右：编辑器 */}
        <div style={{ flex: 1, overflowY: 'auto', minWidth: 0 }}>
          {!creating && !openId ? (
            <EmptyState
              icon={<Wrench size={28} strokeWidth={1.4} />}
              title="选一个技能查看或编辑"
              description="技能是 Allen 的预设流程：命中触发词时按剧本走，而不是每次现想。"
              action={
                <Button variant="primary" icon={<Plus size={14} />} onClick={openCreate}>
                  新建技能
                </Button>
              }
            />
          ) : (
            <SkillEditor
              creating={creating}
              isBuiltin={
                !creating && skills.find((s) => s.skill_id === openId)?.source === 'builtin'
              }
              draft={draft}
              setDraft={setDraft}
              onCancel={cancel}
              onSubmit={submit}
              onDelete={
                !creating && openId
                  ? () => {
                      const s = skills.find((x) => x.skill_id === openId);
                      if (s) doDelete(s);
                    }
                  : undefined
              }
            />
          )}
        </div>
      </div>
    </PageShell>
  );
}

function SkillEditor({
  creating,
  isBuiltin,
  draft,
  setDraft,
  onCancel,
  onSubmit,
  onDelete,
}: {
  creating: boolean;
  isBuiltin: boolean;
  draft: Draft;
  setDraft: (d: Draft) => void;
  onCancel: () => void;
  onSubmit: () => void;
  onDelete?: () => void;
}) {
  const readOnly = isBuiltin;
  const set = (patch: Partial<Draft>) => setDraft({ ...draft, ...patch });

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <input
          type="text"
          value={draft.skill_id}
          onChange={(e) => set({ skill_id: e.target.value })}
          disabled={!creating}
          placeholder="skill_id（小写字母/数字/连字符）"
          style={{ ...inputStyle, flex: 1, opacity: !creating ? 0.6 : 1 }}
        />
        <input
          type="number"
          value={draft.priority}
          onChange={(e) => set({ priority: Number(e.target.value) || 0 })}
          disabled={readOnly}
          placeholder="priority"
          style={{ ...inputStyle, width: 100 }}
        />
        <select
          value={draft.finish_from}
          onChange={(e) => set({ finish_from: e.target.value as FinishFrom })}
          disabled={readOnly}
          style={selectStyle}
        >
          <option value="llm_once">llm_once</option>
          <option value="last_tool">last_tool</option>
          <option value="compose">compose</option>
          <option value="template">template</option>
        </select>
      </div>
      <input
        type="text"
        value={draft.name}
        onChange={(e) => set({ name: e.target.value })}
        disabled={readOnly}
        placeholder="显示名"
        style={inputStyle}
      />
      <input
        type="text"
        value={draft.description}
        onChange={(e) => set({ description: e.target.value })}
        disabled={readOnly}
        placeholder="一句话描述（用于语义匹配）"
        style={inputStyle}
      />
      <input
        type="text"
        value={draft.triggers}
        onChange={(e) => set({ triggers: e.target.value })}
        disabled={readOnly}
        placeholder="触发关键词（逗号分隔；可用同义词增覆盖）"
        style={inputStyle}
      />
      <input
        type="text"
        value={draft.patterns}
        onChange={(e) => set({ patterns: e.target.value })}
        disabled={readOnly}
        placeholder="正则模式（用 | 分隔，可选）"
        style={inputStyle}
      />
      <div style={{ color: C.muted, fontSize: 12, marginTop: 4 }}>
        Playbook（JSON 数组；每步 {`{"tool":"...", "args":{...}}`}）
      </div>
      <textarea
        value={draft.playbook_json}
        onChange={(e) => set({ playbook_json: e.target.value })}
        disabled={readOnly}
        rows={6}
        style={{ ...textareaStyle, fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 12 }}
      />
      <input
        type="text"
        value={draft.finish_template}
        onChange={(e) => set({ finish_template: e.target.value })}
        disabled={readOnly}
        placeholder="finish_template（finish_from=template 时用）"
        style={inputStyle}
      />
      <div style={{ color: C.muted, fontSize: 12, marginTop: 4 }}>Body（指导 agent 的自然语言文档）</div>
      <textarea
        value={draft.body}
        onChange={(e) => set({ body: e.target.value })}
        disabled={readOnly}
        rows={8}
        style={textareaStyle}
      />
      <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 6 }}>
        {onDelete && !readOnly && (
          <button type="button" onClick={onDelete} style={btnDanger}>
            删除
          </button>
        )}
        <button type="button" onClick={onCancel} style={btnGhost}>
          取消
        </button>
        {!readOnly && (
          <button type="button" onClick={onSubmit} style={btnPrimary}>
            保存
          </button>
        )}
      </div>
      {isBuiltin && (
        <div style={{ color: C.placeholder, fontSize: 12, marginTop: 4 }}>
          这是内置 skill，只读。想改请创建一个新 skill_id 覆盖。
        </div>
      )}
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
