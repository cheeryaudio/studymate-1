// 对话输入栏上方的可展开 LLM 切换器：收起态显示当前模型（供应商 · model），
// 展开后列出已保存的预设，点选即激活为账户当前模型（全站立即生效）。
// 预设在「设置」里维护；这里只负责快速切换。
import { useCallback, useEffect, useRef, useState } from 'react';

import { llmPresetsApi } from '../api/client';
import { toast } from '../stores/toastStore';
import { C } from '../theme/colors';
import type { LLMPreset } from '../types';

export function ModelSwitcher({ disabled }: { disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const [presets, setPresets] = useState<LLMPreset[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [switching, setSwitching] = useState<string | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await llmPresetsApi.list();
      setPresets(res.items);
      setActiveId(res.active_id);
    } catch {
      // 静默：未配置或未登录时不打扰，展开时再提示
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // 点击外部关闭
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open]);

  const active = presets.find((p) => p.id === activeId) || null;

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next) void load(); // 展开时刷新，反映设置页的最新改动
  };

  const choose = async (p: LLMPreset) => {
    if (p.id === activeId) {
      setOpen(false);
      return;
    }
    setSwitching(p.id);
    try {
      const res = await llmPresetsApi.activate(p.id);
      setPresets(res.items);
      setActiveId(res.active_id);
      setOpen(false);
      toast.success(`已切换到 ${p.name}`);
    } catch {
      toast.error('切换模型失败');
    } finally {
      setSwitching(null);
    }
  };

  const label = active
    ? active.name
    : presets.length === 0
      ? '默认模型（.env）'
      : '选择模型';
  const sub = active ? `${active.provider} · ${active.model}` : '';

  return (
    <div ref={boxRef} style={{ position: 'relative', marginBottom: 10 }}>
      <button
        type="button"
        disabled={disabled}
        onClick={toggle}
        title="切换对话使用的 LLM（账户级，记住上次选择）"
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 8,
          maxWidth: '100%',
          padding: '6px 12px',
          borderRadius: 999,
          border: `1px solid ${open ? C.accent : C.border}`,
          background: C.card,
          color: C.text,
          cursor: disabled ? 'not-allowed' : 'pointer',
          fontSize: 13,
        }}
      >
        <span style={{ color: C.muted, fontSize: 12 }}>模型</span>
        <span style={{ fontWeight: 600, whiteSpace: 'nowrap' }}>{label}</span>
        {sub ? (
          <span
            style={{
              color: C.muted,
              fontSize: 12,
              maxWidth: 220,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {sub}
          </span>
        ) : null}
        <span style={{ color: C.muted, fontSize: 11 }}>{open ? '▲' : '▼'}</span>
      </button>

      {open ? (
        <div
          style={{
            position: 'absolute',
            bottom: 'calc(100% + 6px)',
            left: 0,
            minWidth: 280,
            maxWidth: 420,
            maxHeight: 320,
            overflowY: 'auto',
            background: C.panel,
            border: `1px solid ${C.borderStrong}`,
            borderRadius: 12,
            padding: 6,
            zIndex: 30,
            boxShadow: '0 12px 32px rgba(0,0,0,0.5)',
          }}
        >
          {loading ? (
            <div style={{ padding: 10, color: C.muted, fontSize: 13 }}>加载中…</div>
          ) : presets.length === 0 ? (
            <div style={{ padding: 10, color: C.muted, fontSize: 13, lineHeight: 1.6 }}>
              还没有保存的模型预设。
              <br />
              到「设置 → 模型预设」添加后即可在此快速切换。
            </div>
          ) : (
            presets.map((p) => {
              const isActive = p.id === activeId;
              return (
                <button
                  key={p.id}
                  type="button"
                  disabled={switching != null}
                  onClick={() => void choose(p)}
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'flex-start',
                    gap: 2,
                    width: '100%',
                    textAlign: 'left',
                    padding: '8px 10px',
                    borderRadius: 8,
                    border: `1px solid ${isActive ? C.accent : 'transparent'}`,
                    background: isActive ? C.card : 'transparent',
                    color: C.text,
                    cursor: switching != null ? 'wait' : 'pointer',
                    fontSize: 13,
                  }}
                >
                  <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span style={{ fontWeight: 600 }}>{p.name}</span>
                    {isActive ? (
                      <span style={{ color: C.accent, fontSize: 11 }}>● 当前</span>
                    ) : null}
                    {switching === p.id ? (
                      <span style={{ color: C.muted, fontSize: 11 }}>切换中…</span>
                    ) : null}
                  </span>
                  <span style={{ color: C.muted, fontSize: 12 }}>
                    {p.provider} · {p.model}
                  </span>
                </button>
              );
            })
          )}
        </div>
      ) : null}
    </div>
  );
}
