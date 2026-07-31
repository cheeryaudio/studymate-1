// 对话主界面：消息列表、Markdown、模式切换、流式输入与侧栏联动。
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Volume2, Loader2, Mic, MicOff } from 'lucide-react';

import { ChatConversationHeader } from '../components/ChatConversationHeader';
import { ModelSwitcher } from '../components/ModelSwitcher';
import { ResearchTaskBar } from '../components/ResearchTaskBar';
import { ResumeResearchTasks } from '../components/ResumeResearchTasks';
import { StreamOutput } from '../components/StreamOutput';
import { StudyMateLogo } from '../components/StudyMateLogo';
import { voiceApi } from '../api/client';
import { useChatStore } from '../stores/chatStore';
import { toast } from '../stores/toastStore';
import type {
  AgentEvent,
  AgentMode,
  AgentPlan,
  Conversation,
  PaperCandidateBatch,
  RagMeta,
  SearchResult,
  SkillMatchInfo,
  ToolRouteInfo,
} from '../types';
import { C } from '../theme/colors';
import { renderMarkdown } from '../utils/renderMarkdown';

const ASSISTANT_NAME = 'Allen';

const MODE_META: Record<AgentMode, { label: string; placeholder: string }> = {
  ask: {
    label: 'Ask',
    placeholder: `问点什么，比如：库里有没有 attention 相关的论文？`,
  },
  plan: {
    label: 'Plan',
    placeholder: '说出目标，我先列计划再做',
  },
  agent: {
    label: 'Agent',
    placeholder: '直接说你想做什么，比如：帮我搜 3 篇 RL 论文',
  },
};

// TOOL_LABELS 之前在路由 banner 里展示原始工具名（如 RAG 语义检索 / 入库向量化），属内部诊断信息。
// banner 已移除；如未来要复用，从 backend 拿到的 title 已是面向用户的标签，无需再映射工具名。

function SkillMatchBanner(_: { skill: SkillMatchInfo }) {
  // 之前展示"预设流程 / 技能指引 · skill_name · 步骤拼接"，内部路由信息，不展示给用户。
  return null;
}

function ToolRouteBanner(_: { route: ToolRouteInfo }) {
  // 之前展示"LLM 路由 → 工具名"，属于内部诊断信息，对用户无意义，隐藏。
  return null;
}

function RagMetaBanner({ meta }: { meta: RagMeta }) {
  const warn = meta.hits === 0 || meta.vectorized_papers === 0;
  // 没有警告 + 没有错误时不展示（去掉一切多余内部信息）
  if (!warn && !meta.error) return null;
  return (
    <div
      style={{
        marginBottom: 10,
        padding: '8px 10px',
        borderRadius: 8,
        fontSize: 12,
        lineHeight: 1.5,
        color: warn ? C.warn : C.muted,
        background: warn ? 'rgba(255, 255, 255, 0.06)' : 'rgba(255, 255, 255, 0.04)',
        border: `1px solid ${warn ? 'rgba(255, 255, 255, 0.22)' : 'rgba(255, 255, 255, 0.12)'}`,
      }}
    >
      {meta.hint}
      {meta.error ? <div style={{ marginTop: 4, color: C.err }}>{meta.error}</div> : null}
    </div>
  );
}

// GraphRagPanel 之前展示 GraphRAG 内部信息（实体词命中、投票论文、策略 hybrid…），
// 属于开发调试 UI，对普通用户没意义。已移除。

function sourceCitationLabel(s: SearchResult): string {
  const title = s.title?.trim();
  if (title) return title;
  const filename = s.filename?.trim();
  if (filename) return filename;
  return s.paper_id || '未知文献';
}

function uniqueSourceCitations(sources: SearchResult[]): SearchResult[] {
  const seen = new Set<string>();
  const out: SearchResult[] = [];
  for (const s of sources) {
    const key = s.paper_id || sourceCitationLabel(s);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(s);
  }
  return out;
}

