// 设置页：LLM / Embedding / Rerank 供应商编辑卡片（动态字段、Ollama 模型下拉、默认 Base/Model、Ollama Base 自动探测）
import React, { useEffect, useRef, useState } from 'react';

import {
  CONNECTION_MODE_OPTIONS,
  EMBED_MODEL_PLACEHOLDERS,
  LLM_MODEL_PLACEHOLDERS,
  OPENAI_COMPAT_LLM_IDS,
  type ConnectionMode,
} from '../constants/providers';
import type { ProviderConfig } from '../types';
import { detectOllamaUrl } from '../utils/detectOllamaUrl';
import { fetchOllamaModelNames } from '../utils/ollamaTags';
import {
  defaultBaseForLlmEmbed,
  defaultBaseForRerank,
  defaultModelEmbed,
  defaultModelLlm,
  defaultModelRerank,
  fixedRerankModelChoices,
} from '../utils/providerFormDefaults';

const C = {
  panel: '#1a1d27',
  border: '#2d3148',
  text: '#e2e8f0',
  muted: '#94a3b8',
  accent: '#6366f1',
  ok: '#10b981',
};

const RERANK_OPTIONS: { value: string; label: string }[] = [
  { value: 'none', label: '不启用' },
  { value: 'cohere', label: 'Cohere' },
  { value: 'jina', label: 'Jina AI' },
  { value: 'voyageai', label: 'Voyage AI' },
  { value: 'siliconflow', label: '硅基流动' },
  { value: 'ollama', label: 'Ollama（本地）' },
  { value: 'custom', label: '自定义' },
];

const formCssVars: React.CSSProperties = {
  ['--text-secondary' as string]: C.muted,
  ['--text-muted' as string]: '#64748b',
  ['--success' as string]: C.ok,
  ['--warning' as string]: '#f59e0b',
  ['--bg-primary' as string]: '#242736',
  ['--border' as string]: C.border,
  ['--radius' as string]: '8px',
  ['--color-accent' as string]: C.accent,
  ['--text-primary' as string]: C.text,
};

const lbl: React.CSSProperties = {
  display: 'block',
  fontSize: 12,
  color: 'var(--text-secondary)',
  marginBottom: 4,
};

