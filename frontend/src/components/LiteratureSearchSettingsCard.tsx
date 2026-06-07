// 设置页：文献检索源 —— Google Scholar（经 SerpApi，用户自带 key）开关与 key
import React, { useEffect, useState } from 'react';

import { configApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { LiteratureSearchSettings, LiteratureSearchSettingsUpdate } from '../types';
import { C } from '../theme/colors';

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

const DEFAULTS: LiteratureSearchSettings = {
  google_scholar_enabled: false,
  serpapi_key_configured: false,
  serpapi_key_preview: null,
};

export function LiteratureSearchSettingsCard() {
  const [original, setOriginal] = useState<LiteratureSearchSettings>(DEFAULTS);
  const [enabled, setEnabled] = useState(false);
  // 输入框中的 key 草稿：空字符串 = "不修改"；用户主动点 "清空" 才发空串覆盖
  const [keyDraft, setKeyDraft] = useState('');
  const [clearKey, setClearKey] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const applyServer = (s: LiteratureSearchSettings) => {
    setOriginal(s);
    setEnabled(s.google_scholar_enabled);
    setKeyDraft('');
    setClearKey(false);
  };

  useEffect(() => {
    void (async () => {
      try {
        const s = await configApi.getLiteratureSearchSettings();
        applyServer(s);
      } catch {
        toast.error('无法加载文献检索源设置');
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const dirty =
    enabled !== original.google_scholar_enabled || keyDraft.length > 0 || clearKey;

  // 启用 Google Scholar 但既无现存 key、也没填新 key → 不允许保存
  const willHaveKey = clearKey ? false : keyDraft.trim().length > 0 || original.serpapi_key_configured;
  const blockedByMissingKey = enabled && !willHaveKey;

  const handleSave = async () => {
    if (blockedByMissingKey) {
      toast.error('启用 Google Scholar 需先填写 SerpApi key');
      return;
    }
    const patch: LiteratureSearchSettingsUpdate = {};
    if (enabled !== original.google_scholar_enabled) patch.google_scholar_enabled = enabled;
    if (clearKey) {
      patch.serpapi_key = '';
    } else if (keyDraft.trim().length > 0) {
      patch.serpapi_key = keyDraft.trim();
    }

    setSaving(true);
    try {
      const r = await configApi.updateLiteratureSearchSettings(patch);
      toast.success(r.message || '文献检索源设置已保存');
      try {
        const fresh = await configApi.getLiteratureSearchSettings();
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
      <h2 style={{ margin: '0 0 6px', fontSize: 16, color: C.text }}>文献检索源</h2>
      <p style={{ margin: '0 0 14px', fontSize: 12, color: C.muted, lineHeight: 1.6 }}>
        默认已启用 OpenAlex（2.5 亿+）、arXiv、PubMed。Google Scholar 无官方 API，需经
        SerpApi 转售接口接入（按查询计费，使用你自己的 key）。启用后会作为附加检索源参与检索。
      </p>

      {loading ? (
        <p style={{ color: C.muted, fontSize: 13 }}>加载中…</p>
      ) : (
        <>
          {/* 启用开关 */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginBottom: 16,
              gap: 12,
            }}
          >
            <label style={{ fontSize: 13, color: C.text }}>启用 Google Scholar（SerpApi）</label>
            <button
              type="button"
              role="switch"
              aria-checked={enabled}
              disabled={saving}
              onClick={() => setEnabled((v) => !v)}
              style={{
                width: 46,
                height: 26,
                borderRadius: 13,
                border: `1px solid ${enabled ? C.borderStrong : C.border}`,
                background: enabled ? C.accentBtn : C.card,
                position: 'relative',
                cursor: saving ? 'not-allowed' : 'pointer',
                transition: 'background 0.15s',
                flexShrink: 0,
              }}
            >
              <span
                style={{
                  position: 'absolute',
                  top: 2,
                  left: enabled ? 22 : 2,
                  width: 20,
                  height: 20,
                  borderRadius: '50%',
                  background: enabled ? C.accentBtnText : C.muted,
                  transition: 'left 0.15s',
                }}
              />
            </button>
          </div>

          {/* SerpApi Key */}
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
              <label style={{ fontSize: 13, color: C.muted }}>SerpApi Key</label>
              {original.serpapi_key_configured && !clearKey && (
                <span style={{ fontSize: 12, color: C.ok }}>
                  已配置
                  {original.serpapi_key_preview ? ` (${original.serpapi_key_preview}****)` : ''}
                </span>
              )}
              {clearKey && <span style={{ fontSize: 12, color: C.errText }}>保存后将清空</span>}
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                style={{ ...inp, flex: 1 }}
                type="password"
                value={keyDraft}
                disabled={saving || clearKey}
                onChange={(e) => setKeyDraft(e.target.value)}
                placeholder={original.serpapi_key_configured ? '留空则不修改' : '在 serpapi.com 申请'}
                autoComplete="off"
              />
              {original.serpapi_key_configured && !clearKey && (
                <button
                  type="button"
                  style={ghostBtn}
                  disabled={saving}
                  onClick={() => {
                    setKeyDraft('');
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
            {blockedByMissingKey && (
              <p style={{ margin: '8px 0 0', fontSize: 12, color: C.errText }}>
                启用 Google Scholar 需先填写 SerpApi key。
              </p>
            )}
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <button
              type="button"
              style={{
                ...primaryBtn,
                opacity: dirty && !saving && !blockedByMissingKey ? 1 : 0.45,
                cursor: dirty && !saving && !blockedByMissingKey ? 'pointer' : 'not-allowed',
              }}
              disabled={!dirty || saving || blockedByMissingKey}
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