function SourcesBlock({ sources }: { sources: SearchResult[] }) {
  const [showChunks, setShowChunks] = useState(false);
  const navigate = useNavigate();
  const citations = useMemo(() => uniqueSourceCitations(sources), [sources]);
  if (!citations.length) return null;

  // 点击引用片段 → 打开阅读器并高亮该片段（溯源）。用导航 state 传全文，避免 URL 超长。
  const openSource = (s: SearchResult) => {
    if (!s.paper_id) return;
    navigate(`/papers/${encodeURIComponent(s.paper_id)}/read`, {
      state: { citeText: s.text || '', citePage: s.page ?? null },
    });
  };

  return (
    <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>检索来源</div>
      <ol
        style={{
          margin: 0,
          paddingLeft: 20,
          display: 'flex',
          flexDirection: 'column',
          gap: 6,
        }}
      >
        {citations.map((s, i) => (
          <li key={`${s.paper_id}-${i}`} style={{ fontSize: 13, color: C.text, lineHeight: 1.45 }}>
            {sourceCitationLabel(s)}
          </li>
        ))}
      </ol>
      {sources.some((s) => s.text.trim()) ? (
        <button
          type="button"
          onClick={() => setShowChunks((v) => !v)}
          style={{
            marginTop: 10,
            border: 'none',
            background: 'transparent',
            color: C.muted,
            cursor: 'pointer',
            fontSize: 12,
            padding: 0,
          }}
        >
          {showChunks ? '收起引用片段' : '查看引用片段'}
        </button>
      ) : null}
      {showChunks ? (
        <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 12 }}>
          {sources.map((s, i) => {
            const clickable = !!s.paper_id && !!s.text.trim();
            return (
              <div
                key={`${s.paper_id}-chunk-${i}`}
                onClick={clickable ? () => openSource(s) : undefined}
                title={clickable ? '在阅读器中查看并高亮原文' : undefined}
                style={{
                  cursor: clickable ? 'pointer' : 'default',
                  borderLeft: `2px solid ${clickable ? C.border : 'transparent'}`,
                  paddingLeft: 8,
                  borderRadius: 4,
                }}
              >
                <div
                  style={{
                    fontSize: 12,
                    color: C.textSecondary,
                    fontWeight: 600,
                    marginBottom: 4,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                  }}
                >
                  <span>{sourceCitationLabel(s)}</span>
                  {clickable ? (
                    <span style={{ color: C.muted, fontWeight: 400, fontSize: 11 }}>
                      {s.page != null ? `· p.${s.page} 跳转高亮 ↗` : '· 在阅读器查看 ↗'}
                    </span>
                  ) : null}
                </div>
                <div style={{ fontSize: 12, color: C.muted, lineHeight: 1.5 }}>
                  {s.text.slice(0, 200)}
                  {s.text.length > 200 ? '…' : ''}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

function ChatModeSelector({
  mode,
  disabled,
  onChange,
}: {
  mode: AgentMode;
  disabled: boolean;
  onChange: (mode: AgentMode) => void;
}) {
  return (
    <div style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap', alignItems: 'center' }}>
      {(Object.keys(MODE_META) as AgentMode[]).map((m) => (
        <button
          key={m}
          type="button"
          disabled={disabled}
          onClick={() => onChange(m)}
          style={{
            padding: '6px 12px',
            borderRadius: 999,
            border: `1px solid ${mode === m ? C.accent : C.border}`,
            background: mode === m ? C.card : 'transparent',
            color: mode === m ? C.text : C.muted,
            cursor: disabled ? 'not-allowed' : 'pointer',
            fontSize: 13,
            fontWeight: mode === m ? 600 : 400,
          }}
        >
          {MODE_META[m].label}
        </button>
      ))}
    </div>
  );
}

function ToolCallBlock({ events }: { events: AgentEvent[] }) {
  const [expanded, setExpanded] = useState(false);
  if (!events.length) return null;

  // 按工具标题聚合：批量同名工具（如 30 篇下载）合并成一行计数，避免堆叠几百条。
  // tool_call=一次调用，tool_result=一次结果（成功/失败）；进行中 = 调用数 - 结果数。
  const order: string[] = [];
  const agg: Record<string, { calls: number; success: number; failed: number }> = {};
  for (const e of events) {
    const key = e.title || e.event_type;
    if (!agg[key]) {
      agg[key] = { calls: 0, success: 0, failed: 0 };
      order.push(key);
    }
    if (e.event_type === 'tool_result') {
      if (e.status === 'failed') agg[key].failed += 1;
      else agg[key].success += 1;
    } else {
      agg[key].calls += 1;
    }
  }
  const groups = order.map((k) => {
    const a = agg[k];
    const done = a.success + a.failed;
    return {
      title: k,
      total: Math.max(a.calls, done),
      success: a.success,
      failed: a.failed,
      running: Math.max(0, a.calls - done),
    };
  });

  const anyRunning = groups.some((g) => g.running > 0);
  const totalFailed = groups.reduce((n, g) => n + g.failed, 0);
  const last = events[events.length - 1];
  const summary = anyRunning
    ? `正在执行：${last.title || last.event_type}…`
    : `已完成 ${groups.length} 类工具操作${totalFailed ? ` · ${totalFailed} 项未成功` : ''}`;

  const statusColor = (g: { running: number; failed: number }) =>
    g.running > 0 ? C.warn : g.failed > 0 ? C.err : C.ok;

  return (
    <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          width: '100%',
          gap: 8,
          border: 'none',
          background: 'transparent',
          color: C.text,
          cursor: 'pointer',
          fontSize: 12,
          padding: 0,
        }}
      >
        <span>
          {anyRunning ? '⏳ ' : totalFailed ? '⚠ ' : '✓ '}
          {summary}
        </span>
        <span style={{ color: C.muted }}>{expanded ? '收起' : '详情'}</span>
      </button>

      {/* 聚合进度（始终显示，紧凑）：每类工具一行，带计数 */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 8 }}>
        {groups.map((g) => (
          <div
            key={g.title}
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              gap: 8,
              padding: '7px 9px',
              borderRadius: 8,
              border: `1px solid ${C.border}`,
              background: C.card,
              fontSize: 12,
            }}
          >
            <span style={{ color: C.text }}>
              {g.title}
              {g.total > 1 ? <span style={{ color: C.muted }}> ×{g.total}</span> : null}
            </span>
            <span style={{ color: statusColor(g), whiteSpace: 'nowrap' }}>
              {g.running > 0 ? `进行中 ${g.running}` : ''}
              {g.success > 0 ? ` ✓${g.success}` : ''}
              {g.failed > 0 ? ` ✗${g.failed}` : ''}
              {g.running === 0 && g.success === 0 && g.failed === 0 ? '已发起' : ''}
            </span>
          </div>
        ))}
      </div>

      {/* 展开才显示逐条明细（仅最近 12 条，避免再次堆叠） */}
      {expanded ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 8 }}>
          <div style={{ fontSize: 11, color: C.muted }}>
            最近明细{events.length > 12 ? `（共 ${events.length} 条，显示最近 12）` : ''}
          </div>
          {events.slice(-12).map((e) => (
            <div
              key={e.id}
              style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 11 }}
            >
              <span style={{ color: C.muted }}>{e.title || e.event_type}</span>
              <span style={{ color: e.status === 'failed' ? C.err : e.status === 'success' ? C.ok : C.warn }}>
                {e.status}
              </span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function AgentPlanBlock({
  plan,
  busy,
  onConfirm,
}: {
  plan: AgentPlan;
  busy: boolean;
  onConfirm: () => void;
}) {
  const pending = plan.status === 'pending';
  return (
    <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <div style={{ color: C.text, fontWeight: 600, marginBottom: 8 }}>执行计划</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {plan.steps.map((step, idx) => (
          <div key={step.id} style={{ display: 'flex', gap: 8, color: C.muted, fontSize: 13 }}>
            <span style={{ color: step.status === 'completed' ? C.ok : C.placeholder }}>{idx + 1}.</span>
            <div>
              <div style={{ color: C.text }}>
                {step.title}
                {step.requires_confirmation ? <span style={{ color: C.warn }}>（需确认）</span> : null}
              </div>
              {step.detail ? <div style={{ marginTop: 2 }}>{step.detail}</div> : null}
            </div>
          </div>
        ))}
      </div>
      <button
        type="button"
        disabled={busy || !pending}
        onClick={onConfirm}
        style={{
          marginTop: 10,
          width: '100%',
          border: 'none',
          borderRadius: 10,
          padding: '9px 12px',
          background: pending ? C.accentBtn : C.border,
          color: pending ? C.accentBtnText : C.muted,
          cursor: busy || !pending ? 'not-allowed' : 'pointer',
          fontWeight: 600,
        }}
      >
        {pending ? '确认计划并执行安全步骤' : `计划状态：${plan.status}`}
      </button>
    </div>
  );
}

function PaperCandidateBlock({
  batch,
  busy,
  onCancel,
  onConfirm,
}: {
  batch: PaperCandidateBatch;
  busy: boolean;
  onCancel: (paperId: string) => void;
  onConfirm: () => void;
}) {
  const activeCount = batch.candidates.filter((c) => c.status === 'pending').length;
  return (
    <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
      <div style={{ color: C.text, fontWeight: 600, marginBottom: 8 }}>
        候选论文（{activeCount}/{batch.candidates.length} 篇待下载）
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {batch.candidates.map((p) => {
          const cancelled = p.status === 'cancelled';
          const queued = p.status === 'queued';
          return (
            <div
              key={p.paper_id}
              style={{
                padding: 10,
                borderRadius: 10,
                border: `1px solid ${C.border}`,
                background: C.card,
                opacity: cancelled ? 0.55 : 1,
              }}
            >
              <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ color: C.text, fontSize: 13, fontWeight: 600, lineHeight: 1.45 }}>
                    {p.title || '(无标题)'}
                  </div>
                  <div style={{ color: C.muted, fontSize: 12, marginTop: 4 }}>
                    {p.authors.length ? p.authors.slice(0, 4).join(', ') : '作者未知'}
                    {p.authors.length > 4 ? ' 等' : ''}
                  </div>
                  <div style={{ color: C.placeholder, fontSize: 11, marginTop: 4 }}>
                    {[p.source, p.arxiv_id ? `arXiv: ${p.arxiv_id}` : null, p.doi ? `DOI: ${p.doi}` : null]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                  {p.abstract ? (
                    <div style={{ color: C.muted, fontSize: 12, marginTop: 6, lineHeight: 1.45 }}>
                      {p.abstract.slice(0, 180)}
                      {p.abstract.length > 180 ? '…' : ''}
                    </div>
                  ) : null}
                  {p.url ? (
                    <a
                      href={p.url}
                      target="_blank"
                      rel="noreferrer"
                      style={{ display: 'inline-block', color: C.accent, fontSize: 12, marginTop: 6 }}
                    >
                      打开来源
                    </a>
                  ) : null}
                </div>
                <button
                  type="button"
                  disabled={busy || cancelled || queued}
                  onClick={() => onCancel(p.paper_id)}
                  style={{
                    border: `1px solid ${C.border}`,
                    background: 'transparent',
                    color: cancelled ? C.placeholder : queued ? C.ok : C.muted,
                    borderRadius: 8,
                    padding: '6px 8px',
                    cursor: busy || cancelled || queued ? 'not-allowed' : 'pointer',
                    whiteSpace: 'nowrap',
                    fontSize: 12,
                  }}
                >
                  {cancelled ? '已取消' : queued ? '已排队' : '取消下载'}
                </button>
              </div>
            </div>
          );
        })}
      </div>
      <button
        type="button"
        disabled={busy || activeCount === 0 || batch.status !== 'pending'}
        onClick={onConfirm}
        style={{
          marginTop: 10,
          width: '100%',
          border: 'none',
          borderRadius: 10,
          padding: '9px 12px',
          background: activeCount > 0 && batch.status === 'pending' ? C.accentBtn : C.border,
          color: activeCount > 0 && batch.status === 'pending' ? C.accentBtnText : C.muted,
          cursor: busy || activeCount === 0 || batch.status !== 'pending' ? 'not-allowed' : 'pointer',
          fontWeight: 600,
        }}
      >
        {batch.status === 'queued' ? '已确认下载' : `确认下载剩余 ${activeCount} 篇文章`}
      </button>
    </div>
  );
}

// 用户消息正文渲染：从末尾抽出连续的 markdown image syntax 单独渲染为缩略图，
// 文字部分用 pre-wrap 保留原样（不走 markdown，避免用户输入的 **xxx** 被误格式化）。
function UserMessageBody({ content }: { content: string }) {
  // 匹配末尾连续多行的 ![any](url)；url 可以是 /static/uploads/... 或 data:image/...
  const re = /(?:\n!\[[^\]]*\]\(([^)]+)\))+$/m;
  const match = content.match(re);
  let textPart = content;
  const urls: string[] = [];
  if (match) {
    textPart = content.slice(0, match.index).trimEnd();
    const all = match[0].matchAll(/!\[[^\]]*\]\(([^)]+)\)/g);
    for (const m of all) {
      if (m[1]) urls.push(m[1]);
    }
  }
  return (
    <>
      {textPart && (
        <span style={{ whiteSpace: 'pre-wrap' }}>{textPart}</span>
      )}
      {urls.length > 0 && (
        <div
          style={{
            display: 'flex',
            gap: 6,
            flexWrap: 'wrap',
            marginTop: textPart ? 8 : 0,
          }}
        >
          {urls.map((u, i) => (
            <a
              key={i}
              href={u}
              target="_blank"
              rel="noopener noreferrer"
              title="点击查看原图"
            >
              <img
                src={u}
                alt={`附图 ${i + 1}`}
                style={{
                  maxWidth: 220,
                  maxHeight: 220,
                  objectFit: 'cover',
                  borderRadius: 6,
                  border: `1px solid ${C.border}`,
                  cursor: 'zoom-in',
                  display: 'block',
                }}
              />
            </a>
          ))}
        </div>
      )}
    </>
  );
}

