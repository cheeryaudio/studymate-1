// 设置页：免费划词/全文翻译引擎（Google / Bing / 百度 / LibreTranslate）
import React, { useEffect, useState } from 'react';

import { configApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { FreeTranslateProvider, TranslationSettings } from '../types';

const C = {
  panel: '#1a1d27',
  border: '#2d3148',
  text: '#e2e8f0',
  muted: '#94a3b8',
  accent: '#6366f1',
  ok: '#10b981',
};

const PROVIDER_OPTIONS: { value: FreeTranslateProvider; label: string; hint: string }[] = [
  {
    value: 'bing',
    label: 'Bing（Microsoft Edge）',
    hint: '国内可用，无需 API Key，推荐默认',
  },
  {
    value: 'google',
    label: 'Google',
    hint: '需能访问 Google 网络',
  },
  {
    value: 'baidu',
    label: '百度翻译',
    hint: '请填写下方开放平台 App ID 与密钥',
  },
  {
    value: 'libretranslate',
    label: 'LibreTranslate',
    hint: '需填写 API Key；可填自建服务地址',
  },
];

const lbl: React.CSSProperties = {
  display: 'block',
  fontSize: 12,
  color: C.muted,
  marginBottom: 4,
};

function inp(): React.CSSProperties {
  return {
    width: '100%',
    padding: '8px 10px',
    background: '#242736',
    border: `1px solid ${C.border}`,
    borderRadius: 8,
    color: C.text,
    fontSize: 13,
    marginBottom: 12,
    outline: 'none',
    boxSizing: 'border-box',
  };
}

const ghostBtn: React.CSSProperties = {
  padding: '6px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 13,
};

const primaryBtn: React.CSSProperties = {
  padding: '8px 16px',
  borderRadius: 8,
  border: 'none',
  background: C.accent,
  color: '#fff',
  cursor: 'pointer',
  fontSize: 13,
};

export function TranslationSettingsCard() {
  const [settings, setSettings] = useState<TranslationSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);

  const [provider, setProvider] = useState<FreeTranslateProvider>('bing');
  const [libreBaseUrl, setLibreBaseUrl] = useState('https://libretranslate.com');
  const [libreKey, setLibreKey] = useState('');
  const [baiduAppId, setBaiduAppId] = useState('');
  const [baiduSecret, setBaiduSecret] = useState('');

  const load = async () => {
    try {
      const s = await configApi.getTranslationSettings();
      setSettings(s);
      setProvider(s.provider);
      setLibreBaseUrl(s.libretranslate_base_url || 'https://libretranslate.com');
      setLibreKey('');
      setBaiduAppId('');
      setBaiduSecret('');
    } catch {
      setSettings(null);
    }
  };

  useEffect(() => {
    void (async () => {
      try {
        await load();
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const startEdit = () => {
    if (settings) {
      setProvider(settings.provider);
      setLibreBaseUrl(settings.libretranslate_base_url || 'https://libretranslate.com');
    }
    setLibreKey('');
    setBaiduAppId('');
    setBaiduSecret('');
    setEditing(true);
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await configApi.updateTranslationSettings({
        provider,
        libretranslate_base_url: libreBaseUrl,
        libretranslate_api_key: libreKey,
        baidu_app_id: baiduAppId,
        baidu_secret_key: baiduSecret,
      });
      toast.success('翻译配置已保存');
      setEditing(false);
      await load();
    } catch {
      toast.error('保存失败');
    } finally {
      setSaving(false);
    }
  };

  const handleTest = async () => {
    setTesting(true);
    try {
      const testProvider = editing ? provider : settings?.provider;
      const r = await configApi.testTranslation(testProvider);
      if (r.success) {
        toast.success(`测试成功：${r.translated_text ?? ''}`);
      } else {
        toast.error(r.error ?? '翻译测试失败');
      }
    } catch {
      toast.error('测试请求失败');
    } finally {
      setTesting(false);
    }
  };

  const current = editing ? provider : settings?.provider ?? 'bing';
  const currentLabel = PROVIDER_OPTIONS.find((o) => o.value === current)?.label ?? current;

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
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <h2 style={{ margin: 0, fontSize: 16, color: C.text }}>免费翻译</h2>
        {!editing && settings && (
          <button type="button" style={ghostBtn} onClick={startEdit}>
            编辑
          </button>
        )}
      </div>
      <p style={{ margin: '0 0 16px', fontSize: 12, color: C.muted, lineHeight: 1.5 }}>
        文献阅读划词翻译与「免费」全文翻译使用此引擎。部分用户无法访问 Google，请在下方选择 Bing、百度或 LibreTranslate。
      </p>

      {loading ? (
        <p style={{ color: C.muted, fontSize: 13 }}>加载中…</p>
      ) : !settings && !editing ? (
        <p style={{ color: '#ef4444', fontSize: 13 }}>无法加载翻译配置</p>
      ) : editing ? (
        <>
          <label style={lbl}>默认引擎</label>
          <div style={{ marginBottom: 16 }}>
            {PROVIDER_OPTIONS.map((opt) => (
              <label
                key={opt.value}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 8,
                  marginBottom: 10,
                  cursor: 'pointer',
                  fontSize: 13,
                  color: C.text,
                }}
              >
                <input
                  type="radio"
                  name="free-translate-provider"
                  checked={provider === opt.value}
                  onChange={() => setProvider(opt.value)}
                  style={{ marginTop: 3 }}
                />
                <span>
                  <strong>{opt.label}</strong>
                  <span style={{ display: 'block', fontSize: 11, color: C.muted, marginTop: 2 }}>
                    {opt.hint}
                  </span>
                </span>
              </label>
            ))}
          </div>

          {(provider === 'libretranslate' || settings?.libretranslate_api_key_configured) && (
            <>
              <label style={lbl}>LibreTranslate 服务地址</label>
              <input
                style={inp()}
                value={libreBaseUrl}
                onChange={(e) => setLibreBaseUrl(e.target.value)}
                placeholder="https://libretranslate.com"
              />
              <label style={lbl}>
                LibreTranslate API Key
                {settings?.libretranslate_api_key_configured && (
                  <span style={{ marginLeft: 6, color: C.ok }}>
                    已配置 {settings.libretranslate_api_key_preview}
                  </span>
                )}
              </label>
              <input
                style={inp()}
                type="password"
                value={libreKey}
                onChange={(e) => setLibreKey(e.target.value)}
                placeholder={settings?.libretranslate_api_key_configured ? '留空则不修改' : '必填'}
                autoComplete="off"
              />
            </>
          )}

          {(provider === 'baidu' ||
            settings?.baidu_app_id_configured ||
            settings?.baidu_secret_configured) && (
            <>
              <label style={lbl}>
                百度 App ID
                {settings?.baidu_app_id_configured && (
                  <span style={{ marginLeft: 6, color: C.ok }}>
                    已配置 {settings.baidu_app_id_preview}
                  </span>
                )}
              </label>
              <input
                style={inp()}
                value={baiduAppId}
                onChange={(e) => setBaiduAppId(e.target.value)}
                placeholder={
                  settings?.baidu_app_id_configured ? '留空则不修改' : '从 fanyi.baidu.com/api 申请'
                }
                autoComplete="off"
              />
              <label style={lbl}>
                百度密钥
                {settings?.baidu_secret_configured && (
                  <span style={{ marginLeft: 6, color: C.ok }}>已配置</span>
                )}
              </label>
              <input
                style={inp()}
                type="password"
                value={baiduSecret}
                onChange={(e) => setBaiduSecret(e.target.value)}
                placeholder={settings?.baidu_secret_configured ? '留空则不修改' : '与 App ID 配对'}
                autoComplete="off"
              />
            </>
          )}

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button type="button" style={primaryBtn} disabled={saving} onClick={() => void handleSave()}>
              {saving ? '保存中…' : '保存'}
            </button>
            <button type="button" style={ghostBtn} disabled={testing} onClick={() => void handleTest()}>
              {testing ? '测试中…' : '测试连接'}
            </button>
            <button
              type="button"
              style={ghostBtn}
              onClick={() => {
                setEditing(false);
                if (settings) {
                  setProvider(settings.provider);
                  setLibreBaseUrl(settings.libretranslate_base_url);
                }
              }}
            >
              取消
            </button>
          </div>
        </>
      ) : (
        <>
          <p style={{ margin: '0 0 8px', fontSize: 13 }}>
            当前默认：<strong style={{ color: C.accent }}>{currentLabel}</strong>
          </p>
          {settings?.provider === 'libretranslate' && (
            <p style={{ margin: '0 0 8px', fontSize: 12, color: C.muted }}>
              LibreTranslate：{settings.libretranslate_base_url}
              {settings.libretranslate_api_key_configured
                ? ` · Key ${settings.libretranslate_api_key_preview}`
                : ' · 未配置 Key'}
            </p>
          )}
          {settings?.provider === 'baidu' && (
            <p style={{ margin: '0 0 8px', fontSize: 12, color: C.muted }}>
              百度：
              {settings.baidu_app_id_configured && settings.baidu_secret_configured
                ? `已配置 App ID ${settings.baidu_app_id_preview}`
                : '未配置官方 API，翻译可能失败'}
            </p>
          )}
          <button type="button" style={ghostBtn} disabled={testing} onClick={() => void handleTest()}>
            {testing ? '测试中…' : '测试当前引擎'}
          </button>
        </>
      )}
    </div>
  );
}
