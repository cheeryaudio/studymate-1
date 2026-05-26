// 实验设计工作台：结构化字段 + 每个字段单点 Allen 协助填写 + 一键导出到写作区。
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { documentsApi, experimentsApi } from '../api/client';
import { toast } from '../stores/toastStore';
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
    field: ExperimentPlanField;
    suggestion: string;
  } | null>(null);
  const [exporting, setExporting] = useState(false);
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [exportMode, setExportMode] = useState<'new' | 'existing'>('new');
  const [targetDocId, setTargetDocId] = useState<string>('');
  const [exportTitle, setExportTitle] = useState('实验设计计划');
  const [showExport, setShowExport] = useState(false);
  const debounceRef = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    const p = await experimentsApi.get(workspaceId);
    setPlan(p);
    return p;
  }, [workspaceId]);

  useEffect(() => {
    (async () => {
      setLoading(true);
      try {
        await refresh();
      } finally {
        setLoading(false);
      }
    })();
  }, [refresh]);

  useEffect(() => {
    if (!showExport) return;
    void documentsApi.list(workspaceId).then((list) => {
      setDocs(list);
      if (list.length > 0 && !targetDocId) setTargetDocId(list[0].id);
    });
  }, [showExport, workspaceId, targetDocId]);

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
    setPlan({ ...plan, [field]: value });
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    debounceRef.current = window.setTimeout(() => {
      void experimentsApi
        .update(plan.id, { [field]: value })
        .then((updated) => setPlan(updated))
        .catch(() => {
          /* 拦截器已提示 */
        });
    }, DEBOUNCE_MS);
  };

  const onAiFill = async (field: ExperimentPlanField) => {
    if (!plan) return;
    setAiBusyField(field);
    setPending(null);
    try {
      const res = await experimentsApi.aiFill(plan.id, field);
      setPending({ field: res.field, suggestion: res.suggestion });
    } catch {
      /* 拦截器已提示 */
    } finally {
      setAiBusyField(null);
    }
  };

  const acceptPending = async (mode: 'replace' | 'append') => {
    if (!plan || !pending) return;
    const current = (plan[pending.field] as string) || '';
    const next =
      mode === 'replace' || !current.trim()
        ? pending.suggestion
        : `${current.trim()}\n\n${pending.suggestion}`;
    const updated = await experimentsApi.update(plan.id, { [pending.field]: next });
    setPlan(updated);
    setPending(null);
    toast.success('已采纳 Allen 的建议');
  };

  const onExport = async () => {
    if (!plan) return;
    setExporting(true);
    try {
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
              <button type="button" style={BTN_GHOST} onClick={() => setPending(null)}>
                忽略
              </button>
              <button
                type="button"
                style={BTN_GHOST}
                onClick={() => void acceptPending('append')}
              >
                追加到末尾
              </button>
              <button type="button" style={BTN_PRIMARY} onClick={() => void acceptPending('replace')}>
                替换当前内容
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
