// 设置页：RAG Rerank 开关与默认 Top-K
import { useEffect, useState } from 'react';

import { configApi } from '../api/client';
import { toast } from '../stores/toastStore';
import { C } from '../theme/colors';

function ToggleSwitch({
  checked,
  disabled,
  onChange,
}: {
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      style={{
        width: 46,
        height: 26,
        flexShrink: 0,
        borderRadius: 13,
        border: `1px solid ${checked ? C.borderStrong : C.border}`,
        background: checked ? C.accentBtn : C.card,
        position: 'relative',
        cursor: disabled ? 'not-allowed' : 'pointer',
        opacity: disabled ? 0.55 : 1,
        padding: 0,
        transition: 'background 0.2s ease, border-color 0.2s ease',
      }}
    >
      <span
        style={{
          position: 'absolute',
          top: 3,
          left: checked ? 23 : 3,
          width: 18,
          height: 18,
          borderRadius: '50%',
          background: checked ? C.black : C.muted,
          transition: 'left 0.2s ease, background 0.2s ease',
          boxShadow: '0 1px 3px rgba(0,0,0,0.35)',
        }}
      />
    </button>
  );
}

export function RagSettingsCard() {
  const [useRerank, setUseRerank] = useState(true);
  const [topK, setTopK] = useState(5);
  const [topKMin, setTopKMin] = useState(1);
  const [topKMax, setTopKMax] = useState(30);
  const [minScore, setMinScore] = useState(0.3);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    void (async () => {
      try {
        const s = await configApi.getRagSettings();
        setUseRerank(s.use_rerank);
        setTopK(s.top_k);
        setTopKMin(s.top_k_min);
        setTopKMax(s.top_k_max);
        setMinScore(s.min_score);
      } catch {
        toast.error('无法加载 RAG 设置');
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const save = async (patch: { use_rerank?: boolean; top_k?: number; min_score?: number }) => {
    setSaving(true);
    try {
      const r = await configApi.updateRagSettings(patch);
      toast.success(r.message || 'RAG 设置已保存');
    } catch {
      toast.error('保存失败');
      throw new Error('save failed');
    } finally {
      setSaving(false);
    }
  };

  const handleToggle = async (next: boolean) => {
    const prev = useRerank;
    setUseRerank(next);
    try {
      await save({ use_rerank: next });
    } catch {
      setUseRerank(prev);
    }
  };

  const handleTopKBlur = async () => {
    const n = Math.round(Number(topK));
    const clamped = Math.min(topKMax, Math.max(topKMin, Number.isFinite(n) ? n : topKMin));
    if (clamped !== topK) setTopK(clamped);
    try {
      await save({ top_k: clamped });
    } catch {
      try {
        const s = await configApi.getRagSettings();
        setTopK(s.top_k);
      } catch {
        /* ignore */
      }
    }
  };

  const handleMinScoreCommit = async (raw: number) => {
    const v = Number.isFinite(raw) ? raw : 0.3;
    const clamped = Math.min(1, Math.max(0, Math.round(v * 100) / 100));
    setMinScore(clamped);
    try {
      await save({ min_score: clamped });
    } catch {
      try {
        const s = await configApi.getRagSettings();
        setMinScore(s.min_score);
      } catch {
        /* ignore */
      }
    }
  };

  return (
    <div
      style={{
        background: C.panel,
        border: `1px solid ${C.border}`,
        borderRadius: 12,
        padding: 20,
        marginBottom: 16,
      }}
    >
      <h2 style={{ margin: '0 0 12px', fontSize: 16, color: C.text }}>RAG 检索</h2>

      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 16,
          paddingBottom: 16,
          borderBottom: `1px solid ${C.border}`,
        }}
      >
        <div style={{ flex: 1, minWidth: 0, fontSize: 14, fontWeight: 600, color: C.text }}>
          Rerank 重排
        </div>
        {loading ? (
          <span style={{ fontSize: 12, color: C.placeholder }}>…</span>
        ) : (
          <ToggleSwitch checked={useRerank} disabled={saving} onChange={(v) => void handleToggle(v)} />
        )}
      </div>

      <div style={{ paddingTop: 16 }}>
        <label style={{ display: 'block', fontSize: 14, fontWeight: 600, color: C.text, marginBottom: 10 }}>
          默认 Top-K
        </label>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <input
            type="number"
            min={topKMin}
            max={topKMax}
            step={1}
            disabled={loading || saving}
            value={topK}
            onChange={(e) => setTopK(Number(e.target.value))}
            onBlur={() => void handleTopKBlur()}
            style={{
              width: 88,
              padding: '8px 10px',
              borderRadius: 8,
              border: `1px solid ${C.border}`,
              background: C.card,
              color: C.text,
              fontSize: 14,
            }}
          />
          <span style={{ fontSize: 12, color: C.muted }}>
            {topKMin}–{topKMax}
          </span>
        </div>
      </div>

      <div style={{ paddingTop: 20, marginTop: 16, borderTop: `1px solid ${C.border}` }}>
        <label style={{ display: 'block', fontSize: 14, fontWeight: 600, color: C.text, marginBottom: 4 }}>
          相关性门槛（最低分）
        </label>
        <p style={{ margin: '0 0 12px', fontSize: 12, color: C.muted, lineHeight: 1.6 }}>
          低于此分的检索片段视为不相关、不喂给模型，避免答非所问 / 幻觉。
          0 关闭过滤；建议 0.3 起。实测相关片段 ≥0.6、域外 &lt;0.27。
        </p>
        <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            disabled={loading || saving}
            value={minScore}
            onChange={(e) => setMinScore(Number(e.target.value))}
            onMouseUp={() => void handleMinScoreCommit(minScore)}
            onTouchEnd={() => void handleMinScoreCommit(minScore)}
            onKeyUp={(e) => {
              if (e.key.startsWith('Arrow')) void handleMinScoreCommit(minScore);
            }}
            style={{ flex: 1, accentColor: C.accent, cursor: loading || saving ? 'not-allowed' : 'pointer' }}
          />
          <input
            type="number"
            min={0}
            max={1}
            step={0.05}
            disabled={loading || saving}
            value={minScore}
            onChange={(e) => setMinScore(Number(e.target.value))}
            onBlur={() => void handleMinScoreCommit(minScore)}
            style={{
              width: 72,
              padding: '8px 10px',
              borderRadius: 8,
              border: `1px solid ${C.border}`,
              background: C.card,
              color: C.text,
              fontSize: 14,
            }}
          />
        </div>
      </div>
    </div>
  );
}

/** @deprecated 使用 RagSettingsCard */
export { RagSettingsCard as RagRerankSettingsCard };
