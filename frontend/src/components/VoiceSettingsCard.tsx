// 设置 → 语音：TTS provider / 模型 / 发音人 + 本地试听。
import React, { useCallback, useEffect, useState } from 'react';

import { ttsConfigApi, voiceApi } from '../api/client';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import { C } from '../theme/colors';
import type { TtsSettings } from '../types';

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

export function VoiceSettingsCard() {
  const [settings, setSettings] = useState<TtsSettings | null>(null);
  const [provider, setProvider] = useState('openai');
  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [model, setModel] = useState('tts-1');
  const [voice, setVoice] = useState('alloy');
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState(false);

  const refresh = useCallback(async () => {
    const s = await ttsConfigApi.get();
    setSettings(s);
    setProvider(s.provider && s.provider !== 'none' ? s.provider : 'openai');
    setBaseUrl(s.base_url || '');
    setModel(s.model || 'tts-1');
    setVoice(s.voice || 'alloy');
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const onSave = async () => {
    setSaving(true);
    try {
      const res = await ttsConfigApi.update({
        provider,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
        model: model.trim(),
        voice: voice.trim(),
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
      title: '关闭语音合成',
      message: '关闭后已保存的 API Key 会被清空，重新启用需要再填一次。',
      confirmText: '关闭',
      danger: true,
    });
    if (!ok) return;
    try {
      await ttsConfigApi.update({ provider: 'none' });
      toast.success('已关闭');
      await refresh();
    } catch {
      /* 拦截器已提示 */
    }
  };

  const onTest = async () => {
    if (!settings?.ready) {
      toast.error('请先保存有效的 TTS 配置');
      return;
    }
    setProbing(true);
    try {
      const url = await voiceApi.synthesize('你好，这是 ATLAS 语音合成测试。');
      const audio = new Audio(url);
      audio.play().catch(() => toast.error('浏览器拒绝自动播放'));
      audio.addEventListener('ended', () => URL.revokeObjectURL(url));
    } catch {
      /* 拦截器已提示 */
    } finally {
      setProbing(false);
    }
  };

  return (
    <div style={CARD}>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'baseline',
          marginBottom: 12,
        }}
      >
        <h2 style={{ margin: 0, fontSize: 16, color: C.text }}>语音 · TTS</h2>
        <span style={{ fontSize: 11, color: settings?.ready ? C.ok : C.muted }}>
          {settings?.ready ? '已就绪' : '未配置'}
        </span>
      </div>
      <p style={{ margin: '0 0 14px', color: C.muted, fontSize: 12, lineHeight: 1.6 }}>
        给助手消息底部加 🔊 播放按钮使用。默认走标准 OpenAI <code>audio.speech</code> 接口；
        选 <strong>openai_compat</strong> 时改走 <code>chat/completions</code>（小米 mimo / 等非标准网关）。
      </p>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div>
          <div style={LABEL}>Provider</div>
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            style={{ ...INPUT, padding: '8px 10px' }}
          >
            <option value="openai">OpenAI 标准（tts-1 / gpt-4o-mini-tts）</option>
            <option value="openai_compat">
              OpenAI 兼容（小米 mimo / chat-style，把文字塞 assistant role）
            </option>
            <option value="none">关闭</option>
          </select>
        </div>
        <div>
          <div style={LABEL}>Base URL（OpenAI 留空，自有网关填）</div>
          <input
            type="text"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
            placeholder="例：https://token-plan-cn.xiaomimimo.com/v1"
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
            <div style={LABEL}>TTS 模型</div>
            <input
              type="text"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="tts-1 / mimo-v2-tts"
              style={INPUT}
            />
          </div>
          <div>
            <div style={LABEL}>发音人 voice</div>
            <input
              type="text"
              value={voice}
              onChange={(e) => setVoice(e.target.value)}
              placeholder="alloy / echo / fable / nova / shimmer"
              style={INPUT}
            />
          </div>
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 4, gap: 8 }}>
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
            关闭 TTS
          </button>
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              disabled={probing || !settings?.ready}
              onClick={() => void onTest()}
              style={{
                padding: '8px 14px',
                borderRadius: 8,
                border: `1px solid ${C.border}`,
                background: 'transparent',
                color: C.text,
                cursor: probing || !settings?.ready ? 'not-allowed' : 'pointer',
                fontSize: 13,
                opacity: probing || !settings?.ready ? 0.5 : 1,
              }}
            >
              {probing ? '合成中…' : '🔊 试听'}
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
    </div>
  );
}