/** 麦克风按钮：用浏览器原生 SpeechRecognition（webkit）做实时语音转写，
 *  转写期间 interim + final 持续 push 进 textarea，停止后保留 final。
 *  仅 Chrome / Edge / Chromium 系浏览器支持；Safari/Firefox 隐藏按钮。 */
function MicButton(props: {
  disabled: boolean;
  baseText: string;
  setBaseText: (v: string) => void;
}) {
  const { disabled, baseText, setBaseText } = props;
  const [active, setActive] = useState(false);
  const [supported, setSupported] = useState<boolean | null>(null);
  const recognitionRef = useRef<unknown>(null);
  const baseRef = useRef<string>('');
  const finalSoFarRef = useRef<string>('');

  useEffect(() => {
    const SR =
      (window as unknown as { SpeechRecognition?: unknown; webkitSpeechRecognition?: unknown })
        .SpeechRecognition ||
      (window as unknown as { webkitSpeechRecognition?: unknown }).webkitSpeechRecognition;
    setSupported(!!SR);
  }, []);

  const stop = () => {
    const r = recognitionRef.current as { stop?: () => void } | null;
    r?.stop?.();
  };

  const start = () => {
    const SR =
      (window as unknown as { SpeechRecognition?: new () => unknown; webkitSpeechRecognition?: new () => unknown })
        .SpeechRecognition ||
      (window as unknown as { webkitSpeechRecognition?: new () => unknown }).webkitSpeechRecognition;
    if (!SR) {
      toast.error('当前浏览器不支持语音输入（建议 Chrome / Edge）');
      return;
    }
    baseRef.current = baseText;
    finalSoFarRef.current = '';
    const rec = new SR() as {
      continuous: boolean;
      interimResults: boolean;
      lang: string;
      onresult: (e: unknown) => void;
      onerror: (e: unknown) => void;
      onend: () => void;
      start: () => void;
      stop: () => void;
    };
    rec.continuous = true;
    rec.interimResults = true;
    rec.lang = 'zh-CN';
    rec.onresult = (e: unknown) => {
      const ev = e as { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> };
      let interim = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const r = ev.results[i];
        const t = r[0].transcript;
        if (r.isFinal) {
          finalSoFarRef.current += t;
        } else {
          interim += t;
        }
      }
      const sep = baseRef.current && !/[ \n]$/.test(baseRef.current) ? ' ' : '';
      setBaseText(baseRef.current + sep + finalSoFarRef.current + interim);
    };
    rec.onerror = (e: unknown) => {
      const code = (e as { error?: string }).error || 'unknown';
      if (code === 'not-allowed' || code === 'service-not-allowed') {
        toast.error('麦克风权限被拒绝');
      } else if (code !== 'no-speech' && code !== 'aborted') {
        toast.error(`语音识别错误：${code}`);
      }
      setActive(false);
    };
    rec.onend = () => {
      setActive(false);
      recognitionRef.current = null;
    };
    recognitionRef.current = rec;
    setActive(true);
    rec.start();
  };

  if (supported === false) return null; // 浏览器不支持就不显示
  return (
    <button
      type="button"
      onClick={active ? stop : start}
      disabled={disabled}
      title={active ? '停止录音' : '语音输入'}
      style={{
        padding: '10px 12px',
        borderRadius: 10,
        border: `1px solid ${active ? '#f87171' : C.border}`,
        background: active ? 'rgba(248,113,113,0.18)' : C.card,
        color: active ? '#fca5a5' : C.muted,
        cursor: disabled ? 'not-allowed' : 'pointer',
        minWidth: 44,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        animation: active ? 'mic-pulse 1.2s ease-in-out infinite' : 'none',
      }}
    >
      {active ? <MicOff size={18} /> : <Mic size={18} />}
    </button>
  );
}

