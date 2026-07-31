// 设置页：已保存的 LLM 模型预设管理。
// 一条预设 = 一套 provider+model+key（按供应商区分，同名 model 互不冲突）。
// 可新建/编辑/删除/测试，并「设为当前」=账户级激活，对话栏与全站立即跟随。
import React, { useCallback, useEffect, useState } from 'react';

import { llmPresetsApi } from '../api/client';
import {
  CONNECTION_MODE_OPTIONS,
  LLM_MODEL_PLACEHOLDERS,
  OPENAI_COMPAT_LLM_IDS,
  type ConnectionMode,
} from '../constants/providers';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import { C, themeCssVars } from '../theme/colors';
import type { LLMPreset } from '../types';

const formVars: React.CSSProperties = {
  ...themeCssVars(),
  ['--bg-primary' as string]: C.card,
};

const lbl: React.CSSProperties = { display: 'block', fontSize: 12, color: C.textSecondary, marginBottom: 4 };

const inp: React.CSSProperties = {
  width: '100%',
  padding: '8px 10px',
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: 8,
  color: C.text,
  fontSize: 13,
  marginBottom: 12,
  outline: 'none',
};

const primaryBtn: React.CSSProperties = {
  padding: '8px 16px',
  borderRadius: 8,
  border: 'none',
  background: C.accentBtn,
  color: C.accentBtnText,
  cursor: 'pointer',
  fontWeight: 600,
  fontSize: 13,
};

const ghostBtn: React.CSSProperties = {
  padding: '6px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 13,
};

interface FormState {
  name: string;
  provider: string;
  model: string;
  base_url: string;
  api_key: string;
  connection_mode: ConnectionMode;
}

const EMPTY_FORM: FormState = {
  name: '',
  provider: 'openai',
  model: '',
  base_url: '',
  api_key: '',
  connection_mode: 'official_api',
};

