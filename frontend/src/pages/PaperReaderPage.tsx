import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { getPaperPdfUrl, papersApi, translateApi } from '../api/client';
import { PdfJsViewer } from '../components/PdfJsViewer';
import { useChatStore } from '../stores/chatStore';
import { toast } from '../stores/toastStore';
import {
  READER_QUICK_PROMPTS,
  paperChatPrompt,
  readerSelectionChatPrompt,
} from '../utils/paperChatPrompts';
import type {
  Paper,
  PaperStatus,
  PaperTranslation,
  Task,
  TranslateMode,
  TranslateSelectionResult,
} from '../types';

import { C } from '../theme/colors';

const SCALE_STEPS = [0.85, 1, 1.15, 1.35, 1.6, 1.9, 2.2];

const PAPER_STATUS_LABEL: Record<PaperStatus, string> = {
  found: '已发现',
  downloading: '下载中',
  downloaded: '已下载',
  analyzing: '分析中',
  pending_review: '待确认',
  rejected: '已拒绝',
  preprocessing: '预处理中',
  pending_vectorize: '待向量化',
  vectorized: '已向量化',
};

const TASK_TYPE_LABEL: Record<Task['task_type'], string> = {
  search: '外网检索',
  download: 'PDF 下载',
  analyze: '相关性分析',
  preprocess: '预处理',
  vectorize: '向量化',
  graph: '知识图谱',
};

type SelectionState = {
  text: string;
  x: number;
  y: number;
};