/** 助手消息底部的 🔊 按钮：点击 → /api/voice/synthesize → 播放 audio。 */
function TTSButton({ text }: { text: string }) {
  const [loading, setLoading] = useState(false);
  const [urlCache, setUrlCache] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const onClick = async () => {
    if (audioRef.current && !audioRef.current.paused) {
      audioRef.current.pause();
      audioRef.current.currentTime = 0;
      return;
    }
    // 复用已合成的 blob URL（避免重复调 TTS）
    if (urlCache) {
      const a = new Audio(urlCache);
      audioRef.current = a;
      try {
        await a.play();
      } catch {
        toast.error('浏览器拒绝自动播放');
      }
      return;
    }
    setLoading(true);
    try {
      const url = await voiceApi.synthesize(text.slice(0, 4000));
      setUrlCache(url);
      const a = new Audio(url);
      audioRef.current = a;
      a.addEventListener('ended', () => {
        /* 保留 url 缓存供下次复播 */
      });
      await a.play().catch(() => toast.error('浏览器拒绝自动播放'));
    } catch {
      /* 拦截器已提示 */
    } finally {
      setLoading(false);
    }
  };

  return (
    <button
      type="button"
      onClick={() => void onClick()}
      disabled={loading || !text.trim()}
      title="朗读这条回复"
      style={{
        marginTop: 8,
        display: 'inline-flex',
        alignItems: 'center',
        gap: 5,
        padding: '4px 10px',
        borderRadius: 999,
        border: `1px solid ${C.border}`,
        background: 'transparent',
        color: C.muted,
        fontSize: 11.5,
        cursor: loading || !text.trim() ? 'not-allowed' : 'pointer',
        opacity: loading || !text.trim() ? 0.5 : 1,
      }}
    >
      {loading ? (
        <Loader2 size={12} className="spin" style={{ animation: 'spin 1s linear infinite' }} />
      ) : (
        <Volume2 size={12} />
      )}
      {loading ? '合成中…' : '朗读'}
    </button>
  );
}

