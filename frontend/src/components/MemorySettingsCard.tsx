// 设置页：长期记忆注入（每轮注入条数与相似度阈值）
import React, { useEffect, useState } from 'react';

import { configApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { MemorySettings } from '../types';
import { C } from '../theme/colors';

const numInp: React.CSSProperties = {
  width: 96,
  padding: '8px 10px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: C.card,
  color: C.text,
  fontSize: 14,
};

const primaryBtn: React.CSSProperties = {
  padding: '8px 18px',
  borderRadius: 8,
  border: 'none',
  background: C.accentBtn,
  color: C.accentBtnText,
  cursor: 'pointer',
  fontSize: 13,
  fontWeight: 600,
};

function clamp(n: number, min: number, max: number): number {
  if (!Number.isFinite(n)) return min;
  return Math.min(max, Math.max(min, n));
}

const DEFAULTS: MemorySettings = {
  inject_top_k: 4,
  inject_min_score: 0.3,
};

export function MemorySettingsCard() {
  const [original, setOriginal] = useState<MemorySettings>(DEFAULTS);
  const [draft, setDraft] = useState<MemorySettings>(DEFAULTS);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    void (async () => {
      try {
        const s = await configApi.getMemorySettings();
        setOriginal(s);
        setDraft(s);
      } catch {
        toast.error('无法加载记忆设置');
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const dirty =
    draft.inject_top_k !== original.inject_top_k ||
    Math.abs(draft.inject_min_score - original.inject_min_score) > 1e-6;

  const handleSave = async () => {
    const patch: Partial<MemorySettings> = {
      inject_top_k: clamp(Math.round(draft.inject_top_k), 0, 20),
      inject_min_score: clamp(Number(draft.inject_min_score), 0, 1),
    };
    setSaving(true);
    try {
      const r = await configApi.updateMemorySettings(patch);
      toast.success(r.message || '记忆设置已保存');
      const next: MemorySettings = { ...draft, ...patch };
      setOriginal(next);
      setDraft(next);
    } catch {
      // 拦截器已弹错
    } finally {
      setSaving(false);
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
      <h2 style={{ margin: '0 0 4px', fontSize: 16, color: C.text }}>长期记忆注入</h2>
      <p style={{ margin: '0 0 8px', fontSize: 12, color: C.muted }}>
        每轮对话开始时从历史记忆里检索相关片段注入到上下文。0 = 关闭记忆注入。
      </p>

      {loading ? (
        <p style={{ color: C.muted, fontSize: 13 }}>加载中…</p>
      ) : (
        <>
          {/* Top-K */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 16,
              padding: '14px 0',
              borderBottom: `1px solid ${C.border}`,
            }}
          >
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>每轮注入条数</div>
              <div style={{ fontSize: 12, color: C.muted, marginTop: 2 }}>
                每轮注入几条历史长期记忆（0–20，0 表示关闭）
              </div>
            </div>
            <input
              type="number"
              min={0}
              max={20}
              step={1}
              disabled={saving}
              value={draft.inject_top_k}
              onChange={(e) =>
                setDraft((d) => ({ ...d, inject_top_k: Number(e.target.value) }))
              }
              onBlur={() =>
                setDraft((d) => ({ ...d, inject_top_k: clamp(Math.round(d.inject_top_k), 0, 20) }))
              }
              style={numInp}
            />
          </div>

          {/* 阈值 */}
          <div style={{ padding: '14px 0', borderBottom: `1px solid ${C.border}` }}>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: 8,
              }}
            >
              <div>
                <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>最小相似度阈值</div>
                <div style={{ fontSize: 12, color: C.muted, marginTop: 2 }}>
                  相似度低于此值的记忆不会注入
                </div>
              </div>
              <div style={{ fontSize: 13, color: C.muted }}>
                {draft.inject_min_score.toFixed(2)}
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <input
                type="range"
                min={0}
                max={1}
                step={0.01}
                disabled={saving || draft.inject_top_k === 0}
                value={draft.inject_min_score}
                onChange={(e) =>
                  setDraft((d) => ({ ...d, inject_min_score: Number(e.target.value) }))
                }
                style={{ flex: 1, accentColor: C.accent }}
              />
              <input
                type="number"
                min={0}
                max={1}
                step={0.05}
                disabled={saving || draft.inject_top_k === 0}
                value={draft.inject_min_score}
                onChange={(e) =>
                  setDraft((d) => ({ ...d, inject_min_score: Number(e.target.value) }))
                }
                onBlur={() =>
                  setDraft((d) => ({
                    ...d,
                    inject_min_score: clamp(Number(d.inject_min_score), 0, 1),
                  }))
                }
                style={{ ...numInp, width: 72 }}
              />
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 16 }}>
            <button
              type="button"
              style={{
                ...primaryBtn,
                opacity: dirty && !saving ? 1 : 0.45,
                cursor: dirty && !saving ? 'pointer' : 'not-allowed',
              }}
              disabled={!dirty || saving}
              onClick={() => void handleSave()}
            >
              {saving ? '保存中…' : '保存'}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