export function LLMPresetsCard() {
  const [presets, setPresets] = useState<LLMPreset[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null); // 行级操作中的 preset id 或 'new'
  const [testing, setTesting] = useState<string | null>(null);

  // 表单：editingId=null 且 formOpen=true 表示新建；否则编辑该 id。
  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [keyDirty, setKeyDirty] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await llmPresetsApi.list();
      setPresets(res.items);
      setActiveId(res.active_id);
    } catch {
      // 未登录/未就绪时静默
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const openCreate = () => {
    setEditingId(null);
    setForm(EMPTY_FORM);
    setKeyDirty(false);
    setFormOpen(true);
  };

  const openEdit = (p: LLMPreset) => {
    setEditingId(p.id);
    setForm({
      name: p.name,
      provider: p.provider,
      model: p.model,
      base_url: p.base_url || '',
      api_key: '',
      connection_mode: p.connection_mode,
    });
    setKeyDirty(false);
    setFormOpen(true);
  };

  const closeForm = () => {
    setFormOpen(false);
    setEditingId(null);
  };

  const editingPreset = editingId ? presets.find((p) => p.id === editingId) : null;
  const provLower = form.provider.toLowerCase();
  const showBaseHint =
    form.connection_mode === 'custom_gateway' ||
    provLower === 'ollama' ||
    provLower === 'custom' ||
    provLower === 'azure_openai';

  const submit = async () => {
    if (!form.name.trim()) {
      toast.error('请填写预设名称');
      return;
    }
    if (!form.model.trim()) {
      toast.error('请填写模型名');
      return;
    }
    setBusy(editingId ?? 'new');
    try {
      if (editingId) {
        await llmPresetsApi.update(editingId, {
          name: form.name.trim(),
          provider: form.provider,
          model: form.model.trim(),
          base_url: form.base_url.trim(),
          connection_mode: form.connection_mode,
          // api_key：仅在用户输入过才提交（留空=保留原密钥）
          ...(keyDirty ? { api_key: form.api_key } : {}),
        });
        toast.success('预设已更新');
      } else {
        await llmPresetsApi.create({
          name: form.name.trim(),
          provider: form.provider,
          model: form.model.trim(),
          base_url: form.base_url.trim(),
          api_key: form.api_key,
          connection_mode: form.connection_mode,
        });
        toast.success('预设已创建');
      }
      closeForm();
      await load();
    } catch (e) {
      const msg =
        (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail || '保存失败';
      toast.error(msg);
    } finally {
      setBusy(null);
    }
  };

  const activate = async (p: LLMPreset) => {
    setBusy(p.id);
    try {
      const res = await llmPresetsApi.activate(p.id);
      setPresets(res.items);
      setActiveId(res.active_id);
      toast.success(`已设为当前模型：${p.name}`);
    } catch {
      toast.error('设为当前失败');
    } finally {
      setBusy(null);
    }
  };

  const remove = async (p: LLMPreset) => {
    const ok = await confirmDialog({
      title: '删除预设',
      message: `将删除「${p.name}」。`,
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    setBusy(p.id);
    try {
      await llmPresetsApi.remove(p.id);
      toast.success('已删除');
      await load();
    } catch {
      toast.error('删除失败');
    } finally {
      setBusy(null);
    }
  };

  const test = async (p: LLMPreset) => {
    setTesting(p.id);
    try {
      const r = await llmPresetsApi.test(p.id);
      if (r.success) toast.success(`连接正常，延迟 ${r.latency_ms} ms`);
      else toast.error(`连接失败：${r.error ?? '未知错误'}`);
    } catch {
      toast.error('测试请求失败');
    } finally {
      setTesting(null);
    }
  };

  const modelPh = LLM_MODEL_PLACEHOLDERS[provLower] ?? '见厂商文档';

  return (
    <section
      style={{
        background: C.panel,
        border: `1px solid ${C.border}`,
        borderRadius: 12,
        padding: 18,
        marginBottom: 16,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h2 style={{ margin: 0, fontSize: 16, color: C.text }}>模型预设</h2>
        {!formOpen ? (
          <button type="button" onClick={openCreate} style={ghostBtn}>
            + 新建预设
          </button>
        ) : null}
      </div>
      <p style={{ margin: '8px 0 14px', fontSize: 12, color: C.muted, lineHeight: 1.6 }}>
        保存多套 LLM 配置（按供应商区分，同名模型不冲突），在对话里一键切换、记住上次选择。
        「设为当前」会立即对全站生效。
      </p>

      {loading ? (
        <p style={{ color: C.muted, fontSize: 13 }}>加载中…</p>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {presets.length === 0 ? (
            <p style={{ color: C.muted, fontSize: 13 }}>
              还没有预设。点「新建预设」添加第一套模型配置。未设激活时回落 .env 默认 LLM。
            </p>
          ) : (
            presets.map((p) => {
              const isActive = p.id === activeId;
              const rowBusy = busy === p.id;
              return (
                <div
                  key={p.id}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 10,
                    padding: '10px 12px',
                    borderRadius: 10,
                    border: `1px solid ${isActive ? C.accent : C.border}`,
                    background: C.card,
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span style={{ color: C.text, fontWeight: 600 }}>{p.name}</span>
                      {isActive ? <span style={{ color: C.accent, fontSize: 11 }}>● 当前</span> : null}
                    </div>
                    <div style={{ color: C.muted, fontSize: 12, marginTop: 2 }}>
                      {p.provider} · {p.model}
                      {p.key_configured ? '' : ' · ⚠ 未配置 Key'}
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
                    {!isActive ? (
                      <button type="button" disabled={rowBusy} onClick={() => void activate(p)} style={primaryBtn}>
                        设为当前
                      </button>
                    ) : null}
                    <button
                      type="button"
                      disabled={testing === p.id}
                      onClick={() => void test(p)}
                      style={ghostBtn}
                    >
                      {testing === p.id ? '测试中…' : '测试'}
                    </button>
                    <button type="button" disabled={rowBusy} onClick={() => openEdit(p)} style={ghostBtn}>
                      编辑
                    </button>
                    <button
                      type="button"
                      disabled={rowBusy}
                      onClick={() => void remove(p)}
                      style={{ ...ghostBtn, color: C.errText }}
                    >
                      删除
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      )}

      {formOpen ? (
        <div
          style={{
            marginTop: 14,
            paddingTop: 14,
            borderTop: `1px solid ${C.border}`,
            ...formVars,
          }}
        >
          <div style={{ color: C.text, fontWeight: 600, fontSize: 14, marginBottom: 12 }}>
            {editingId ? '编辑预设' : '新建预设'}
          </div>

          <label style={lbl}>预设名称（自定义别名，便于辨认）</label>
          <input
            style={inp}
            placeholder="如：DeepSeek 主力 / Mimo 便宜版"
            value={form.name}
            onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
          />

          <label style={lbl}>供应商</label>
          <select
            style={inp}
            value={form.provider}
            onChange={(e) => setForm((f) => ({ ...f, provider: e.target.value }))}
          >
            {OPENAI_COMPAT_LLM_IDS.map((x) => (
              <option key={x} value={x}>
                {x}
              </option>
            ))}
          </select>

          <label style={lbl}>模型名（model）</label>
          <input
            style={inp}
            placeholder={modelPh}
            value={form.model}
            onChange={(e) => setForm((f) => ({ ...f, model: e.target.value }))}
          />

          <label style={lbl}>连接方式</label>
          <select
            style={inp}
            value={form.connection_mode}
            onChange={(e) => setForm((f) => ({ ...f, connection_mode: e.target.value as ConnectionMode }))}
          >
            {CONNECTION_MODE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>

          <label style={lbl}>
            Base URL{showBaseHint ? '（此供应商/模式必填）' : '（官方 API 可留空走默认根）'}
          </label>
          <input
            style={inp}
            placeholder={
              form.connection_mode === 'custom_gateway'
                ? 'https://网关完整根地址（通常以 /v1 结尾）'
                : provLower === 'ollama'
                  ? 'http://host.docker.internal:11434/v1'
                  : '留空则使用该供应商默认根地址'
            }
            value={form.base_url}
            onChange={(e) => setForm((f) => ({ ...f, base_url: e.target.value }))}
          />

          <label style={lbl}>
            API Key
            {editingPreset?.key_configured && !keyDirty ? '（已保存，留空不改动）' : ''}
          </label>
          <input
            type="password"
            style={inp}
            autoComplete="off"
            placeholder={
              editingPreset?.key_configured
                ? `已保存 · ${editingPreset.api_key_preview ?? '****'}（输入以替换）`
                : 'sk-... 或按供应商要求填写'
            }
            value={form.api_key}
            onChange={(e) => {
              setKeyDirty(true);
              setForm((f) => ({ ...f, api_key: e.target.value }));
            }}
          />

          <div style={{ display: 'flex', gap: 10, marginTop: 4 }}>
            <button
              type="button"
              style={primaryBtn}
              disabled={busy === (editingId ?? 'new')}
              onClick={() => void submit()}
            >
              {busy === (editingId ?? 'new') ? '保存中…' : editingId ? '保存修改' : '创建预设'}
            </button>
            <button type="button" style={ghostBtn} onClick={closeForm}>
              取消
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