export function ChatPage() {
  const messages = useChatStore((s) => s.messages);
  const streamingContent = useChatStore((s) => s.streamingContent);
  const streamingSources = useChatStore((s) => s.streamingSources);
  const streamingRagMeta = useChatStore((s) => s.streamingRagMeta);
  const streamingToolRoute = useChatStore((s) => s.streamingToolRoute);
  const streamingSkillMatch = useChatStore((s) => s.streamingSkillMatch);
  const streamingCandidateBatch = useChatStore((s) => s.streamingCandidateBatch);
  const streamingAgentPlan = useChatStore((s) => s.streamingAgentPlan);
  const streamingAgentEvents = useChatStore((s) => s.streamingAgentEvents);
  const streamingThoughts = useChatStore((s) => s.streamingThoughts);
  const isStreaming = useChatStore((s) => s.isStreaming);
  const currentMode = useChatStore((s) => s.currentMode);
  const setMode = useChatStore((s) => s.setMode);
  const takeChatIntent = useChatStore((s) => s.takeChatIntent);
  const sendMessage = useChatStore((s) => s.sendMessage);
  const abortStream = useChatStore((s) => s.abortStream);
  const cancelCandidateDownload = useChatStore((s) => s.cancelCandidateDownload);
  const confirmCandidateDownloads = useChatStore((s) => s.confirmCandidateDownloads);
  const confirmAgentPlan = useChatStore((s) => s.confirmAgentPlan);
  const loadConversations = useChatStore((s) => s.loadConversations);
  const conversations = useChatStore((s) => s.conversations);
  const currentConversationId = useChatStore((s) => s.currentConversationId);
  const [candidateBusyKey, setCandidateBusyKey] = useState<string | null>(null);
  const [planBusyId, setPlanBusyId] = useState<string | null>(null);

  const currentConv = useMemo((): Conversation | null => {
    if (!currentConversationId) return null;
    const row = conversations.find((c) => c.id === currentConversationId);
    if (row) return row;
    const m0 = messages[0];
    const fbTime =
      m0?.conversation_id === currentConversationId ? m0.created_at : '';
    return {
      id: currentConversationId,
      title: '当前会话',
      created_at: fbTime,
      message_count: messages.length,
      updated_at: fbTime,
    };
  }, [conversations, currentConversationId, messages]);

  const [input, setInput] = useState('');
  // 本轮要附给 Allen 的图片：每张是 base64 data URL（data:image/png;base64,...）
  // 发送时连同 message 一起 POST 到 /api/chat/stream，submit 后清空
  const [attachedImages, setAttachedImages] = useState<string[]>([]);

  const bottomRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void loadConversations();
  }, [loadConversations]);

  useEffect(() => {
    const intent = takeChatIntent();
    if (!intent) return;
    setMode(intent.mode);
    setInput(intent.message);
    requestAnimationFrame(() => taRef.current?.focus());
  }, [takeChatIntent, setMode]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, streamingContent, streamingCandidateBatch, streamingAgentPlan, streamingAgentEvents, isStreaming]);

  const onInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value);
    e.target.style.height = 'auto';
    e.target.style.height = `${Math.min(e.target.scrollHeight, 120)}px`;
  };

  // 把 File 转成 base64 data URL；同时校验类型与大小
  const fileToDataUrl = (file: File): Promise<string> =>
    new Promise((resolve, reject) => {
      if (!/^image\/(png|jpeg|jpg|webp|gif)$/i.test(file.type)) {
        reject(new Error(`不支持的图片格式：${file.type || '未知'}`));
        return;
      }
      if (file.size > 5 * 1024 * 1024) {
        reject(new Error(`图片 ${file.name || ''} 超过 5MB（${(file.size / 1024 / 1024).toFixed(1)}MB）`));
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        const r = reader.result;
        if (typeof r !== 'string' || !r.startsWith('data:image/')) {
          reject(new Error('读取图片失败'));
          return;
        }
        resolve(r);
      };
      reader.onerror = () => reject(new Error('读取图片失败'));
      reader.readAsDataURL(file);
    });

  const addImageFiles = async (files: File[]) => {
    if (!files.length) return;
    const remaining = 4 - attachedImages.length;
    if (remaining <= 0) {
      toast.error('最多附 4 张图');
      return;
    }
    const toProcess = files.slice(0, remaining);
    const added: string[] = [];
    for (const f of toProcess) {
      try {
        const url = await fileToDataUrl(f);
        added.push(url);
      } catch (e) {
        toast.error(e instanceof Error ? e.message : '图片处理失败');
      }
    }
    if (added.length) {
      setAttachedImages((prev) => [...prev, ...added]);
    }
  };

  const onAttachClick = () => {
    fileInputRef.current?.click();
  };

  const onFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = ''; // 允许重复选同一文件
    void addImageFiles(files);
  };

  const onPaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const items = Array.from(e.clipboardData?.items ?? []);
    const imgs = items
      .filter((it) => it.kind === 'file' && it.type.startsWith('image/'))
      .map((it) => it.getAsFile())
      .filter((f): f is File => !!f);
    if (imgs.length) {
      e.preventDefault();
      void addImageFiles(imgs);
    }
  };

  const removeAttached = (idx: number) => {
    setAttachedImages((prev) => prev.filter((_, i) => i !== idx));
  };

  const submit = () => {
    const raw = input.trim();
    if (!raw && attachedImages.length === 0) return;

    if (isStreaming) return;
    const t = raw;
    const imgs = attachedImages;
    setInput('');
    setAttachedImages([]);
    if (taRef.current) {
      taRef.current.style.height = 'auto';
    }
    void sendMessage(t, imgs.length ? { images: imgs } : undefined);
  };

  const shortcuts = [
    '帮我下载 3 篇最新 LLM Agent 论文',
    '总结一下我的文献库',
    '帮我设计实验方案',
  ];

  const showEmptyWelcome = messages.length === 0 && !isStreaming;

  const streamBusy = isStreaming;

  const handleStopOrSend = () => {
    if (streamBusy) {
      abortStream();
      return;
    }
    submit();
  };

  const cancelCandidate = async (batchId: string, paperId: string) => {
    const key = `${batchId}:${paperId}`;
    setCandidateBusyKey(key);
    try {
      await cancelCandidateDownload(batchId, paperId);
    } finally {
      setCandidateBusyKey(null);
    }
  };

  const confirmCandidates = async (batchId: string) => {
    const key = `${batchId}:confirm`;
    setCandidateBusyKey(key);
    try {
      await confirmCandidateDownloads(batchId);
    } finally {
      setCandidateBusyKey(null);
    }
  };

  const confirmPlan = async (planId: string) => {
    setPlanBusyId(planId);
    try {
      await confirmAgentPlan(planId);
    } finally {
      setPlanBusyId(null);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <style>{`
        @keyframes sm-blink { 50% { opacity: 0.2; } }
      `}</style>
      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        {currentConversationId && currentConv ? (
          <>
            <ChatConversationHeader title={currentConv.title} createdAtIso={currentConv.created_at} />
            <ResearchTaskBar conversationId={currentConversationId} refreshKey={messages.length} />
          </>
        ) : null}
        <div
          style={{
            flex: 1,
            overflowY: 'auto',
            padding: 24,
            display: 'flex',
            flexDirection: 'column',
            gap: 12,
            minHeight: 0,
          }}
        >
        {showEmptyWelcome ? (
          <div style={{ margin: 'auto', maxWidth: 520, textAlign: 'center' }}>
            <h1 style={{ fontSize: 22, fontWeight: 600, color: C.text, marginBottom: 8 }}>
              你好，我是 {ASSISTANT_NAME}
            </h1>
            <p style={{ color: C.muted, marginBottom: 24 }}>
              告诉我你想完成什么。
            </p>
            <ResumeResearchTasks />
            <div style={{ display: 'grid', gap: 12, gridTemplateColumns: '1fr' }}>
              {shortcuts.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => void sendMessage(s)}
                  style={{
                    padding: 16,
                    borderRadius: 12,
                    border: `1px solid ${C.border}`,
                    background: C.panel,
                    color: C.text,
                    cursor: 'pointer',
                    textAlign: 'left',
                    fontSize: 14,
                  }}
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <>
            {messages.map((m) => (
              <div
                key={m.id}
                style={{
                  alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                  maxWidth: 'min(760px, 94%)',
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 10,
                }}
              >
                {m.role === 'assistant' ? (
                  <StudyMateLogo
                    size={28}
                    title="Allen"
                    style={{ flexShrink: 0, marginTop: 4 }}
                  />
                ) : null}
                <div
                  style={{
                    padding: '12px 14px',
                    borderRadius: 12,
                    background: m.role === 'user' ? C.borderStrong : C.panel,
                    color: C.text,
                    border: m.role === 'user' ? 'none' : `1px solid ${C.border}`,
                    fontSize: 14,
                    lineHeight: 1.55,
                    flex: 1,
                    minWidth: 0,
                  }}
                >
                  {m.role === 'user' ? (
                    <UserMessageBody content={m.content} />
                  ) : (
                    renderMarkdown(m.content)
                  )}
                  {m.role === 'assistant' && m.content && m.content.trim() ? (
                    <TTSButton text={m.content} />
                  ) : null}
                  {m.role === 'assistant' && m.agent_events?.length ? (
                    <ToolCallBlock events={m.agent_events} />
                  ) : null}
                  {m.role === 'assistant' && m.sources?.length ? (
                    <SourcesBlock sources={m.sources} />
                  ) : null}
                  {m.role === 'assistant' && m.agent_plan ? (
                    <AgentPlanBlock
                      plan={m.agent_plan}
                      busy={planBusyId === m.agent_plan.id}
                      onConfirm={() => void confirmPlan(m.agent_plan!.id)}
                    />
                  ) : null}
                  {m.role === 'assistant' && m.candidate_batch ? (
                    <PaperCandidateBlock
                      batch={m.candidate_batch}
                      busy={candidateBusyKey?.startsWith(`${m.candidate_batch.id}:`) ?? false}
                      onCancel={(paperId) => void cancelCandidate(m.candidate_batch!.id, paperId)}
                      onConfirm={() => void confirmCandidates(m.candidate_batch!.id)}
                    />
                  ) : null}
                </div>
              </div>
            ))}
            {isStreaming && (
              <div style={{
                alignSelf: 'flex-start',
                maxWidth: 'min(720px, 92%)',
                display: 'flex',
                alignItems: 'flex-start',
                gap: 10,
              }}>
                <StudyMateLogo size={28} title="Allen" style={{ flexShrink: 0, marginTop: 4 }} />
                <div
                  style={{
                    padding: '12px 14px',
                    borderRadius: 12,
                    background: C.panel,
                    border: `1px solid ${C.border}`,
                    fontSize: 14,
                    lineHeight: 1.55,
                    color: C.text,
                    flex: 1,
                    minWidth: 0,
                  }}
                >
                  {streamingThoughts.length ? (
                    <div
                      style={{
                        marginBottom: 8,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 4,
                      }}
                    >
                      {streamingThoughts.map((t) => (
                        <div
                          key={t.id}
                          style={{
                            fontSize: 12,
                            color: C.muted,
                            fontStyle: 'italic',
                            paddingLeft: 8,
                            borderLeft: `2px solid ${C.border}`,
                          }}
                          title={`step ${t.step}`}
                        >
                          💭 {t.text}
                        </div>
                      ))}
                    </div>
                  ) : null}
                  <StreamOutput
                    boxed={false}
                    content=""
                    streamingContent={streamingContent}
                    isStreaming
                    placeholder=""
                  />
                  {streamingSkillMatch ? (
                    <SkillMatchBanner skill={streamingSkillMatch} />
                  ) : null}
                  {streamingToolRoute ? <ToolRouteBanner route={streamingToolRoute} /> : null}
                  {streamingRagMeta ? <RagMetaBanner meta={streamingRagMeta} /> : null}
                  {streamingAgentEvents.length ? <ToolCallBlock events={streamingAgentEvents} /> : null}
                  {streamingAgentPlan ? (
                    <AgentPlanBlock
                      plan={streamingAgentPlan}
                      busy={planBusyId === streamingAgentPlan.id}
                      onConfirm={() => void confirmPlan(streamingAgentPlan.id)}
                    />
                  ) : null}
                  {streamingSources?.length ? <SourcesBlock sources={streamingSources} /> : null}
                  {streamingCandidateBatch ? (
                    <PaperCandidateBlock
                      batch={streamingCandidateBatch}
                      busy={candidateBusyKey?.startsWith(`${streamingCandidateBatch.id}:`) ?? false}
                      onCancel={(paperId) => void cancelCandidate(streamingCandidateBatch.id, paperId)}
                      onConfirm={() => void confirmCandidates(streamingCandidateBatch.id)}
                    />
                  ) : null}
                </div>
              </div>
            )}
          </>
        )}
        <div ref={bottomRef} />
        </div>
      </div>

      <div
        style={{
          borderTop: `1px solid ${C.border}`,
          padding: 16,
          background: C.panel,
        }}
      >
        <ModelSwitcher disabled={streamBusy} />
        <ChatModeSelector mode={currentMode} disabled={streamBusy} onChange={setMode} />
        {attachedImages.length > 0 && (
          <div
            style={{
              display: 'flex',
              gap: 8,
              flexWrap: 'wrap',
              marginBottom: 8,
              padding: 8,
              border: `1px dashed ${C.border}`,
              borderRadius: 8,
              background: C.card,
            }}
          >
            {attachedImages.map((url, i) => (
              <div
                key={i}
                style={{ position: 'relative', width: 64, height: 64 }}
              >
                <img
                  src={url}
                  alt={`附图 ${i + 1}`}
                  style={{
                    width: 64,
                    height: 64,
                    objectFit: 'cover',
                    borderRadius: 6,
                    border: `1px solid ${C.border}`,
                  }}
                />
                <button
                  type="button"
                  onClick={() => removeAttached(i)}
                  title="移除"
                  style={{
                    position: 'absolute',
                    top: -6,
                    right: -6,
                    width: 18,
                    height: 18,
                    borderRadius: '50%',
                    border: 'none',
                    background: C.err,
                    color: C.white,
                    cursor: 'pointer',
                    fontSize: 11,
                    lineHeight: '18px',
                    padding: 0,
                  }}
                >
                  ×
                </button>
              </div>
            ))}
            <span style={{ alignSelf: 'center', fontSize: 11, color: C.muted }}>
              {attachedImages.length}/4 张
            </span>
          </div>
        )}
        <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end' }}>
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            multiple
            style={{ display: 'none' }}
            onChange={onFileInputChange}
          />
          <button
            type="button"
            onClick={onAttachClick}
            disabled={streamBusy || attachedImages.length >= 4}
            title="附图（也可 Ctrl+V 粘贴）"
            style={{
              padding: '10px 12px',
              borderRadius: 10,
              border: `1px solid ${C.border}`,
              background: C.card,
              color: C.muted,
              cursor: streamBusy || attachedImages.length >= 4 ? 'not-allowed' : 'pointer',
              fontSize: 16,
              minWidth: 44,
            }}
          >
            📎
          </button>
          <MicButton
            disabled={streamBusy}
            baseText={input}
            setBaseText={setInput}
          />
          <textarea
            ref={taRef}
            value={input}
            onChange={onInput}
            onPaste={onPaste}
            disabled={streamBusy}
            placeholder={MODE_META[currentMode].placeholder}
            rows={1}
            style={{
              flex: 1,
              minHeight: 44,
              maxHeight: 120,
              resize: 'none',
              padding: '12px 14px',
              borderRadius: 10,
              border: `1px solid ${C.border}`,
              background: C.card,
              color: C.text,
              fontSize: 14,
              outline: 'none',
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
          />
          <button
            type="button"
            onClick={handleStopOrSend}
            style={{
              padding: '12px 18px',
              borderRadius: 10,
              border: 'none',
              background: streamBusy ? C.err : C.accentBtn,
              color: streamBusy ? C.white : C.accentBtnText,
              cursor: 'pointer',
              fontWeight: 600,
              minWidth: 88,
            }}
          >
            {streamBusy ? '停止' : '发送'}
          </button>
        </div>
      </div>
    </div>
  );
}
