// 设置：左侧供应商表单，右侧系统统计与配置说明。

import React, { useEffect, useMemo, useState } from 'react';



import { configApi, getApiBaseUrl } from '../api/client';

import { useLayoutShell } from '../components/Layout';

import { toast } from '../stores/toastStore';

import {
  CONNECTION_MODE_OPTIONS,
  EMBED_MODEL_PLACEHOLDERS,
  LLM_MODEL_PLACEHOLDERS,
  OPENAI_COMPAT_LLM_IDS,
  type ConnectionMode,
} from '../constants/providers';

import type { PaperStatus, ProviderConfig, SystemStats } from '../types';



const C = {

  bg: '#0f1117',

  panel: '#1a1d27',

  border: '#2d3148',

  text: '#e2e8f0',

  muted: '#94a3b8',

  accent: '#6366f1',

  ok: '#10b981',

  err: '#ef4444',

  warn: '#f59e0b',

  slate: '#64748b',

};



function modelPlaceholder(

  segment: 'llm' | 'embed' | 'rerank',

  provider: string,

): string {

  const p = provider.toLowerCase();

  if (segment === 'rerank')

    return p === 'cohere' ? 'rerank-multilingual-v3.0' : '无需模型';

  if (segment === 'llm') return LLM_MODEL_PLACEHOLDERS[p] ?? '见厂商文档中的 model 名';

  return EMBED_MODEL_PLACEHOLDERS[p] ?? '见厂商文档中的 embedding 模型名';

}