function inpStyle(focused: boolean): React.CSSProperties {
  return {
    width: '100%',
    padding: '8px 10px',
    background: 'var(--bg-primary)',
    border: `1px solid ${focused ? 'var(--color-accent)' : 'var(--border)'}`,
    borderRadius: 'var(--radius)',
    color: 'var(--text-primary)',
    fontSize: 13,
    marginBottom: 12,
    outline: 'none',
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
  padding: '10px 20px',
  borderRadius: 8,
  border: 'none',
  background: C.accent,
  color: '#fff',
  cursor: 'pointer',
  fontWeight: 600,
};

const primaryBtnSmall: React.CSSProperties = {
  padding: '8px 16px',
  borderRadius: 8,
  border: 'none',
  background: C.accent,
  color: '#fff',
  cursor: 'pointer',
  fontSize: 13,
};

const ghostBtnSolid: React.CSSProperties = {
  padding: '10px 20px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.text,
  cursor: 'pointer',
};

function showBaseUrlField(pk: 'llm' | 'embed' | 'rerank', provider: string): boolean {
  const p = provider.toLowerCase();
  if (pk === 'rerank') return p === 'siliconflow' || p === 'ollama' || p === 'custom';
  return true;
}

function showApiKeyField(pk: 'llm' | 'embed' | 'rerank', provider: string): boolean {
  const p = provider.toLowerCase();
  if (pk === 'llm' || pk === 'embed') return p !== 'ollama';
  if (p === 'none' || p === 'ollama' || p === 'local') return false;
  return true;
}

function showModelField(pk: 'llm' | 'embed' | 'rerank', provider: string): boolean {
  if (pk === 'rerank' && provider.toLowerCase() === 'none') return false;
  return true;
}

function modelPlaceholderText(pk: 'llm' | 'embed' | 'rerank', provider: string): string {
  const p = provider.toLowerCase();
  if (pk === 'rerank') {
    if (p === 'none') return 'none';
    return defaultModelRerank(p) || '模型标识';
  }
  if (pk === 'llm') return LLM_MODEL_PLACEHOLDERS[p] ?? '见厂商文档';
  return EMBED_MODEL_PLACEHOLDERS[p] ?? '见厂商文档';
}

export function ProviderEditCard({
  title,
  pk,
  data,
  editing,
  onEdit,
  onCancel,
  onSave,
  onTest,
  testing,
}: {
  title: string;
  pk: 'llm' | 'embed' | 'rerank';
  data: ProviderConfig;
  editing: boolean;
  onEdit: () => void;
  onCancel: () => void;
  onSave: (patch: {
    provider: string;
    api_key: string;
    model: string;
    base_url: string;
    connection_mode: ConnectionMode;
  }) => Promise<void>;
  onTest: () => void;
  testing: boolean;
}) {
  const [provider, setProvider] = useState(data.provider);
  const [apiKeyDirty, setApiKeyDirty] = useState(false);
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [model, setModel] = useState(data.model);
  const [baseUrl, setBaseUrl] = useState(data.base_url || '');
  const [connectionMode, setConnectionMode] = useState<ConnectionMode>('official_api');

  const [focusKey, setFocusKey] = useState<string | null>(null);

  const [ollamaModels, setOllamaModels] = useState<string[]>([]);
  const [ollamaLoading, setOllamaLoading] = useState(false);
  const [ollamaTagsError, setOllamaTagsError] = useState(false);
  const [ollamaProbing, setOllamaProbing] = useState(false);
  type OllamaBaseHint = 'hidden' | 'probing' | 'success' | 'fail';
  const [ollamaBaseHint, setOllamaBaseHint] = useState<OllamaBaseHint>('hidden');

  const skipDebounceOnceRef = useRef(false);
  const probeAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setProvider(data.provider);
    setModel(data.model);
    setBaseUrl(data.base_url || '');
    setConnectionMode(data.connection_mode === 'custom_gateway' ? 'custom_gateway' : 'official_api');
    setApiKeyDirty(false);
    setApiKeyInput('');
    if (!editing) {
      probeAbortRef.current?.abort();
      probeAbortRef.current = null;
      setOllamaProbing(false);
      setOllamaBaseHint('hidden');
      setOllamaModels([]);
      setOllamaTagsError(false);
      setOllamaLoading(false);
      return;
    }
    const fromDataOllama =
      data.provider.toLowerCase() === 'ollama' &&
      (pk === 'llm' || pk === 'embed' || pk === 'rerank');
    if (fromDataOllama) {
      skipDebounceOnceRef.current = true;
    }
    setOllamaProbing(false);
    setOllamaBaseHint('hidden');
    setOllamaModels([]);
    setOllamaTagsError(false);
    setOllamaLoading(false);
  }, [editing, data.provider, data.model, data.base_url, data.connection_mode, pk]);

  const pv = provider.toLowerCase();
  const needOllamaTags =
    editing &&
    (((pk === 'llm' || pk === 'embed') && pv === 'ollama') || (pk === 'rerank' && pv === 'ollama'));

  const ollamaTagsDefaultModel = pk === 'llm' || pk === 'rerank' ? 'llama3' : 'nomic-embed-text';

  useEffect(() => {
    if (!needOllamaTags) {
      setOllamaModels([]);
      setOllamaLoading(false);
      setOllamaTagsError(false);
      return;
    }
    if (ollamaProbing) {
      return;
    }
    const delay = skipDebounceOnceRef.current ? 0 : 800;
    if (skipDebounceOnceRef.current) {
      skipDebounceOnceRef.current = false;
    }
    const tid = window.setTimeout(() => {
      setOllamaLoading(true);
      setOllamaTagsError(false);
      const apiBase =
        pk === 'rerank' && !baseUrl.trim()
          ? 'http://localhost:11434/v1'
          : baseUrl.trim() || 'http://localhost:11434/v1';
      void fetchOllamaModelNames(apiBase)
        .then((names) => {
          setOllamaLoading(false);
          if (names.length === 0) {
            setOllamaTagsError(true);
            setOllamaModels([]);
            setModel((prev) => prev || ollamaTagsDefaultModel);
            return;
          }
          setOllamaModels(names);
          setOllamaTagsError(false);
          setModel((prev) => (names.includes(prev) ? prev : names[0]));
        })
        .catch(() => {
          setOllamaTagsError(true);
          setOllamaLoading(false);
          setOllamaModels([]);
          setModel((prev) => prev || ollamaTagsDefaultModel);
        });
    }, delay);
    return () => window.clearTimeout(tid);
  }, [editing, pk, needOllamaTags, baseUrl, ollamaTagsDefaultModel, ollamaProbing]);

  const handleProviderSelect = (nextRaw: string) => {
    const n = nextRaw.toLowerCase();
    const isOllama = n === 'ollama' && (pk === 'llm' || pk === 'embed' || pk === 'rerank');

    setProvider(nextRaw);
    setApiKeyDirty(false);
    setApiKeyInput('');

    if (!isOllama) {
      probeAbortRef.current?.abort();
      probeAbortRef.current = null;
      setOllamaProbing(false);
      setOllamaBaseHint('hidden');
      if (pk === 'rerank') {
        setBaseUrl(defaultBaseForRerank(n));
        setModel(defaultModelRerank(n));
        return;
      }
      setBaseUrl(defaultBaseForLlmEmbed(n));
      if (pk === 'llm') {
        const dm = defaultModelLlm(n);
        setModel(dm || LLM_MODEL_PLACEHOLDERS[n] || '');
      } else {
        const dm = defaultModelEmbed(n);
        setModel(dm || EMBED_MODEL_PLACEHOLDERS[n] || '');
      }
      return;
    }

    probeAbortRef.current?.abort();
    const ac = new AbortController();
    probeAbortRef.current = ac;
    setOllamaProbing(true);
    setOllamaBaseHint('probing');
    setBaseUrl('');
    setOllamaModels([]);
    setOllamaTagsError(false);
    setOllamaLoading(false);
    if (pk === 'rerank') {
      setModel(defaultModelRerank('ollama'));
    } else if (pk === 'llm') {
      setModel(defaultModelLlm('ollama') || LLM_MODEL_PLACEHOLDERS['ollama'] || 'llama3');
    } else {
      setModel(defaultModelEmbed('ollama') || EMBED_MODEL_PLACEHOLDERS['ollama'] || 'nomic-embed-text');
    }
    if (pk === 'llm' || pk === 'embed') {
      setConnectionMode('official_api');
    }

    void (async () => {
      try {
        const { url, detected } = await detectOllamaUrl(11434, { signal: ac.signal });
        if (ac.signal.aborted) return;
        setBaseUrl(url);
        setOllamaBaseHint(detected ? 'success' : 'fail');
        skipDebounceOnceRef.current = true;
      } catch {
        if (ac.signal.aborted) return;
        setBaseUrl('http://localhost:11434/v1');
        setOllamaBaseHint('fail');
        skipDebounceOnceRef.current = true;
      } finally {
        if (!ac.signal.aborted) {
          setOllamaProbing(false);
        }
      }
    })();
  };

  const phModel = modelPlaceholderText(pk, provider);

  const saveInner = async () => {
    await onSave({
      provider,
      api_key: apiKeyDirty ? apiKeyInput : '',
      model: pk === 'rerank' && pv === 'none' ? '' : model,
      base_url: showBaseUrlField(pk, provider) ? baseUrl : '',
      connection_mode: pk === 'rerank' ? 'official_api' : connectionMode,
    });
  };

  const keyPreviewLabel =
    data.api_key_preview?.trim() || (data.key_configured ? '（当前配置已就绪，可留空 Key）' : '');
  const savedKeyDisplay = data.key_configured ? `已保存 · ${keyPreviewLabel}` : '';

  const showBase = showBaseUrlField(pk, provider);
  const showKey = showApiKeyField(pk, provider);
  const showModel = showModelField(pk, provider);
  const effectivePv = (editing ? provider : data.provider).toLowerCase();
  const rerankNone = pk === 'rerank' && effectivePv === 'none';
  const rerankFixedChoices = pk === 'rerank' ? fixedRerankModelChoices(pv) : null;
  const rerankSelectOptions =
    rerankFixedChoices && model
      ? [...new Set([...rerankFixedChoices, model])]
      : rerankFixedChoices;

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
        <h2 style={{ margin: 0, fontSize: 16, color: C.text }}>{title}</h2>
        {!editing ? (
          <button type="button" onClick={onEdit} style={ghostBtn}>
            修改配置
          </button>
        ) : null}
      </div>

      {!editing ? (
        <div style={{ marginTop: 12, fontSize: 13, color: C.muted, lineHeight: 1.8 }}>
          <div>
            供应商：<span style={{ color: C.text }}>{data.provider}</span>
          </div>
          <div>
            模型：<span style={{ color: C.text }}>{data.model}</span>
          </div>
          {pk !== 'rerank' ? (
            <div>
              连接方式：
              <span style={{ color: C.text }}>
                {data.connection_mode === 'custom_gateway' ? '自定义网关 / Token 套餐' : '官方 API（按量）'}
              </span>
            </div>
          ) : null}
          {pk !== 'rerank' || data.base_url ? (
            <div>
              Base URL：<span style={{ color: C.text }}>{data.base_url || '（未填写）'}</span>
            </div>
          ) : null}
          {pk !== 'rerank' && data.effective_api_base ? (
            <div style={{ lineHeight: 1.7 }}>
              <span style={{ color: C.muted }}>后端实际请求根地址：</span>
              <span style={{ color: C.accent, wordBreak: 'break-all' }}>{data.effective_api_base}</span>
            </div>
          ) : null}
          <div>
            API Key：
            <span style={{ color: data.key_configured ? C.ok : '#ef4444' }}>
              {data.key_configured ? '已配置' : '未配置'}
            </span>
          </div>
          <button
            type="button"
            disabled={testing || (pk === 'rerank' && data.provider.toLowerCase() === 'none')}
            onClick={() => void onTest()}
            style={{ ...primaryBtnSmall, marginTop: 12 }}
          >
            测试连接
          </button>
        </div>
      ) : (
        <div style={{ marginTop: 14, ...formCssVars }}>
          <label style={lbl}>供应商</label>
          <select
            style={inpStyle(focusKey === 'provider')}
            value={provider}
            onFocus={() => setFocusKey('provider')}
            onBlur={() => setFocusKey(null)}
            onChange={(e) => handleProviderSelect(e.target.value)}
          >
            {pk === 'llm' || pk === 'embed'
              ? OPENAI_COMPAT_LLM_IDS.map((x) => (
                  <option key={x} value={x}>
                    {x}
                  </option>
                ))
              : (
                  <>
                    {RERANK_OPTIONS.map((x) => (
                      <option key={x.value} value={x.value}>
                        {x.label}
                      </option>
                    ))}
                    {provider === 'local' ? (
                      <option value="local">local（兼容旧配置）</option>
                    ) : null}
                  </>
                )}
          </select>

          {rerankNone ? (
            <p style={{ fontSize: 13, color: 'var(--text-secondary)', marginBottom: 12 }}>
              不启用重排序：无需填写 Base URL、API Key 与模型。保存即可。
            </p>
          ) : null}

          {showBase && !rerankNone ? (
            <>
              <label style={lbl}>Base URL</label>
              <input
                type="text"
                style={inpStyle(focusKey === 'base')}
                onFocus={() => setFocusKey('base')}
                onBlur={() => setFocusKey(null)}
                disabled={needOllamaTags && ollamaProbing}
                placeholder={
                  needOllamaTags && ollamaProbing
                    ? '正在检测可用地址...'
                    : connectionMode === 'custom_gateway'
                      ? 'https://网关或 Token 套餐完整根地址（通常以 /v1 结尾）'
                      : pv === 'ollama'
                        ? pk === 'rerank'
                          ? '本机：http://localhost:11434/v1 ｜ Docker：http://host.docker.internal:11434/v1'
                          : '本机：http://localhost:11434/v1 ｜ Docker 访问宿主机：http://host.docker.internal:11434/v1'
                        : pv === 'azure_openai'
                          ? 'Azure 资源端点…'
                          : '官方 API 模式下多数厂商可填默认根；也可留空走后端预设'
                }
                value={baseUrl}
                onChange={(e) => {
                  setOllamaBaseHint('hidden');
                  setBaseUrl(e.target.value);
                }}
              />
              {pv === 'ollama' && ollamaBaseHint !== 'hidden' ? (
                <p
                  style={{
                    fontSize: 12,
                    marginTop: -8,
                    marginBottom: 8,
                    lineHeight: 1.5,
                    color:
                      ollamaBaseHint === 'probing'
                        ? 'var(--text-muted)'
                        : ollamaBaseHint === 'success'
                          ? 'var(--success)'
                          : 'var(--warning)',
                  }}
                >
                  {ollamaBaseHint === 'probing'
                    ? '正在检测...'
                    : ollamaBaseHint === 'success'
                      ? '已自动检测到可用地址'
                      : '未检测到，请手动确认地址'}
                </p>
              ) : null}
              {(pk === 'llm' || pk === 'embed' || pk === 'rerank') && pv === 'ollama' ? (
                <p style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: -4, marginBottom: 12, lineHeight: 1.5 }}>
                  修改 Base URL 后，模型列表会在 800ms 后自动从 <code style={{ color: C.text }}>/api/tags</code> 刷新。
                </p>
              ) : null}
            </>
          ) : null}

          {showKey && !rerankNone ? (
            <>
              <label style={lbl}>API Key（已保存时可留空；点击脱敏框后再输入可覆盖）</label>
              {data.key_configured && !apiKeyDirty ? (
                <input
                  type="text"
                  readOnly
                  aria-label="当前已保存的 API Key（脱敏）"
                  style={{ ...inpStyle(focusKey === 'keyro'), cursor: 'text' }}
                  onFocus={() => {
                    setFocusKey('keyro');
                    setApiKeyDirty(true);
                    setApiKeyInput('');
                  }}
                  onBlur={() => setFocusKey(null)}
                  value={savedKeyDisplay}
                />
              ) : (
                <input
                  type="password"
                  style={inpStyle(focusKey === 'key')}
                  onFocus={() => setFocusKey('key')}
                  onBlur={() => setFocusKey(null)}
                  placeholder={
                    data.key_configured ? '输入新密钥以替换（留空则保留原密钥）' : 'sk-... 或按供应商要求填写'
                  }
                  value={apiKeyInput}
                  autoComplete="off"
                  onChange={(e) => setApiKeyInput(e.target.value)}
                />
              )}
            </>
          ) : null}

          {showModel && !rerankNone ? (
            <>
              <label style={lbl}>模型名</label>
              {rerankSelectOptions ? (
                <select
                  style={inpStyle(focusKey === 'model')}
                  onFocus={() => setFocusKey('model')}
                  onBlur={() => setFocusKey(null)}
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                >
                  {rerankSelectOptions.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              ) : needOllamaTags && !ollamaTagsError ? (
                <>
                  <select
                    style={inpStyle(focusKey === 'model')}
                    onFocus={() => setFocusKey('model')}
                    onBlur={() => setFocusKey(null)}
                    disabled={ollamaLoading || ollamaProbing}
                    value={ollamaLoading ? '__loading__' : model}
                    onChange={(e) => setModel(e.target.value)}
                  >
                    {ollamaLoading ? (
                      <option value="__loading__">加载中…</option>
                    ) : (
                      ollamaModels.map((name) => (
                        <option key={name} value={name}>
                          {name}
                        </option>
                      ))
                    )}
                  </select>
                  {ollamaLoading ? (
                    <p style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: -8, marginBottom: 12 }}>
                      正在从 Ollama 拉取模型列表…
                    </p>
                  ) : null}
                </>
              ) : needOllamaTags && ollamaTagsError ? (
                <>
                  <p style={{ fontSize: 12, color: '#f59e0b', marginBottom: 6 }}>
                    无法获取模型列表，请手动输入（需使用支持 rerank 的模型；并确认 Base URL 与浏览器可访问该主机）。
                  </p>
                  <input
                    type="text"
                    style={inpStyle(focusKey === 'model')}
                    onFocus={() => setFocusKey('model')}
                    onBlur={() => setFocusKey(null)}
                    disabled={ollamaProbing}
                    placeholder={phModel}
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                  />
                </>
              ) : (
                <input
                  type="text"
                  style={inpStyle(focusKey === 'model')}
                  onFocus={() => setFocusKey('model')}
                  onBlur={() => setFocusKey(null)}
                  disabled={needOllamaTags && ollamaProbing}
                  placeholder={phModel}
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                />
              )}
            </>
          ) : null}

          {pk === 'llm' || pk === 'embed' ? (
            <>
              <label style={lbl}>连接方式</label>
              <select
                style={inpStyle(focusKey === 'conn')}
                value={connectionMode}
                onFocus={() => setFocusKey('conn')}
                onBlur={() => setFocusKey(null)}
                onChange={(e) => setConnectionMode(e.target.value as ConnectionMode)}
              >
                {CONNECTION_MODE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
              <p style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: -4, marginBottom: 12, lineHeight: 1.55 }}>
                {CONNECTION_MODE_OPTIONS.find((x) => x.value === connectionMode)?.hint}
              </p>
            </>
          ) : null}

          <div style={{ marginTop: 14, display: 'flex', gap: 10 }}>
            <button
              type="button"
              style={primaryBtn}
              disabled={needOllamaTags && ollamaProbing}
              onClick={() => void saveInner().catch(() => {})}
            >
              保存
            </button>
            <button type="button" style={ghostBtnSolid} onClick={onCancel}>
              取消
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
