// 实验设计工作台：结构化字段 + 每个字段单点 Allen 协助填写 + 一键导出到写作区。
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { documentsApi, experimentsApi } from '../api/client';
import { toast } from '../stores/toastStore';
import { createDebouncedPatchQueue, type DebouncedPatchQueue } from '../utils/debouncedPatchQueue';
import type { DockContext } from './WorkspaceChatDock';
import { C } from '../theme/colors';
import type {
  ExperimentPlan,
  ExperimentPlanField,
  DocumentSummary,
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

const FIELDS: { key: ExperimentPlanField; label: string; hint: string }[] = [
  {
    key: 'research_question',
    label: '研究问题',
    hint: '一句话点明研究要回答什么；建议含明确范围与对象。',
  },
  {
    key: 'hypothesis',
    label: '研究假设',
    hint: '可证伪、能被实验验证的命题；写 1–3 条。',
  },
  {
    key: 'variables_independent',
    label: '自变量',
    hint: '本实验主动操纵的变量及其取值。',
  },
  {
    key: 'variables_dependent',
    label: '因变量',
    hint: '要测量的结果变量与度量方式。',
  },
  {
    key: 'variables_control',
    label: '控制变量',
    hint: '需要控制的混杂因素与控制策略。',
  },
  {
    key: 'method',
    label: '方法 / 实验流程',
    hint: '具体到可执行的步骤：数据 → 训练 → 评估。',
  },
  {
    key: 'data_sources',
    label: '数据来源',
    hint: '数据集或采集方式、规模、许可。',
  },
  {
    key: 'metrics',
    label: '评估指标',
    hint: '能直接反映研究假设是否成立的指标。',
  },
  {
    key: 'baselines',
    label: 'Baseline / 对照方法',
    hint: '为何选这些对照？至少 2 个。',
  },
  {
    key: 'risks',
    label: '风险与对策',
    hint: '失败点 + 缓解策略。',
  },
];

const DEBOUNCE_MS = 800;

type ExperimentPlanPatch = Partial<
  Omit<ExperimentPlan, 'id' | 'workspace_id' | 'updated_at'>
>;
type SaveListener = (updated: ExperimentPlan, pendingPatch: ExperimentPlanPatch) => void;

interface ExperimentSaveEntry {
  queue: DebouncedPatchQueue<ExperimentPlanPatch>;
  listeners: Set<SaveListener>;
}

// 工作区标签切换会卸载组件；按 plan ID 保留唯一队列，避免卸载时失败草稿丢失，
// 也避免快速离开再返回后两个队列并发 PATCH 同一计划。
const experimentSaveRegistry = new Map<string, ExperimentSaveEntry>();

function getExperimentSaveEntry(planId: string): ExperimentSaveEntry {
  const existing = experimentSaveRegistry.get(planId);
  if (existing) return existing;

  const listeners = new Set<SaveListener>();
  const entry: ExperimentSaveEntry = {
    listeners,
    queue: createDebouncedPatchQueue<ExperimentPlanPatch, ExperimentPlan>({
      delayMs: DEBOUNCE_MS,
      send: (patch) => experimentsApi.update(planId, patch),
      onCommitted: (updated, pendingPatch) => {
        for (const listener of listeners) listener(updated, pendingPatch);
      },
    }),
  };
  experimentSaveRegistry.set(planId, entry);
  return entry;
}

interface ExperimentDesignWorkspaceProps {
  workspaceId: string;
  onContextChange?: (ctx: DockContext) => void;
}

export function ExperimentDesignWorkspace({
  workspaceId,
  onContextChange,
}: ExperimentDesignWorkspaceProps) {
  const [plan, setPlan] = useState<ExperimentPlan | null>(null);
  const [loading, setLoading] = useState(true);
  const [aiBusyField, setAiBusyField] = useState<ExperimentPlanField | null>(null);
  const [pending, setPending] = useState<{
    planId: string;
    field: ExperimentPlanField;
    suggestion: string;
  } | null>(null);
  const [pendingQueued, setPendingQueued] = useState(false);
  const [acceptingPending, setAcceptingPending] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [exportMode, setExportMode] = useState<'new' | 'existing'>('new');
  const [targetDocId, setTargetDocId] = useState<string>('');
  const [exportTitle, setExportTitle] = useState('实验设计计划');
  const [showExport, setShowExport] = useState(false);
  const saveQueueRef = useRef<DebouncedPatchQueue<ExperimentPlanPatch> | null>(null);
  const workspaceIdRef = useRef(workspaceId);
  const currentPlanIdRef = useRef<string | null>(null);
  const refreshRequestRef = useRef(0);
  const aiRequestRef = useRef(0);
  const acceptingPendingRef = useRef(false);
  workspaceIdRef.current = workspaceId;
  currentPlanIdRef.current = plan?.id ?? null;

  const refresh = useCallback(async () => {
    const requestedWorkspaceId = workspaceId;
    const requestId = ++refreshRequestRef.current;
    const queueAtStart = saveQueueRef.current;
    await queueAtStart?.flush();
    const revisionAtStart = queueAtStart?.revision() ?? 0;
    const p = await experimentsApi.get(requestedWorkspaceId);

    // 丢弃旧 workspace / 旧请求 / GET 期间发生本地 mutation 的响应。
    if (
      workspaceIdRef.current !== requestedWorkspaceId ||
      refreshRequestRef.current !== requestId ||
      saveQueueRef.current !== queueAtStart ||
      (queueAtStart?.revision() ?? 0) !== revisionAtStart
    ) {
      return p;
    }
    setPlan({ ...p, ...(queueAtStart?.pending() ?? {}) });
    return p;
  }, [workspaceId]);

  useLayoutEffect(() => {
    refreshRequestRef.current += 1;
    aiRequestRef.current += 1;
    setPlan(null);
    setPending(null);
    setPendingQueued(false);
    setAcceptingPending(false);
    setDocs([]);
    setTargetDocId('');
    setShowExport(false);
  }, [workspaceId]);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      try {
        await refresh();
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [refresh]);

  useLayoutEffect(() => {
    const planId = plan?.id;
    if (!planId) return;

    const entry = getExperimentSaveEntry(planId);
    const listener: SaveListener = (updated, pendingPatch) => {
      setPlan((current) => {
        if (!current || current.id !== updated.id) return current;
        // 请求期间的新输入优先于服务端返回的旧快照，避免字段在 UI 中回退。
        return { ...updated, ...pendingPatch };
      });
    };
    entry.listeners.add(listener);
    saveQueueRef.current = entry.queue;
    // 上次卸载/断网留下的失败 patch 在重新打开计划时继续重试。
    if (Object.keys(entry.queue.pending()).length > 0) {
      void entry.queue.retry().catch(() => {
        /* 请求层已提示；patch 继续保留。 */
      });
    }

    return () => {
      entry.listeners.delete(listener);
      if (saveQueueRef.current === entry.queue) saveQueueRef.current = null;
      // 队列留在 plan-ID registry 中；卸载只冲刷，不销毁失败草稿。
      void entry.queue.flush().catch(() => {
        /* 请求层已提示；patch 留待下次 mount/编辑重试。 */
      });
    };
  }, [plan?.id]);

  useEffect(() => {
    if (!showExport) return;
    let active = true;
    const requestedWorkspaceId = workspaceId;
    void documentsApi.list(requestedWorkspaceId).then((list) => {
      if (!active || workspaceIdRef.current !== requestedWorkspaceId) return;
      setDocs(list);
      setTargetDocId((current) =>
        list.some((doc) => doc.id === current) ? current : (list[0]?.id ?? ''),
      );
    });
    return () => {
      active = false;
    };
  }, [showExport, workspaceId]);

  // 推送当前实验计划状态给共享 Allen 对话框
  useEffect(() => {
    if (!onContextChange || !plan) return;
    const lines = FIELDS.map((f) => {
      const v = ((plan[f.key] as string) || '').trim();
      const preview = v ? v.slice(0, 80).replace(/\n/g, ' ') : '（未填）';
      return `  - ${f.label}: ${preview}`;
    }).join('\n');
    const filled = FIELDS.filter((f) => ((plan[f.key] as string) || '').trim()).length;
    const preamble =
      `[实验设计区上下文]\n` +
      `- 工作区 ID: ${workspaceId}\n` +
      `- 实验计划 ID: ${plan.id}\n` +
      `- 已填 ${filled}/${FIELDS.length} 项\n` +
      `- 各字段当前内容预览（最多 80 字）:\n${lines}\n` +
      `用户问"审一下我这个实验"、"帮我填 metrics" 等问题时，先看清现有内容再答；` +
      `直接修改字段当前没有专用工具，请把建议文本明确写出，让用户用页面里"Allen 协助"按钮采纳。\n`;
    onContextChange({
      preamble,
      refresh: async () => {
        await refresh();
      },
      label: `实验设计 · ${filled}/${FIELDS.length}`,
    });
  }, [plan, workspaceId, onContextChange, refresh]);

  const onChangeField = (field: ExperimentPlanField, value: string) => {
    if (!plan) return;
    setPlan((current) =>
      current?.id === plan.id ? { ...current, [field]: value } : current,
    );
    saveQueueRef.current?.enqueue({ [field]: value });
  };

  const onAiFill = async (field: ExperimentPlanField) => {
    if (!plan) return;
    const planId = plan.id;
    const requestId = ++aiRequestRef.current;
    setAiBusyField(field);
    setPending(null);
    setPendingQueued(false);
    try {
      // AI 读取服务端计划，先提交本地草稿，避免它基于过期字段生成建议。
      await saveQueueRef.current?.flush();
      const res = await experimentsApi.aiFill(planId, field);
      if (currentPlanIdRef.current !== planId || aiRequestRef.current !== requestId) return;
      setPending({ planId, field: res.field, suggestion: res.suggestion });
    } catch {
      /* 拦截器已提示 */
    } finally {
      if (aiRequestRef.current === requestId) setAiBusyField(null);
    }
  };

  const acceptPending = async (mode: 'replace' | 'append') => {
    if (
      !plan ||
      !pending ||
      pending.planId !== plan.id ||
      acceptingPendingRef.current
    ) {
      return;
    }
    acceptingPendingRef.current = true;
    setAcceptingPending(true);
    try {
      const queue = saveQueueRef.current;
      if (pendingQueued && queue) {
        // 上次失败时 patch 已被队列保留；直接重试，不能再次计算 append 导致重复追加。
        await queue.retry();
      } else {
        const current = (plan[pending.field] as string) || '';
        const next =
          mode === 'replace' || !current.trim()
            ? pending.suggestion
            : `${current.trim()}\n\n${pending.suggestion}`;
        setPlan((currentPlan) =>
          currentPlan?.id === plan.id
            ? { ...currentPlan, [pending.field]: next }
            : currentPlan,
        );
        if (queue) {
          queue.enqueue({ [pending.field]: next });
          setPendingQueued(true);
          await queue.flush();
        } else {
          const updated = await experimentsApi.update(plan.id, { [pending.field]: next });
          setPlan(updated);
        }
      }
      setPending(null);
      setPendingQueued(false);
      toast.success('已采纳 Allen 的建议');
    } catch {
      /* 拦截器已提示；队列保留 patch，按钮再次点击会重试而非重复追加。 */
    } finally {
      acceptingPendingRef.current = false;
      setAcceptingPending(false);
    }
  };

  const onExport = async () => {
    if (!plan) return;
    setExporting(true);
    try {
      // 导出读取服务端计划，必须先冲刷自动保存队列。
      await saveQueueRef.current?.flush();
      const res = await experimentsApi.exportToDocument(plan.id, {
        title: exportMode === 'new' ? exportTitle.trim() || '实验设计计划' : undefined,
        target_doc_id: exportMode === 'existing' ? targetDocId : undefined,
      });
      if (res.created_doc) {
        toast.success('已导出为新文档，到写作区即可查看');
      } else {
        toast.success('已合并到目标文档的"方法"节');
      }
      setShowExport(false);
    } catch {
      /* 拦截器已提示 */
    } finally {
      setExporting(false);
    }
  };

  const filledCount = useMemo(
    () => (plan ? FIELDS.filter((f) => ((plan[f.key] as string) || '').trim().length > 0).length : 0),
    [plan],
  );

  if (loading || !plan) {
    return <div style={{ ...CARD, padding: 32, color: C.muted }}>加载实验设计计划…</div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14, maxWidth: 920 }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
        }}
      >
        <div>
          <div style={{ fontSize: 15, fontWeight: 600 }}>结构化实验计划</div>
          <div style={{ fontSize: 12, color: C.muted, marginTop: 4 }}>
            已填 {filledCount} / {FIELDS.length} 项 · 输入会自动保存 · 每项可点
            "Allen 协助" 让助手基于工作区论文 + RAG 生成草稿
          </div>
        </div>
        <button type="button" style={BTN_PRIMARY} onClick={() => setShowExport(true)}>
          导出到写作区
        </button>
      </div>

      {FIELDS.map((f) => {
        const value = (plan[f.key] as string) || '';
        const aiBusy = aiBusyField === f.key;
        return (
          <section key={f.key} style={CARD}>
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'baseline',
                marginBottom: 6,
              }}
            >
              <div>
                <span style={{ fontSize: 13, fontWeight: 600, color: C.text }}>{f.label}</span>
                <span style={{ fontSize: 11, color: C.muted, marginLeft: 8 }}>{f.hint}</span>
              </div>
              <button
                type="button"
                style={{ ...BTN_GHOST, opacity: aiBusy ? 0.5 : 1 }}
                onClick={() => void onAiFill(f.key)}
                disabled={aiBusy}
              >
                {aiBusy ? 'Allen 生成中…' : 'Allen 协助'}
              </button>
            </div>
            <textarea
              value={value}
              onChange={(e) => onChangeField(f.key, e.target.value)}
              placeholder={f.hint}
              style={{
                width: '100%',
                minHeight: 76,
                padding: 10,
                borderRadius: 8,
                border: `1px solid ${C.border}`,
                background: C.panel,
                color: C.text,
                fontSize: 13,
                fontFamily: 'inherit',
                resize: 'vertical',
                boxSizing: 'border-box',
                lineHeight: 1.55,
              }}
            />
          </section>
        );
      })}

      {pending ? (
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
          onClick={() => setPending(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              ...CARD,
              width: 640,
              maxWidth: '92vw',
              maxHeight: '85vh',
              overflow: 'auto',
              color: C.text,
            }}
          >
            <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 8 }}>
              Allen 的建议 · {FIELDS.find((f) => f.key === pending.field)?.label || pending.field}
            </div>
            <div
              style={{
                background: C.panel,
                border: `1px solid ${C.border}`,
                borderRadius: 8,
                padding: 12,
                fontSize: 13,
                lineHeight: 1.6,
                whiteSpace: 'pre-wrap',
                maxHeight: 360,
                overflowY: 'auto',
              }}
            >
              {pending.suggestion}
            </div>
            <div
              style={{
                display: 'flex',
                justifyContent: 'flex-end',
                gap: 8,
                marginTop: 12,
              }}
            >
              <button
                type="button"
                style={BTN_GHOST}
                onClick={() => setPending(null)}
                disabled={acceptingPending}
              >
                忽略
              </button>
              <button
                type="button"
                style={BTN_GHOST}
                onClick={() => void acceptPending('append')}
                disabled={acceptingPending}
              >
                {acceptingPending ? '保存中…' : '追加到末尾'}
              </button>
              <button
                type="button"
                style={BTN_PRIMARY}
                onClick={() => void acceptPending('replace')}
                disabled={acceptingPending}
              >
                {acceptingPending ? '保存中…' : '替换当前内容'}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {showExport ? (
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
          onClick={() => setShowExport(false)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              ...CARD,
              width: 560,
              maxWidth: '92vw',
              color: C.text,
            }}
          >
            <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 10 }}>
              导出到写作区
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <label
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  fontSize: 13,
                  cursor: 'pointer',
                }}
              >
                <input
                  type="radio"
                  checked={exportMode === 'new'}
                  onChange={() => setExportMode('new')}
                />
                新建文档
              </label>
              {exportMode === 'new' ? (
                <input
                  type="text"
                  value={exportTitle}
                  onChange={(e) => setExportTitle(e.target.value)}
                  placeholder="文档标题"
                  style={{
                    width: '100%',
                    padding: '8px 10px',
                    borderRadius: 8,
                    border: `1px solid ${C.border}`,
                    background: C.panel,
                    color: C.text,
                    fontSize: 13,
                    boxSizing: 'border-box',
                  }}
                />
              ) : null}
              <label
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  fontSize: 13,
                  cursor: 'pointer',
                }}
              >
                <input
                  type="radio"
                  checked={exportMode === 'existing'}
                  onChange={() => setExportMode('existing')}
                  disabled={docs.length === 0}
                />
                合并到已有文档的"方法"节
                {docs.length === 0 ? (
                  <span style={{ color: C.muted, fontSize: 11, marginLeft: 6 }}>
                    （工作区还没有文档）
                  </span>
                ) : null}
              </label>
              {exportMode === 'existing' && docs.length > 0 ? (
                <select
                  value={targetDocId}
                  onChange={(e) => setTargetDocId(e.target.value)}
                  style={{
                    width: '100%',
                    padding: '8px 10px',
                    borderRadius: 8,
                    border: `1px solid ${C.border}`,
                    background: C.panel,
                    color: C.text,
                    fontSize: 13,
                    boxSizing: 'border-box',
                  }}
                >
                  {docs.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.title}
                    </option>
                  ))}
                </select>
              ) : null}
            </div>
            <div
              style={{
                display: 'flex',
                justifyContent: 'flex-end',
                gap: 8,
                marginTop: 14,
              }}
            >
              <button type="button" style={BTN_GHOST} onClick={() => setShowExport(false)}>
                取消
              </button>
              <button
                type="button"
                style={{ ...BTN_PRIMARY, opacity: exporting ? 0.6 : 1 }}
                disabled={exporting}
                onClick={() => void onExport()}
              >
                {exporting ? '导出中…' : '确认导出'}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