function ProviderEditCard({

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

  /** 用户是否已点进密钥框准备修改（未点进时显示已保存的脱敏占位） */
  const [apiKeyDirty, setApiKeyDirty] = useState(false);

  const [apiKeyInput, setApiKeyInput] = useState('');

  const [model, setModel] = useState(data.model);

  const [baseUrl, setBaseUrl] = useState(data.base_url || '');

  const [connectionMode, setConnectionMode] = useState<ConnectionMode>('official_api');



  useEffect(() => {

    if (!editing) {

      setApiKeyDirty(false);

      setApiKeyInput('');

      return;

    }

    setProvider(data.provider);

    setApiKeyDirty(false);

    setApiKeyInput('');

    setModel(data.model);

    setBaseUrl(data.base_url || '');

    setConnectionMode(

      data.connection_mode === 'custom_gateway' ? 'custom_gateway' : 'official_api',

    );

  }, [editing, data.provider, data.model, data.base_url, data.connection_mode]);



  const phModel = useMemo(() => modelPlaceholder(pk, provider), [pk, provider]);



  const showBase = pk !== 'rerank';



  const saveInner = async () => {

    await onSave({

      provider,

      api_key: apiKeyDirty ? apiKeyInput : '',

      model: pk === 'rerank' && provider.toLowerCase() === 'none' ? '' : model,

      base_url: showBase ? baseUrl : '',

      connection_mode: pk === 'rerank' ? 'official_api' : connectionMode,

    });

  };



  const keyPreviewLabel =

    data.api_key_preview?.trim() ||

    (data.key_configured ? '（当前配置已就绪，可留空 Key）' : '');



  const savedKeyDisplay = data.key_configured

    ? `已保存 · ${keyPreviewLabel}`

    : '';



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

          {showBase ? (

            <div>

              连接方式：

              <span style={{ color: C.text }}>

                {data.connection_mode === 'custom_gateway'

                  ? '自定义网关 / Token 套餐'

                  : '官方 API（按量）'}

              </span>

            </div>

          ) : null}

          {showBase ? (

            <div>

              Base URL：<span style={{ color: C.text }}>{data.base_url || '（未填写，可走供应商默认）'}</span>

            </div>

          ) : null}

          {showBase && data.effective_api_base ? (

            <div style={{ lineHeight: 1.7 }}>

              <span style={{ color: C.muted }}>后端实际请求根地址：</span>

              <span style={{ color: C.accent, wordBreak: 'break-all' }}>{data.effective_api_base}</span>

            </div>

          ) : null}

          <div>

            API Key：

            <span style={{ color: data.key_configured ? C.ok : C.err }}>

              {data.key_configured ? '已配置' : '未配置'}

            </span>

          </div>

          <button

            type="button"

            disabled={testing}

            onClick={() => void onTest()}

            style={{ ...primaryBtnSmall, marginTop: 12 }}

          >

            测试连接

          </button>

        </div>

      ) : (

        <div style={{ marginTop: 14 }}>

          <label style={lab}>供应商</label>

          <select

            style={inp}

            value={provider}

            onChange={(e) => setProvider(e.target.value)}

          >

            {pk === 'llm' || pk === 'embed'

              ? OPENAI_COMPAT_LLM_IDS.map((x) => (

                  <option key={x} value={x}>

                    {x}

                  </option>

                ))

              : ['cohere', 'none', 'local'].map((x) => (

                  <option key={x} value={x}>

                    {x}

                  </option>

                ))}

          </select>

          {(pk === 'llm' || pk === 'embed') ? (

            <>

              <label style={lab}>连接方式</label>

              <select

                style={inp}

                value={connectionMode}

                onChange={(e) => setConnectionMode(e.target.value as ConnectionMode)}

              >

                {CONNECTION_MODE_OPTIONS.map((o) => (

                  <option key={o.value} value={o.value}>

                    {o.label}

                  </option>

                ))}

              </select>

              <p

                style={{

                  fontSize: 12,

                  color: C.muted,

                  marginTop: -4,

                  marginBottom: 12,

                  lineHeight: 1.55,

                }}

              >

                {CONNECTION_MODE_OPTIONS.find((x) => x.value === connectionMode)?.hint}

              </p>

            </>

          ) : null}

          <label style={lab}>

            API Key（已保存时会显示在输入框内，点击后再输入可覆盖；未修改则保留原密钥）

          </label>

          {data.key_configured && !apiKeyDirty ? (

            <input

              type="text"

              readOnly

              aria-label="当前已保存的 API Key（脱敏）"

              style={{ ...inp, cursor: 'text', color: C.text }}

              value={savedKeyDisplay}

              onFocus={() => {

                setApiKeyDirty(true);

                setApiKeyInput('');

              }}

            />

          ) : (

            <input

              type="password"

              style={inp}

              placeholder={

                data.key_configured

                  ? `输入新密钥以替换（留空保存则仍用原密钥）`

                  : 'sk-... 或按供应商要求填写'

              }

              value={apiKeyInput}

              autoComplete="off"

              onChange={(e) => setApiKeyInput(e.target.value)}

            />

          )}

          <label style={lab}>模型名</label>

          <input

            type="text"

            style={inp}

            placeholder={phModel}

            value={model}

            disabled={pk === 'rerank' && provider.toLowerCase() === 'none'}

            onChange={(e) => setModel(e.target.value)}

          />

          {showBase ? (

            <>

              <label style={lab}>Base URL</label>

              <input

                type="text"

                style={inp}

                placeholder={

                  connectionMode === 'custom_gateway'

                    ? 'https://你的网关或 Token 套餐提供的完整根地址（通常以 /v1 结尾）'

                    : provider.toLowerCase() === 'ollama'

                      ? 'Docker：http://host.docker.internal:11434/v1 ｜ 本机：http://127.0.0.1:11434/v1'

                      : provider.toLowerCase() === 'azure_openai'

                        ? 'Azure 资源端点，如 https://YOUR_RESOURCE.openai.azure.com/openai/deployments/…'

                        : '官方 API 模式下多数厂商可留空；Azure / Ollama / 自定义须填写'

                }

                value={baseUrl}

                onChange={(e) => setBaseUrl(e.target.value)}

              />

              {(pk === 'llm' || pk === 'embed') &&

              provider.toLowerCase() === 'ollama' ? (

                <p

                  style={{

                    fontSize: 12,

                    color: C.muted,

                    marginTop: -4,

                    marginBottom: 12,

                    lineHeight: 1.5,

                  }}

                >

                  后端若在 Docker

                  中、Ollama 在本机时，不要用 localhost（会指到容器自身），请用

                  host.docker.internal；保存后再点「测试连接」。

                </p>

              ) : null}

            </>

          ) : null}

          <div style={{ marginTop: 14, display: 'flex', gap: 10 }}>

            <button

              type="button"

              style={primaryBtn}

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



const lab: React.CSSProperties = {

  display: 'block',

  fontSize: 12,

  color: C.muted,

  marginBottom: 6,

};



const inp: React.CSSProperties = {

  width: '100%',

  padding: '10px 12px',

  borderRadius: 8,

  border: `1px solid ${C.border}`,

  background: '#242736',

  color: C.text,

  marginBottom: 12,

  fontSize: 14,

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



const ghostBtn: React.CSSProperties = {

  padding: '6px 12px',

  borderRadius: 8,

  border: `1px solid ${C.border}`,

  background: 'transparent',

  color: C.muted,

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



const STATUS_COLOR: Partial<Record<PaperStatus | string, string>> = {

  pending_review: C.warn,

  vectorized: C.ok,

  rejected: C.err,

};



function badgeStyle(color: string): React.CSSProperties {

  return {

    display: 'inline-block',

    padding: '2px 8px',

    borderRadius: 6,

    fontSize: 11,

    marginRight: 6,

    marginBottom: 4,

    background: `${color}22`,

    border: `1px solid ${color}55`,

    color,

  };

}



export function SettingsPage() {

  const { setRightPanel } = useLayoutShell();

  const [providers, setProviders] = useState<{

    llm: ProviderConfig;

    embed: ProviderConfig;

    rerank: ProviderConfig;

  } | null>(null);

  const [stats, setStats] = useState<SystemStats | null>(null);



  const [edLlm, setEdLlm] = useState(false);

  const [edEmb, setEdEmb] = useState(false);

  const [edRr, setEdRr] = useState(false);

  const [testBusy, setTestBusy] = useState<'llm' | 'embed' | 'rerank' | null>(null);

  const [loading, setLoading] = useState(true);

  const [loadError, setLoadError] = useState<string | null>(null);



  const loadProviders = async () => {

    setLoadError(null);

    try {

      const p = await configApi.getProviders();

      setProviders(p);

    } catch (e: unknown) {

      setProviders(null);

      let msg = '无法连接后端或接口返回错误。';

      if (typeof e === 'object' && e !== null && 'response' in e) {

        const status = (e as { response?: { status?: number } }).response?.status;

        if (status === 404) {

          msg += '（若部署在 Docker/nginx 下，请确认未将 VITE_API_URL 设为 /api，以免请求变成 /api/api/...）';

        } else if (status) {

          msg += ` HTTP ${status}`;

        }

      }

      setLoadError(msg);

    }

  };



  const loadStats = async () => {

    try {

      const s = await configApi.getStats();

      setStats(s);

    } catch {

      setStats(null);

    }

  };



  useEffect(() => {

    setRightPanel(null);

    return () => setRightPanel(null);

  }, [setRightPanel]);



  useEffect(() => {

    let alive = true;

    void (async () => {

      try {

        await loadProviders();

      } finally {

        if (alive) setLoading(false);

      }

    })();

    return () => {

      alive = false;

    };

  }, []);



  useEffect(() => {

    void loadStats();

    const id = window.setInterval(() => void loadStats(), 30_000);

    return () => window.clearInterval(id);

  }, []);



  const runTest = async (key: 'llm' | 'embed' | 'rerank') => {

    setTestBusy(key);

    try {

      const r = await configApi.testProvider(key);

      if (r.success) {

        toast.success(`连接正常，延迟 ${r.latency_ms} ms`);

      } else {

        toast.error(`连接失败：${r.error ?? '未知错误'}`);

      }

    } catch {

      toast.error('连接测试请求失败');

    } finally {

      setTestBusy(null);

    }

  };



  const saveProvider = async (

    pk: 'llm' | 'embed' | 'rerank',

    patch: {

      provider: string;

      api_key: string;

      model: string;

      base_url: string;

      connection_mode: ConnectionMode;

    },

  ) => {

    try {

      await configApi.updateProvider({ provider_type: pk, ...patch });

      toast.success('配置已保存');

      if (pk === 'llm') setEdLlm(false);

      if (pk === 'embed') setEdEmb(false);

      if (pk === 'rerank') setEdRr(false);

      await loadProviders();

    } catch {

      toast.error('保存失败');

    }

  };



  const [docCollapsed, setDocCollapsed] = useState(true);



  return (

    <div

      style={{

        flex: 1,

        minHeight: 0,

        padding: 24,

        paddingBottom: 48,

        maxWidth: 1200,

        margin: '0 auto',

        width: '100%',

        color: C.text,

        background: C.bg,

        boxSizing: 'border-box',

      }}

    >

      <h1 style={{ marginTop: 0, fontSize: 22 }}>设置</h1>

      <p style={{ color: C.muted, fontSize: 14 }}>管理 AI 供应商与查看系统运行情况。</p>

      <p style={{ color: C.muted, fontSize: 12, marginTop: 6 }}>

        API 根地址：{' '}

        <code style={{ color: C.text, fontSize: 12 }}>

          {getApiBaseUrl() || `${typeof window !== 'undefined' ? window.location.origin : ''}（同源 /api）`}

        </code>

      </p>



      <div

        style={{

          display: 'flex',

          flexWrap: 'wrap',

          gap: 24,

          alignItems: 'flex-start',

        }}

      >

        <div style={{ flex: 2, minWidth: 360 }}>

          {loading ? (

            <p style={{ color: C.muted }}>加载配置…</p>

          ) : providers ? (

            <>

              <ProviderEditCard

                title="LLM"

                pk="llm"

                data={providers.llm}

                editing={edLlm}

                onEdit={() => {

                  setEdLlm(true);

                  setEdEmb(false);

                  setEdRr(false);

                }}

                onCancel={() => setEdLlm(false)}

                onSave={(patch) => saveProvider('llm', patch)}

                onTest={() => void runTest('llm')}

                testing={testBusy === 'llm'}

              />

              <ProviderEditCard

                title="Embedding"

                pk="embed"

                data={providers.embed}

                editing={edEmb}

                onEdit={() => {

                  setEdEmb(true);

                  setEdLlm(false);

                  setEdRr(false);

                }}

                onCancel={() => setEdEmb(false)}

                onSave={(patch) => saveProvider('embed', patch)}

                onTest={() => void runTest('embed')}

                testing={testBusy === 'embed'}

              />

              <ProviderEditCard

                title="Rerank"

                pk="rerank"

                data={providers.rerank}

                editing={edRr}

                onEdit={() => {

                  setEdRr(true);

                  setEdLlm(false);

                  setEdEmb(false);

                }}

                onCancel={() => setEdRr(false)}

                onSave={(patch) => saveProvider('rerank', patch)}

                onTest={() => void runTest('rerank')}

                testing={testBusy === 'rerank'}

              />

            </>

          ) : (

            <div>

              <p style={{ color: C.err }}>{loadError ?? '无法加载供应商配置。'}</p>

              <button

                type="button"

                onClick={() => {

                  setLoading(true);

                  void loadProviders().finally(() => setLoading(false));

                }}

                style={{ ...ghostBtnSolid, marginTop: 12 }}

              >

                重试加载

              </button>

            </div>

          )}

        </div>



        <aside style={{ flex: 1, minWidth: 280 }}>

          <div

            style={{

              background: C.panel,

              border: `1px solid ${C.border}`,

              borderRadius: 12,

              padding: 18,

              marginBottom: 16,

            }}

          >

            <h2 style={{ margin: '0 0 12px', fontSize: 16 }}>系统状态</h2>

            {!stats ? (

              <p style={{ color: C.muted, fontSize: 13 }}>加载统计失败</p>

            ) : (

              <>

                <div style={{ marginBottom: 16 }}>

                  <div style={{ fontSize: 13, color: C.muted, marginBottom: 6 }}>文献</div>

                  <div style={{ fontSize: 28, fontWeight: 700 }}>{stats.papers.total}</div>

                  <div style={{ marginTop: 8 }}>

                    {Object.entries(stats.papers.by_status).map(([k, v]) => (

                      <span key={k} style={badgeStyle(STATUS_COLOR[k] ?? C.slate)}>

                        {k}: {v}

                      </span>

                    ))}

                  </div>

                </div>

                <div style={{ marginBottom: 16 }}>

                  <div style={{ fontSize: 13, color: C.muted, marginBottom: 6 }}>任务</div>

                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, fontSize: 13 }}>

                    <span style={badgeStyle(C.slate)}>pending {stats.tasks.pending}</span>

                    <span style={badgeStyle(C.accent)}>running {stats.tasks.running}</span>

                    <span style={badgeStyle(C.ok)}>success {stats.tasks.success}</span>

                    <span style={badgeStyle(C.err)}>failed {stats.tasks.failed}</span>

                  </div>

                  <div style={{ marginTop: 6, fontSize: 12, color: C.muted }}>

                    total {stats.tasks.total}

                  </div>

                </div>

                <div style={{ marginBottom: 16 }}>

                  <div style={{ fontSize: 13, color: C.muted, marginBottom: 6 }}>向量库</div>

                  {stats.vector_store.available ? (

                    <>

                      <div style={{ color: C.ok }}>● 在线</div>

                      <div style={{ fontSize: 12, color: C.muted, marginTop: 4 }}>

                        {stats.vector_store.collection} · {stats.vector_store.points_count} points

                      </div>

                    </>

                  ) : (

                    <div style={{ color: C.err }}>

                      ● 离线

                      <div style={{ fontSize: 12, marginTop: 4 }}>请启动 Qdrant</div>

                    </div>

                  )}

                </div>

                <div>

                  <div style={{ fontSize: 13, color: C.muted, marginBottom: 6 }}>会话</div>

                  <div style={{ fontSize: 22, fontWeight: 600 }}>{stats.conversations.total}</div>

                </div>

              </>

            )}

          </div>



          <div

            style={{

              background: C.panel,

              border: `1px solid ${C.border}`,

              borderRadius: 12,

              padding: 14,

            }}

          >

            <button

              type="button"

              onClick={() => setDocCollapsed((v) => !v)}

              style={{

                width: '100%',

                textAlign: 'left',

                border: 'none',

                background: 'transparent',

                color: C.text,

                cursor: 'pointer',

                fontWeight: 600,

                fontSize: 14,

              }}

            >

              配置说明 {docCollapsed ? '▶' : '▼'}

            </button>

            {!docCollapsed ? (

              <div style={{ marginTop: 10, fontSize: 13, color: C.muted, lineHeight: 1.65 }}>

                <p>

                  也可直接编辑后端 <code style={{ color: C.text }}>backend/.env</code>：

                </p>

                <ul style={{ paddingLeft: 18, margin: '8px 0' }}>

                  <li>

                    LLM_PROVIDER / LLM_CONNECTION_MODE（official_api | custom_gateway）/

                    LLM_API_KEY / LLM_MODEL / LLM_BASE_URL

                  </li>

                  <li>

                    EMBED_PROVIDER / EMBED_CONNECTION_MODE / EMBED_API_KEY / EMBED_MODEL /

                    EMBED_BASE_URL

                  </li>

                  <li>RERANK_PROVIDER / RERANK_API_KEY / RERANK_MODEL</li>

                  <li>QDRANT_URL / QDRANT_COLLECTION</li>

                  <li>DATABASE_URL / STORAGE_BASE_PATH / APP_ENV</li>

                </ul>

                <p style={{ marginBottom: 0 }}>

                  设置页保存会写入 .env 并热重载；直接改文件需手动重启后端。

                </p>

              </div>

            ) : null}

          </div>

        </aside>

      </div>

    </div>

  );

}

