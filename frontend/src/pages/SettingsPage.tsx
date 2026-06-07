// 设置：左侧供应商表单，右侧系统统计与配置说明。
// Ollama Base URL 浏览器端自动探测见 ../utils/detectOllamaUrl.ts，在 ProviderEditCard 中调用。

import React, { useEffect, useState } from 'react';

import { configApi, getApiBaseUrl } from '../api/client';
import { ProviderEditCard } from '../components/ProviderEditCard';
import { LLMPresetsCard } from '../components/LLMPresetsCard';
import { ReadinessPanel } from '../components/ReadinessPanel';
import { RagSettingsCard } from '../components/RagSettingsCard';
import { AgentSettingsCard } from '../components/AgentSettingsCard';
import { MemorySettingsCard } from '../components/MemorySettingsCard';
import { WebSearchSettingsCard } from '../components/WebSearchSettingsCard';
import { LiteratureSearchSettingsCard } from '../components/LiteratureSearchSettingsCard';
import { MultimodalSettingsCard } from '../components/MultimodalSettingsCard';
import { VoiceSettingsCard } from '../components/VoiceSettingsCard';
import { TranslationSettingsCard } from '../components/TranslationSettingsCard';
import { useLayoutShell } from '../components/Layout';
import { toast } from '../stores/toastStore';
import type { ConnectionMode } from '../constants/providers';

import type { PaperStatus, ProviderConfig, SystemStats } from '../types';
import { C } from '../theme/colors';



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

      <ReadinessPanel />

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

              <LLMPresetsCard />

              <RagSettingsCard />

              <AgentSettingsCard />

              <MemorySettingsCard />

              <WebSearchSettingsCard />

              <LiteratureSearchSettingsCard />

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

          <TranslationSettingsCard />

          <MultimodalSettingsCard />

          <VoiceSettingsCard />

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

                      <div style={{ color: C.ok }}>在线</div>

                      <div style={{ fontSize: 12, color: C.muted, marginTop: 4 }}>

                        {stats.vector_store.collection} · {stats.vector_store.points_count} points

                      </div>

                    </>

                  ) : (

                    <div style={{ color: C.err }}>

                      离线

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

              配置说明（{docCollapsed ? '已收起' : '已展开'}）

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