export function PaperReaderPage() {
  const { paperId = '' } = useParams();
  const navigate = useNavigate();
  const setChatIntent = useChatStore((s) => s.setChatIntent);
  const contentRef = useRef<HTMLDivElement | null>(null);

  const [paper, setPaper] = useState<Paper | null>(null);
  const [paperTasks, setPaperTasks] = useState<Task[]>([]);
  const [translation, setTranslation] = useState<PaperTranslation | null>(null);
  const [selection, setSelection] = useState<SelectionState | null>(null);
  const [selectionResult, setSelectionResult] = useState<TranslateSelectionResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [pdfPhase, setPdfPhase] = useState<'loading' | 'ready' | 'error'>('loading');
  const [selectionBusy, setSelectionBusy] = useState(false);
  const [fullBusy, setFullBusy] = useState<TranslateMode | null>(null);
  const [scale, setScale] = useState(1.35);

  const hasPdf = !!(paper?.local_path && String(paper.local_path).trim());
  const pdfUrl = paperId && hasPdf ? getPaperPdfUrl(paperId) : '';

  const load = useCallback(async () => {
    if (!paperId) return;
    setLoading(true);
    setPaper(null);
    setTranslation(null);
    setPaperTasks([]);
    try {
      const p = await papersApi.getPaper(paperId);
      setPaper(p);
      const [trRes, tasksRes] = await Promise.allSettled([
        papersApi.getPaperTranslation(paperId),
        papersApi.getPaperTasks(paperId, 8),
      ]);
      if (trRes.status === 'fulfilled') setTranslation(trRes.value);
      if (tasksRes.status === 'fulfilled') setPaperTasks(tasksRes.value);
    } catch {
      /* axios 拦截器已提示 */
    } finally {
      setLoading(false);
    }
  }, [paperId]);

  useEffect(() => {
    void load();
  }, [load]);

  const captureSelection = () => {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || !contentRef.current) {
      setSelection(null);
      return;
    }
    const text = sel.toString().trim();
    if (!text) {
      setSelection(null);
      return;
    }
    const anchor = sel.anchorNode;
    if (anchor && !contentRef.current.contains(anchor)) {
      setSelection(null);
      return;
    }
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    setSelection({
      text,
      x: Math.min(rect.left + rect.width / 2, window.innerWidth - 180),
      y: Math.max(rect.top - 44, 12),
    });
  };

  const goChat = (message: string, mode: 'ask' | 'agent' | 'plan' = 'ask') => {
    setChatIntent(message, mode);
    navigate('/chat');
  };

  const askAgentAboutSelection = () => {
    if (!selection?.text || !paper) return;
    const { message, mode } = readerSelectionChatPrompt(paper, selection.text);
    setSelection(null);
    window.getSelection()?.removeAllRanges();
    goChat(message, mode);
  };

  const translateSelection = async () => {
    if (!selection?.text) return;
    setSelectionBusy(true);
    try {
      const res = await translateApi.translateSelection({
        text: selection.text,
        mode: 'free',
      });
      setSelectionResult(res);
      setSelection(null);
      window.getSelection()?.removeAllRanges();
      toast.success('选中文本已翻译');
    } catch {
      /* axios 拦截器已提示 */
    } finally {
      setSelectionBusy(false);
    }
  };

  const translateFull = async (mode: TranslateMode) => {
    if (!paperId || fullBusy) return;
    setFullBusy(mode);
    try {
      const res = await translateApi.translateFullText({
        paper_id: paperId,
        mode,
        force: mode === 'llm',
      });
      setTranslation(res);
      toast.success(mode === 'llm' ? '高级全文翻译已保存' : '免费全文翻译已保存');
    } catch {
      /* axios 拦截器已提示 */
    } finally {
      setFullBusy(null);
    }
  };

  const zoomOut = () => {
    const i = SCALE_STEPS.findIndex((s) => s >= scale - 0.01);
    const idx = i <= 0 ? 0 : i - 1;
    setScale(SCALE_STEPS[idx] ?? SCALE_STEPS[0]);
  };

  const zoomIn = () => {
    const i = SCALE_STEPS.findIndex((s) => s > scale + 0.01);
    setScale(SCALE_STEPS[i === -1 ? SCALE_STEPS.length - 1 : i] ?? SCALE_STEPS[SCALE_STEPS.length - 1]);
  };

  const title = paper?.title || '文献阅读';

  return (
    <div style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column', background: C.bg }}>
      <header
        style={{
          padding: '16px 20px',
          borderBottom: `1px solid ${C.border}`,
          display: 'flex',
          gap: 12,
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
        }}
      >
        <div style={{ minWidth: 0 }}>
          <button type="button" onClick={() => navigate(-1)} style={ghostBtn(C.muted)}>
            返回
          </button>
          <h1 style={{ margin: '8px 0 4px', color: C.text, fontSize: 18, lineHeight: 1.35 }}>
            {title}
          </h1>
          <div style={{ color: C.muted, fontSize: 12 }}>
            {loading
              ? '加载文献信息…'
              : hasPdf
                ? `PDF 原文 · 缩放 ${Math.round(scale * 100)}% · 划词可翻译或向 Agent 提问`
                : '尚未下载 PDF，请先在文献库下载'}
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexShrink: 0 }}>
          {hasPdf && pdfPhase === 'ready' ? (
            <>
              <button type="button" onClick={zoomOut} style={ghostBtn(C.muted)} title="缩小">
                −
              </button>
              <span style={{ color: C.muted, fontSize: 12, minWidth: 40, textAlign: 'center' }}>
                {Math.round(scale * 100)}%
              </span>
              <button type="button" onClick={zoomIn} style={ghostBtn(C.muted)} title="放大">
                +
              </button>
            </>
          ) : null}
          <button type="button" onClick={() => void load()} style={ghostBtn(C.text)}>
            刷新
          </button>
        </div>
      </header>

      <div style={{ flex: 1, minHeight: 0, display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 360px' }}>
        <main style={{ minHeight: 0, overflow: 'hidden', display: 'flex', flexDirection: 'column' }}>
          {loading ? (
            <div style={{ padding: 20, color: C.muted }}>加载中…</div>
          ) : loading ? (
            <div style={{ padding: 24, color: C.muted, textAlign: 'center' }}>加载文献信息…</div>
          ) : !paper ? (
            <div style={{ padding: 24, color: C.err, textAlign: 'center' }}>
              无法加载文献信息，请返回文献库重试。
            </div>
          ) : !hasPdf ? (
            <div style={{ padding: 24, color: C.err, textAlign: 'center' }}>
              该文献尚未下载 PDF，无法阅读原文。请返回文献库点击「下载 PDF」后再进入阅读。
            </div>
          ) : (
            <PdfJsViewer
              url={pdfUrl}
              scale={scale}
              contentRef={contentRef}
              onPhaseChange={setPdfPhase}
              onMouseUp={captureSelection}
              style={{ flex: 1, minHeight: 0 }}
            />
          )}
        </main>

        <aside
          style={{
            borderLeft: `1px solid ${C.border}`,
            background: C.panel,
            padding: 16,
            overflowY: 'auto',
            color: C.text,
          }}
        >
          {paper ? (
            <section style={sideCard()}>
              <h2 style={sideTitle()}>文献信息</h2>
              <div style={{ fontSize: 12, color: C.muted, lineHeight: 1.6, display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div>
                  <span style={{ color: C.text }}>状态：</span>
                  {PAPER_STATUS_LABEL[paper.status] ?? paper.status}
                </div>
                {paper.authors.length > 0 ? (
                  <div>
                    <span style={{ color: C.text }}>作者：</span>
                    {paper.authors.slice(0, 6).join('；')}
                  </div>
                ) : null}
                {paper.doi ? (
                  <div>
                    <span style={{ color: C.text }}>DOI：</span>
                    {paper.doi}
                  </div>
                ) : null}
                {paper.arxiv_id ? (
                  <div>
                    <span style={{ color: C.text }}>arXiv：</span>
                    {paper.arxiv_id}
                  </div>
                ) : null}
                {paper.relevance_score != null ? (
                  <div>
                    <span style={{ color: C.text }}>相关度：</span>
                    {paper.relevance_score.toFixed(2)}
                  </div>
                ) : null}
              </div>
              {paper.abstract ? (
                <p style={{ margin: '10px 0 0', fontSize: 12, color: C.muted, lineHeight: 1.55, maxHeight: 120, overflowY: 'auto' }}>
                  {paper.abstract}
                </p>
              ) : null}
              {paper.analysis_summary ? (
                <div style={{ marginTop: 10 }}>
                  <div style={smallLabel()}>分析摘要</div>
                  <p style={{ margin: '6px 0 0', fontSize: 12, color: C.text, lineHeight: 1.55, maxHeight: 140, overflowY: 'auto' }}>
                    {paper.analysis_summary}
                  </p>
                </div>
              ) : null}
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 12 }}>
                <button
                  type="button"
                  onClick={() => {
                    const { message, mode } = paperChatPrompt(paper);
                    goChat(message, mode);
                  }}
                  style={primarySmallBtn()}
                >
                  在对话中继续
                </button>
                <Link to="/papers" style={linkBtn()}>
                  文献库
                </Link>
                {paper.status === 'vectorized' ? (
                  <Link to="/graph" style={linkBtn()}>
                    知识图谱
                  </Link>
                ) : null}
                {paper.url ? (
                  <a href={paper.url} target="_blank" rel="noreferrer" style={linkBtn()}>
                    原文链接
                  </a>
                ) : null}
              </div>
              <div style={{ marginTop: 12 }}>
                <div style={smallLabel()}>快捷提问</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 6 }}>
                  {READER_QUICK_PROMPTS.map((item) => (
                    <button
                      key={item.label}
                      type="button"
                      onClick={() => {
                        const { message, mode } = item.build(paper);
                        goChat(message, mode);
                      }}
                      style={linkBtn()}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </div>
              {paperTasks.length > 0 ? (
                <div style={{ marginTop: 12 }}>
                  <div style={smallLabel()}>相关任务</div>
                  <ul style={{ margin: '6px 0 0', padding: 0, listStyle: 'none', display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {paperTasks.map((t) => (
                      <li
                        key={t.id}
                        style={{
                          fontSize: 11,
                          padding: '6px 8px',
                          borderRadius: 6,
                          background: C.panel,
                          border: `1px solid ${C.border}`,
                        }}
                      >
                        <span style={{ color: C.text }}>{TASK_TYPE_LABEL[t.task_type] ?? t.task_type}</span>
                        <span style={{ color: t.status === 'failed' ? C.err : t.status === 'success' ? C.ok : C.muted, marginLeft: 8 }}>
                          {t.status === 'pending' ? '等待' : t.status === 'running' ? '运行中' : t.status === 'success' ? '成功' : '失败'}
                        </span>
                        {t.status === 'failed' && t.error_message ? (
                          <div style={{ color: C.err, marginTop: 4, lineHeight: 1.35 }}>{t.error_message.slice(0, 120)}</div>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </section>
          ) : null}

          <section style={sideCard()}>
            <h2 style={sideTitle()}>划词翻译</h2>
            {selectionResult ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={smallLabel()}>原文</div>
                <div style={resultBox()}>{selectionResult.source_text}</div>
                <div style={smallLabel()}>译文</div>
                <div style={resultBox()}>{selectionResult.translated_text}</div>
              </div>
            ) : (
              <p style={{ margin: 0, color: C.muted, fontSize: 13 }}>
                在左侧 PDF 原文中拖拽选中文字，点击「翻译选中」即可翻译。
              </p>
            )}
          </section>

          <section style={sideCard()}>
            <h2 style={sideTitle()}>全文翻译</h2>
            <p style={{ margin: '0 0 10px', color: C.muted, fontSize: 12, lineHeight: 1.5 }}>
              基于抽取的正文（参考文献前）翻译并保存，可在下方查看译文。
            </p>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
              <button
                type="button"
                disabled={!!fullBusy || !hasPdf}
                onClick={() => void translateFull('free')}
                style={primaryBtn(!!fullBusy || !hasPdf, C.accentBtn)}
              >
                {fullBusy === 'free' ? '免费翻译中...' : '免费翻译全文'}
              </button>
              <button
                type="button"
                disabled={!!fullBusy || !hasPdf}
                onClick={() => void translateFull('llm')}
                style={primaryBtn(!!fullBusy || !hasPdf, C.warn)}
              >
                {fullBusy === 'llm' ? '高级翻译中...' : '高级翻译（LLM）'}
              </button>
            </div>
            {translation?.status === 'failed' ? (
              <div style={{ color: C.err, fontSize: 13 }}>{translation.error_message || '翻译失败'}</div>
            ) : translation?.content ? (
              <div>
                <div style={{ ...smallLabel(), marginBottom: 8 }}>
                  {translation.mode === 'llm' ? '高级翻译' : '免费翻译'} · 已保存
                </div>
                <div style={translationBox()}>{translation.content}</div>
              </div>
            ) : (
              <p style={{ margin: 0, color: C.muted, fontSize: 13 }}>
                全文翻译会保存并绑定到这篇文献，刷新后仍可查看。
              </p>
            )}
          </section>
        </aside>
      </div>

      {selection ? (
        <div
          role="toolbar"
          onMouseDown={(e) => e.preventDefault()}
          style={{
            position: 'fixed',
            left: selection.x,
            top: selection.y,
            transform: 'translateX(-50%)',
            zIndex: 1000,
            display: 'flex',
            gap: 6,
            borderRadius: 999,
            padding: 4,
            background: C.card,
            border: `1px solid ${C.border}`,
            boxShadow: '0 8px 24px rgba(0,0,0,0.35)',
          }}
        >
          <button
            type="button"
            disabled={selectionBusy || !paper}
            onClick={() => void translateSelection()}
            style={floatActionBtn(selectionBusy)}
          >
            {selectionBusy ? '翻译中...' : '翻译选中'}
          </button>
          <button
            type="button"
            disabled={!paper}
            onClick={askAgentAboutSelection}
            style={floatActionBtn(false, C.accentBtn)}
          >
            向 Agent 提问
          </button>
        </div>
      ) : null}
    </div>
  );
}

function primarySmallBtn(): React.CSSProperties {
  return {
    border: 'none',
    borderRadius: 8,
    background: C.accentBtn,
    color: C.accentBtnText,
    padding: '6px 10px',
    fontSize: 12,
    fontWeight: 600,
    cursor: 'pointer',
  };
}

function floatActionBtn(disabled: boolean, bg: string = C.borderStrong): React.CSSProperties {
  return {
    border: 'none',
    borderRadius: 999,
    background: bg,
    color: bg === C.accentBtn ? C.accentBtnText : C.text,
    padding: '8px 12px',
    fontSize: 12,
    cursor: disabled ? 'not-allowed' : 'pointer',
    opacity: disabled ? 0.6 : 1,
  };
}

function ghostBtn(color: string): React.CSSProperties {
  return {
    border: `1px solid ${C.border}`,
    background: C.card,
    color,
    borderRadius: 8,
    padding: '7px 11px',
    cursor: 'pointer',
    fontSize: 13,
  };
}

function primaryBtn(disabled: boolean, color: string): React.CSSProperties {
  return {
    border: 'none',
    background: disabled ? C.border : color,
    color: disabled ? C.muted : C.accentBtnText,
    borderRadius: 8,
    padding: '8px 10px',
    cursor: disabled ? 'not-allowed' : 'pointer',
    fontSize: 12,
    fontWeight: 600,
  };
}

function sideCard(): React.CSSProperties {
  return {
    background: C.card,
    border: `1px solid ${C.border}`,
    borderRadius: 12,
    padding: 14,
    marginBottom: 14,
  };
}

function sideTitle(): React.CSSProperties {
  return { margin: '0 0 12px', fontSize: 15, color: C.text };
}

function smallLabel(): React.CSSProperties {
  return { color: C.muted, fontSize: 12 };
}

function resultBox(): React.CSSProperties {
  return {
    background: C.panel,
    border: `1px solid ${C.border}`,
    borderRadius: 8,
    padding: 10,
    color: C.text,
    fontSize: 13,
    lineHeight: 1.55,
    whiteSpace: 'pre-wrap',
  };
}

function translationBox(): React.CSSProperties {
  return {
    ...resultBox(),
    maxHeight: 520,
    overflowY: 'auto',
  };
}

function linkBtn(): React.CSSProperties {
  return {
    fontSize: 11,
    color: C.accent,
    textDecoration: 'none',
    padding: '4px 8px',
    borderRadius: 6,
    border: `1px solid ${C.border}`,
    background: C.panel,
  };
}
