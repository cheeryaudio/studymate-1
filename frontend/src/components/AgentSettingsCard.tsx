// 设置页：Agent 行为（步数上限、技能开关、外搜相关性闸门）
import React, { useEffect, useState } from 'react';

import { configApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { AgentSettings } from '../types';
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

const rowStyle: React.CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: 16,
  padding: '14px 0',
  borderBottom: `1px solid ${C.border}`,
};

function clamp(n: number, min: number, max: number): number {
  if (!Number.isFinite(n)) return min;
  return Math.min(max, Math.max(min, n));
}

const DEFAULTS: AgentSettings = {
  max_steps: 6,
  max_steps_deep: 30,
  use_skills: true,
  skill_playbook: true,
  search_relevance_gate: true,
  search_relevance_threshold: 0.55,
};

export function AgentSettingsCard() {
  const [original, setOriginal] = useState<AgentSettings>(DEFAULTS);
  const [draft, setDraft] = useState<AgentSettings>(DEFAULTS);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    void (async () => {
      try {
        const s = await configApi.getAgentSettings();
        setOriginal(s);
        setDraft(s);
      } catch {
        toast.error('无法加载 Agent 设置');
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const dirty =
    draft.max_steps !== original.max_steps ||
    draft.max_steps_deep !== original.max_steps_deep ||
    draft.use_skills !== original.use_skills ||
    draft.skill_playbook !== original.skill_playbook ||
    draft.search_relevance_gate !== original.search_relevance_gate ||
    Math.abs(draft.search_relevance_threshold - original.search_relevance_threshold) > 1e-6;

  const handleSave = async () => {
    const patch: Partial<AgentSettings> = {
      max_steps: clamp(Math.round(draft.max_steps), 1, 50),
      max_steps_deep: clamp(Math.round(draft.max_steps_deep), 1, 100),
      use_skills: draft.use_skills,
      skill_playbook: draft.skill_playbook,
      search_relevance_gate: draft.search_relevance_gate,
      search_relevance_threshold: clamp(Number(draft.search_relevance_threshold), 0, 1),
    };
    setSaving(true);
    try {
      const r = await configApi.updateAgentSettings(patch);
      toast.success(r.message || 'Agent 设置已保存');
      const next: AgentSettings = { ...draft, ...patch };
      setOriginal(next);
      setDraft(next);
    } catch {
      // 拦截器已弹错；这里仅恢复编辑态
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
      <h2 style={{ margin: '0 0 4px', fontSize: 16, color: C.text }}>Agent 行为</h2>
      <p style={{ margin: '0 0 8px', fontSize: 12, color: C.muted }}>
        控制 Allen 单轮的最大工具调用步数、技能预设、外搜相关性过滤。
      </p>

      {loading ? (
        <p style={{ color: C.muted, fontSize: 13 }}>加载中…</p>
      ) : (
        <>
          {/* 普通模式步数 */}
          <div style={rowStyle}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>普通模式最大步数</div>
              <div style={{ fontSize: 12, color: C.muted, marginTop: 2 }}>
                Allen 单次回答最多调用工具的步数（1–50）
              </div>
            </div>
            <input
              type="number"
              min={1}
              max={50}
              step={1}
              disabled={saving}
              value={draft.max_steps}
              onChange={(e) =>
                setDraft((d) => ({ ...d, max_steps: Number(e.target.value) }))
              }
              onBlur={() =>
                setDraft((d) => ({ ...d, max_steps: clamp(Math.round(d.max_steps), 1, 50) }))
              }
              style={numInp}
            />
          </div>

          {/* Deep 模式步数 */}
          <div style={rowStyle}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>Deep 模式最大步数</div>
              <div style={{ fontSize: 12, color: C.muted, marginTop: 2 }}>
                深度调研模式的步数上限（1–100）
              </div>
            </div>
            <input
              type="number"
              min={1}
              max={100}
              step={1}
              disabled={saving}
              value={draft.max_steps_deep}
              onChange={(e) =>
                setDraft((d) => ({ ...d, max_steps_deep: Number(e.target.value) }))
              }
              onBlur={() =>
                setDraft((d) => ({ ...d, max_steps_deep: clamp(Math.round(d.max_steps_deep), 1, 100) }))
              }
              style={numInp}
            />
          </div>

          {/* 技能预设 */}
          <div style={rowStyle}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>启用技能预设</div>
              <div style={{ fontSize: 12, color: C.muted, marginTop: 2 }}>
                匹配到 SKILL.md 定义的技能时优先采用
              </div>
            </div>
            <ToggleSwitch
              checked={draft.use_skills}
              disabled={saving}
              onChange={(v) => setDraft((d) => ({ ...d, use_skills: v }))}
            />
          </div>

          {/* Playbook */}
          <div style={rowStyle}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>技能 Playbook 确定执行</div>
              <div style={{ fontSize: 12, color: C.muted, marginTop: 2 }}>
                命中带 playbook 的技能时按脚本直接调用工具，不再让 LLM 选工具
              </div>
            </div>
            <ToggleSwitch
              checked={draft.skill_playbook}
              disabled={saving || !draft.use_skills}
              onChange={(v) => setDraft((d) => ({ ...d, skill_playbook: v }))}
            />
          </div>

          {/* 相关性闸门 */}
          <div style={rowStyle}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>外搜相关性闸门</div>
              <div style={{ fontSize: 12, color: C.muted, marginTop: 2 }}>
                用 LLM 评估外搜结果相关性，低于阈值的丢弃
              </div>
            </div>
            <ToggleSwitch
              checked={draft.search_relevance_gate}
              disabled={saving}
              onChange={(v) => setDraft((d) => ({ ...d, search_relevance_gate: v }))}
            />
          </div>

          {/* 阈值滑块 */}
          <div style={{ padding: '14px 0', borderBottom: `1px solid ${C.border}` }}>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: 8,
              }}
            >
              <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>相关性阈值</div>
              <div style={{ fontSize: 13, color: C.muted }}>
                {draft.search_relevance_threshold.toFixed(2)}
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <input
                type="range"
                min={0}
                max={1}
                step={0.01}
                disabled={saving || !draft.search_relevance_gate}
                value={draft.search_relevance_threshold}
                onChange={(e) =>
                  setDraft((d) => ({
                    ...d,
                    search_relevance_threshold: Number(e.target.value),
                  }))
                }
                style={{ flex: 1, accentColor: C.accent }}
              />
              <input
                type="number"
                min={0}
                max={1}
                step={0.05}
                disabled={saving || !draft.search_relevance_gate}
                value={draft.search_relevance_threshold}
                onChange={(e) =>
                  setDraft((d) => ({
                    ...d,
                    search_relevance_threshold: Number(e.target.value),
                  }))
                }
                onBlur={() =>
                  setDraft((d) => ({
                    ...d,
                    search_relevance_threshold: clamp(
                      Number(d.search_relevance_threshold),
                      0,
                      1,
                    ),
                  }))
                }
                style={{ ...numInp, width: 72 }}
              />
            </div>
            <div style={{ fontSize: 12, color: C.muted, marginTop: 6 }}>
              0 = 全部保留，1 = 仅保留高度相关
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
