// 设置页：外搜（SearXNG / DuckDuckGo / Auto，Semantic Scholar API Key）
import React, { useEffect, useState } from 'react';

import { configApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { WebSearchProvider, WebSearchSettings, WebSearchSettingsUpdate } from '../types';
import { C } from '../theme/colors';

const PROVIDER_OPTIONS: { value: WebSearchProvider; label: string; hint: string }[] = [
  { value: 'auto', label: 'Auto', hint: '优先 SearXNG，失败回退 DDG' },
  { value: 'searxng', label: 'SearXNG', hint: '使用自建/公开 SearXNG' },
  { value: 'ddg', label: 'DuckDuckGo', hint: '直连 DDG HTML 接口' },
];

const inp: React.CSSProperties = {
  width: '100%',
  padding: '8px 10px',
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: 8,
  color: C.text,
  fontSize: 13,
  outline: 'none',
  boxSizing: 'border-box',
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

const ghostBtn: React.CSSProperties = {
  padding: '6px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 12,
};

const DEFAULTS: WebSearchSettings = {
  provider: 'auto',
  searxng_url: '',
  semantic_scholar_api_key_configured: false,
  semantic_scholar_api_key_preview: null,
};

export function WebSearchSettingsCard() {
  const [original, setOriginal] = useState<WebSearchSettings>(DEFAULTS);
  const [provider, setProvider] = useState<WebSearchProvider>('auto');
  const [searxngUrl, setSearxngUrl] = useState('');
  // 输入框中的 API Key 草稿：空字符串 = "不修改"；用户主动点 "清空" 才发空串覆盖
  const [apiKeyDraft, setApiKeyDraft] = useState('');
  const [clearKey, setClearKey] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const applyServer = (s: WebSearchSettings) => {
    setOriginal(s);
    setProvider(s.provider);
    setSearxngUrl(s.searxng_url || '');
    setApiKeyDraft('');
    setClearKey(false);
  };

  useEffect(() => {
    void (async () => {
      try {
        const s = await configApi.getWebSearchSettings();
        applyServer(s);
      } catch {
        toast.error('无法加载外搜设置');
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const showSearxngField = provider === 'searxng' || provider === 'auto';

  const dirty =
    provider !== original.provider ||
    (showSearxngField && searxngUrl !== (original.searxng_url || '')) ||
    apiKeyDraft.length > 0 ||
    clearKey;

  const handleSave = async () => {
    const patch: WebSearchSettingsUpdate = {};
    if (provider !== original.provider) patch.provider = provider;
    if (showSearxngField && searxngUrl !== (original.searxng_url || '')) {
      patch.searxng_url = searxngUrl.trim();
    }
    // API Key：clearKey 优先（发空串清空）；否则只在用户填了值时覆盖
    if (clearKey) {
      patch.semantic_scholar_api_key = '';
    } else if (apiKeyDraft.trim().length > 0) {
      patch.semantic_scholar_api_key = apiKeyDraft.trim();
    }

    setSaving(true);
    try {
      const r = await configApi.updateWebSearchSettings(patch);
      toast.success(r.message || '外搜设置已保存');
      // 重新拉取一次拿到 preview/configured 的最新状态
      try {
        const fresh = await configApi.getWebSearchSettings();
        applyServer(fresh);
      } catch {
        /* 拉取失败不影响保存成功提示 */
      }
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
      <h2 style={{ margin: '0 0 4px', fontSize: 16, color: C.text }}>外部搜索</h2>
      <p style={{ margin: '0 0 12px', fontSize: 12, color: C.muted }}>
        Allen 在 web 搜索 / 学术外搜时使用的引擎与 API Key。
      </p>

      {loading ? (
        <p style={{ color: C.muted, fontSize: 13 }}>加载中…</p>
      ) : (
        <>
          {/* 引擎选择 */}
          <div style={{ marginBottom: 16 }}>
            <div style={{ fontSize: 13, color: C.muted, marginBottom: 8 }}>搜索引擎</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {PROVIDER_OPTIONS.map((opt) => {
                const active = provider === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setProvider(opt.value)}
                    disabled={saving}
                    title={opt.hint}
                    style={{
                      padding: '8px 14px',
                      borderRadius: 8,
                      border: `1px solid ${active ? C.borderStrong : C.border}`,
                      background: active ? C.accentBtn : C.card,
                      color: active ? C.accentBtnText : C.text,
                      cursor: saving ? 'not-allowed' : 'pointer',
                      fontSize: 13,
                      fontWeight: active ? 600 : 400,
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
            <div style={{ fontSize: 12, color: C.muted, marginTop: 6 }}>
              {PROVIDER_OPTIONS.find((o) => o.value === provider)?.hint}
            </div>
          </div>

          {/* SearXNG URL */}
          {showSearxngField && (
            <div style={{ marginBottom: 16 }}>
              <label
                style={{
                  display: 'block',
                  fontSize: 13,
                  color: C.muted,
                  marginBottom: 6,
                }}
              >
                SearXNG 地址
              </label>
              <input
                style={inp}
                value={searxngUrl}
                disabled={saving}
                onChange={(e) => setSearxngUrl(e.target.value)}
                placeholder="http://host.docker.internal:8081"
                autoComplete="off"
              />
            </div>
          )}

          {/* Semantic Scholar API Key */}
          <div style={{ marginBottom: 16 }}>
            <div
              style={{
                display: 'flex',
                alignItems: 'baseline',
                justifyContent: 'space-between',
                marginBottom: 6,
                gap: 8,
              }}
            >
              <label style={{ fontSize: 13, color: C.muted }}>Semantic Scholar API Key</label>
              {original.semantic_scholar_api_key_configured && !clearKey && (
                <span style={{ fontSize: 12, color: C.ok }}>
                  已配置
                  {original.semantic_scholar_api_key_preview
                    ? ` (${original.semantic_scholar_api_key_preview}****)`
                    : ''}
                </span>
              )}
              {clearKey && (
                <span style={{ fontSize: 12, color: C.errText }}>保存后将清空</span>
              )}
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                style={{ ...inp, flex: 1 }}
                type="password"
                value={apiKeyDraft}
                disabled={saving || clearKey}
                onChange={(e) => setApiKeyDraft(e.target.value)}
                placeholder={
                  original.semantic_scholar_api_key_configured
                    ? '留空则不修改'
                    : '可选，未配置时走匿名'
                }
                autoComplete="off"
              />
              {original.semantic_scholar_api_key_configured && !clearKey && (
                <button
                  type="button"
                  style={ghostBtn}
                  disabled={saving}
                  onClick={() => {
                    setApiKeyDraft('');
                    setClearKey(true);
                  }}
                >
                  清空
                </button>
              )}
              {clearKey && (
                <button
                  type="button"
                  style={ghostBtn}
                  disabled={saving}
                  onClick={() => setClearKey(false)}
                >
                  撤销
                </button>
              )}
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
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
