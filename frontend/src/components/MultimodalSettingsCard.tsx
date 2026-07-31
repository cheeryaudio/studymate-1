// 设置 → 多模态：配置图像生成/分析的 provider、Base URL、API Key、模型 ID。
import React, { useCallback, useEffect, useState } from 'react';

import { multimodalConfigApi } from '../api/client';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import { C } from '../theme/colors';
import type { MultimodalSettings } from '../types';

const CARD: React.CSSProperties = {
  background: C.panel,
  border: `1px solid ${C.border}`,
  borderRadius: 12,
  padding: 18,
  marginBottom: 16,
};

const INPUT: React.CSSProperties = {
  width: '100%',
  padding: '8px 10px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: C.bg,
  color: C.text,
  fontSize: 13,
  outline: 'none',
  boxSizing: 'border-box',
};

const LABEL: React.CSSProperties = { color: C.muted, fontSize: 12, marginBottom: 4 };

export function MultimodalSettingsCard() {
  const [settings, setSettings] = useState<MultimodalSettings | null>(null);
  const [provider, setProvider] = useState('openai_compat');
  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [imageModel, setImageModel] = useState('gpt-image-1');
  const [visionModel, setVisionModel] = useState('gpt-4o-mini');
  const [saving, setSaving] = useState(false);

  const refresh = useCallback(async () => {
    const s = await multimodalConfigApi.get();
    setSettings(s);
    setProvider(s.provider && s.provider !== 'none' ? s.provider : 'openai_compat');
    setBaseUrl(s.base_url || '');
    setImageModel(s.image_model || 'gpt-image-1');
    setVisionModel(s.vision_model || 'gpt-4o-mini');
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const onSave = async () => {
    setSaving(true);
    try {
      const res = await multimodalConfigApi.update({
        provider,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
        image_model: imageModel.trim(),
        vision_model: visionModel.trim(),
      });
      toast.success(res.message || '已保存');
      setApiKey('');
      await refresh();
    } catch {
      /* 拦截器已提示 */
    } finally {
      setSaving(false);
    }
  };

  const onDisable = async () => {
    const ok = await confirmDialog({
      title: '关闭多模态',
      message: '关闭后已保存的 API Key 会被清空，重新启用需要再填一次。',
      confirmText: '关闭',
      danger: true,
    });
    if (!ok) return;
    try {
      await multimodalConfigApi.update({ provider: 'none' });
      toast.success('已关闭');
      await refresh();
    } catch {
      /* 拦截器已提示 */
    }
  };

  return (
    <div style={CARD}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 12 }}>
        <h2 style={{ margin: 0, fontSize: 16, color: C.text }}>多模态（图像）</h2>
        <span style={{ fontSize: 11, color: settings?.ready ? C.ok : C.muted }}>
          {settings?.ready ? '已就绪' : '未配置'}
        </span>
      </div>
      <p style={{ margin: '0 0 14px', color: C.muted, fontSize: 12, lineHeight: 1.6 }}>
        用于研究工作区"多媒体"标签下的图像生成与分析。兼容 OpenAI 形态接口（gpt-image-1 / DALL-E / 自托管网关）。
        未配置时多媒体区只能上传与浏览。
      </p>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div>
          <div style={LABEL}>Provider</div>
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            style={{ ...INPUT, padding: '8px 10px' }}
          >
            <option value="openai_compat">OpenAI 兼容（gpt-image-1 / DALL-E / 网关）</option>
            <option value="none">关闭</option>
          </select>
        </div>
        <div>
          <div style={LABEL}>Base URL（可选；自托管或聚合网关）</div>
          <input
            type="text"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="例：https://api.openai.com/v1 或 https://your-gateway.com/v1"
            style={INPUT}
          />
        </div>
        <div>
          <div style={LABEL}>
            API Key
            {settings?.key_configured ? (
              <span style={{ color: C.ok, marginLeft: 8 }}>
                · 已保存{settings.api_key_preview ? `（${settings.api_key_preview}）` : ''}
              </span>
            ) : null}
          </div>
          <input
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder={settings?.key_configured ? '留空保留原 Key' : '输入 API Key'}
            style={INPUT}
            autoComplete="off"
          />
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
          <div>
            <div style={LABEL}>图像生成模型</div>
            <input
              type="text"
              value={imageModel}
              onChange={(e) => setImageModel(e.target.value)}
              placeholder="gpt-image-1 / dall-e-3"
              style={INPUT}
            />
          </div>
          <div>
            <div style={LABEL}>图像分析（Vision）模型</div>
            <input
              type="text"
              value={visionModel}
              onChange={(e) => setVisionModel(e.target.value)}
              placeholder="gpt-4o-mini / gpt-4o"
              style={INPUT}
            />
          </div>
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 4 }}>
          <button
            type="button"
            onClick={() => void onDisable()}
            style={{
              padding: '8px 14px',
              borderRadius: 8,
              border: `1px solid ${C.border}`,
              background: 'transparent',
              color: C.muted,
              cursor: 'pointer',
              fontSize: 13,
            }}
          >
            关闭多模态
          </button>
          <button
            type="button"
            disabled={saving}
            onClick={() => void onSave()}
            style={{
              padding: '8px 18px',
              borderRadius: 8,
              border: 'none',
              background: C.accentBtn,
              color: C.accentBtnText,
              cursor: saving ? 'not-allowed' : 'pointer',
              fontSize: 13,
              fontWeight: 600,
              opacity: saving ? 0.6 : 1,
            }}
          >
            {saving ? '保存中…' : '保存配置'}
          </button>
        </div>
      </div>
    </div>
  );
}
