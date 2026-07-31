import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { PodcastPanel } from '../components/PodcastPanel';
import { StudyArtifacts } from '../components/StudyArtifacts';

import { annotationsApi, getPaperPdfUrl, papersApi, translateApi } from '../api/client';
import {
  ANNOTATION_COLORS,
  ANNOTATION_COLOR_CSS,
  ANNOTATION_COLOR_LABELS,
  PdfJsViewer,
  type PdfSelectionInfo,
} from '../components/PdfJsViewer';
import { SlideOutOnDelete } from '../components/SlideOutOnDelete';
import { useChatStore } from '../stores/chatStore';
import { useReaderStore } from '../stores/readerStore';
import { toast } from '../stores/toastStore';
import {
  READER_QUICK_PROMPTS,
  paperChatPrompt,
  readerSelectionChatPrompt,
} from '../utils/paperChatPrompts';
import type {
  Annotation,
  AnnotationColor,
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
  page: number;
  occurrenceIndex: number;
};

export function PaperReaderPage() {
  const { paperId = '' } = useParams();
  const [searchParams] = useSearchParams();
  const workspaceId = searchParams.get('ws') || null;
  const navigate = useNavigate();
  const setChatIntent = useChatStore((s) => s.setChatIntent);
  const setLastReader = useReaderStore((s) => s.setLastReader);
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
  const [annotations, setAnnotations] = useState<Annotation[]>([]);
  const [annotSaving, setAnnotSaving] = useState(false);
  const [editAnnot, setEditAnnot] = useState<Annotation | null>(null);
  const [deletingAnnotId, setDeletingAnnotId] = useState<string | null>(null);
  // 译文段落悬停 → 原文 PDF 联动高亮
  const [hoverSeg, setHoverSeg] = useState<{ page: number; text: string; nonce: number } | null>(null);
  const hoverNonceRef = useRef(0);

  // 引用溯源：从对话「检索来源」点片段跳来时，location.state 带 citeText/citePage。
  // PDF 就绪后定位并高亮该片段（复用译文联动那套 hoverSeg → PdfJsViewer.highlight）。
  const location = useLocation();
  const citeState = location.state as { citeText?: string; citePage?: number | null } | null;
  const citeAppliedRef = useRef(false);
  useEffect(() => {
    const text = citeState?.citeText?.trim();
    const page = citeState?.citePage;
    if (!text || citeAppliedRef.current) return;
    if (pdfPhase !== 'ready') return;
    if (!page || page < 1) return; // 无页码（元数据回退）只打开文献，不强行高亮错页
    citeAppliedRef.current = true;
    setHoverSeg({ page, text, nonce: ++hoverNonceRef.current });
    // 重定位 scroll：PDF 懒渲染下，上方页面渲染后会撑高、把目标页挤走，首次
    // scrollIntoView 容易落不准。延时再 bump nonce 触发几次重新滚动，等版面稳定。
    const timers = [500, 1200, 2200].map((ms) =>
      window.setTimeout(
        () => setHoverSeg((prev) => (prev ? { ...prev, nonce: ++hoverNonceRef.current } : prev)),
        ms,
      ),
    );
    return () => timers.forEach((t) => window.clearTimeout(t));
  }, [citeState, pdfPhase]);

  const loadAnnotations = useCallback(async () => {
    if (!paperId) return;
    try {
      const list = await annotationsApi.list(paperId, workspaceId);
      setAnnotations(list);
    } catch {
      /* 拦截器已提示 */
    }
  }, [paperId, workspaceId]);

  useEffect(() => {
    void loadAnnotations();
  }, [loadAnnotations]);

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
      // 记住当前文章，供全局右下角「召回」按钮一键回到这里
      setLastReader({ paperId, title: p.title || '未命名文献', ws: workspaceId });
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
  }, [paperId, workspaceId, setLastReader]);

  useEffect(() => {
    void load();
  }, [load]);

  const onPdfSelection = (info: PdfSelectionInfo | null) => {
    if (!info) {
      setSelection(null);
      return;
    }
    setSelection({
      text: info.text,
      page: info.page,
      occurrenceIndex: info.occurrenceIndex,
      x: Math.min(info.anchorX, window.innerWidth - 200),
      y: Math.max(info.anchorY - 40, 12),
    });
  };

  const saveAnnotation = async (color: AnnotationColor) => {
    if (!selection || !paperId) return;
    setAnnotSaving(true);
    try {
      const created = await annotationsApi.create({
        paper_id: paperId,
        workspace_id: workspaceId,
        page: selection.page,
        selection_text: selection.text,
        occurrence_index: selection.occurrenceIndex,
        color,
      });
      setAnnotations((prev) => [...prev, created]);
      setSelection(null);
      window.getSelection()?.removeAllRanges();
      toast.success('已标注');
    } catch {
      /* 拦截器已提示 */
    } finally {
      setAnnotSaving(false);
    }
  };

  const deleteAnnotation = (id: string) => {
    setDeletingAnnotId(id);
    setEditAnnot(null);
    window.setTimeout(() => {
      void (async () => {
        try {
          await annotationsApi.remove(id);
          setAnnotations((prev) => prev.filter((a) => a.id !== id));
          toast.success('已删除标注');
        } catch {
          /* 拦截器已提示 */
        } finally {
          setDeletingAnnotId((cur) => (cur === id ? null : cur));
        }
      })();
    }, 350);
  };

  const updateAnnotation = async (id: string, patch: { color?: AnnotationColor; note?: string }) => {
    try {
      const updated = await annotationsApi.update(id, patch);
      setAnnotations((prev) => prev.map((a) => (a.id === id ? updated : a)));
      setEditAnnot(updated);
    } catch {
      /* 拦截器已提示 */
    }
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
    const okMsg = mode === 'llm' ? '高级全文翻译已保存' : '免费全文翻译已保存';
    try {
      // 翻译已异步化（入队 worker）：POST 立即返回 running，这里轮询 GET 直到 done/failed。
      const res = await translateApi.translateFullText({
        paper_id: paperId,
        mode,
        force: mode === 'llm',
      });
      setTranslation(res);
      if (res.status === 'done') {
        toast.success(okMsg);
        return;
      }
      const deadline = Date.now() + 10 * 60 * 1000; // 最多轮询 10 分钟
      while (Date.now() < deadline) {
        await new Promise((r) => window.setTimeout(r, 3000));
        const tr = await papersApi.getPaperTranslation(paperId);
        setTranslation(tr);
        if (tr.status === 'done') {
          toast.success(okMsg);
          return;
        }
        if (tr.status === 'failed') {
          toast.error(tr.error_message || '翻译失败');
          return;
        }
      }
      toast.error('翻译仍在进行，请稍后刷新查看');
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
        {/* 返回键与标题同处一行：原本它独占标题上方一整条，白白吃掉一行高度，
            而右侧的缩放/引文图谱按钮又跟标题对齐，视觉基线对不上。 */}
        <div style={{ minWidth: 0, display: 'flex', alignItems: 'flex-start', gap: 12 }}>
          <button
            type="button"
            onClick={() => navigate(-1)}
            style={{ ...ghostBtn(C.muted), flexShrink: 0, marginTop: 2 }}
            title="返回"
            aria-label="返回"
          >
            ← 返回
          </button>
          <div style={{ minWidth: 0 }}>
          <h1 style={{ margin: '0 0 4px', color: C.text, fontSize: 18, lineHeight: 1.35 }}>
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
          <button
            type="button"
            onClick={() => navigate(`/papers/${paperId}/citations`)}
            style={ghostBtn(C.text)}
            title="查看该文献的引文网络（参考/被引/相似）"
          >
            引文图谱
          </button>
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
              onSelection={onPdfSelection}
              annotations={annotations}
              onAnnotationClick={(a) => setEditAnnot(a)}
              highlight={hoverSeg}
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
              {paper.abstract ? <CollapsibleText label="摘要" text={paper.abstract} /> : null}
              {paper.analysis_summary ? (
                <div style={{ marginTop: 10 }}>
                  <div style={smallLabel()}>分析摘要</div>
                  <AnalysisSummary raw={paper.analysis_summary} />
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
              <PodcastPanel paperId={paperId} />
              <StudyArtifacts paperId={paperId} />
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
            <h2 style={sideTitle()}>
              标注 · {annotations.length}
              {workspaceId ? <span style={{ color: C.muted, fontSize: 11, marginLeft: 6 }}>（已绑工作区）</span> : null}
            </h2>
            {annotations.length === 0 ? (
              <p style={{ margin: 0, color: C.muted, fontSize: 12 }}>
                划词后点工具栏圆点即可创建高亮，标注会保存并在重打开时复现。
              </p>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 320, overflowY: 'auto' }}>
                {annotations.map((a) => (
                  <SlideOutOnDelete key={a.id} deleting={deletingAnnotId === a.id}>
                  <button
                    type="button"
                    onClick={() => setEditAnnot(a)}
                    style={{
                      width: '100%',
                      textAlign: 'left',
                      background: C.panel,
                      border: `1px solid ${C.border}`,
                      borderLeft: `4px solid ${ANNOTATION_COLOR_CSS[a.color]}`,
                      borderRadius: 8,
                      padding: '8px 10px',
                      color: C.text,
                      fontSize: 12,
                      cursor: 'pointer',
                    }}
                    title={a.note || undefined}
                  >
                    <div style={{ color: C.muted, fontSize: 11, marginBottom: 4 }}>
                      第 {a.page} 页 · {ANNOTATION_COLOR_LABELS[a.color]}
                    </div>
                    <div
                      style={{
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        display: '-webkit-box',
                        WebkitLineClamp: 2,
                        WebkitBoxOrient: 'vertical',
                      }}
                    >
                      {a.selection_text}
                    </div>
                    {a.note ? (
                      <div style={{ marginTop: 4, color: C.muted, fontSize: 11 }}>
                        笔记：{a.note.slice(0, 80)}
                      </div>
                    ) : null}
                  </button>
                  </SlideOutOnDelete>
                ))}
              </div>
            )}
          </section>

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
            ) : translation?.segments && translation.segments.length > 0 ? (
              <div>
                <div style={{ ...smallLabel(), marginBottom: 8 }}>
                  {translation.mode === 'llm' ? '高级翻译' : '免费翻译'} · 已保存
                  <span style={{ color: C.muted, fontWeight: 400, marginLeft: 6 }}>
                    （鼠标悬停某段，左侧原文会高亮对应位置）
                  </span>
                </div>
                <div style={{ ...translationBox(), display: 'flex', flexDirection: 'column', gap: 2 }}>
                  {translation.segments.map((seg) => (
                    <div
                      key={seg.index}
                      onMouseEnter={() =>
                        setHoverSeg({ page: seg.page, text: seg.source, nonce: ++hoverNonceRef.current })
                      }
                      onMouseLeave={() => setHoverSeg(null)}
                      style={{
                        padding: '4px 6px',
                        borderRadius: 6,
                        cursor: 'default',
                        background:
                          hoverSeg && hoverSeg.text === seg.source ? 'rgba(56,189,248,0.16)' : 'transparent',
                        transition: 'background 0.1s ease',
                      }}
                    >
                      {seg.translated}
                    </div>
                  ))}
                </div>
              </div>
            ) : translation?.content ? (
              <div>
                <div style={{ ...smallLabel(), marginBottom: 8 }}>
                  {translation.mode === 'llm' ? '高级翻译' : '免费翻译'} · 已保存
                </div>
                <div style={translationBox()}>{translation.content}</div>
              </div>
            ) : translation?.status === 'running' ? (
              <p style={{ margin: 0, color: C.muted, fontSize: 13 }}>
                ⏳ 正在后台翻译，完成后会自动显示（可离开本页，稍后回来仍在处理）。
              </p>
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
            alignItems: 'center',
            borderRadius: 12,
            padding: 6,
            background: C.card,
            border: `1px solid ${C.border}`,
            boxShadow: '0 8px 24px rgba(0,0,0,0.35)',
          }}
        >
          <div style={{ display: 'flex', gap: 4, paddingRight: 6, borderRight: `1px solid ${C.border}` }}>
            {ANNOTATION_COLORS.map((color) => (
              <button
                key={color}
                type="button"
                disabled={annotSaving}
                onClick={() => void saveAnnotation(color)}
                title={`高亮 · ${ANNOTATION_COLOR_LABELS[color]}`}
                style={{
                  width: 22,
                  height: 22,
                  borderRadius: '50%',
                  border: `1px solid ${C.borderStrong}`,
                  background: ANNOTATION_COLOR_CSS[color],
                  cursor: annotSaving ? 'not-allowed' : 'pointer',
                  padding: 0,
                }}
                aria-label={color}
              />
            ))}
          </div>
          <button
            type="button"
            disabled={selectionBusy || !paper}
            onClick={() => void translateSelection()}
            style={floatActionBtn(selectionBusy)}
          >
            {selectionBusy ? '翻译中...' : '翻译'}
          </button>
          <button
            type="button"
            disabled={!paper}
            onClick={askAgentAboutSelection}
            style={floatActionBtn(false, C.accentBtn)}
          >
            问 Allen
          </button>
        </div>
      ) : null}

      {editAnnot ? (
        <AnnotationEditPopover
          annotation={editAnnot}
          onClose={() => setEditAnnot(null)}
          onDelete={() => deleteAnnotation(editAnnot.id)}
          onUpdate={(patch) => void updateAnnotation(editAnnot.id, patch)}
        />
      ) : null}
    </div>
  );
}

function AnnotationEditPopover(props: {
  annotation: Annotation;
  onClose: () => void;
  onDelete: () => void;
  onUpdate: (patch: { color?: AnnotationColor; note?: string }) => void;
}) {
  const { annotation, onClose, onDelete, onUpdate } = props;
  const [note, setNote] = useState(annotation.note);
  useEffect(() => {
    setNote(annotation.note);
  }, [annotation.id, annotation.note]);
  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0,0,0,0.5)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 1100,
      }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: C.card,
          border: `1px solid ${C.border}`,
          borderRadius: 12,
          padding: 18,
          width: 480,
          maxWidth: '90vw',
          color: C.text,
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div style={{ fontSize: 14, fontWeight: 600 }}>标注详情 · 第 {annotation.page} 页</div>
          <button type="button" onClick={onClose} style={ghostBtn(C.muted)}>关闭</button>
        </div>
        <blockquote
          style={{
            margin: '12px 0',
            padding: 10,
            background: C.panel,
            borderLeft: `3px solid ${C.borderStrong}`,
            borderRadius: 6,
            color: C.text,
            fontSize: 13,
            maxHeight: 160,
            overflowY: 'auto',
          }}
        >
          {annotation.selection_text}
        </blockquote>
        <div style={{ marginBottom: 10 }}>
          <div style={smallLabel()}>颜色</div>
          <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
            {ANNOTATION_COLORS.map((color) => (
              <button
                key={color}
                type="button"
                onClick={() => onUpdate({ color })}
                aria-label={color}
                style={{
                  width: 24,
                  height: 24,
                  borderRadius: '50%',
                  border:
                    annotation.color === color
                      ? `2px solid ${C.accent}`
                      : `1px solid ${C.borderStrong}`,
                  background: ANNOTATION_COLOR_CSS[color],
                  cursor: 'pointer',
                  padding: 0,
                }}
              />
            ))}
          </div>
        </div>
        <div>
          <div style={smallLabel()}>笔记</div>
          <textarea
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="写点想法（保存后会随标注一起持久化）"
            style={{
              width: '100%',
              marginTop: 6,
              minHeight: 80,
              padding: 10,
              borderRadius: 8,
              border: `1px solid ${C.border}`,
              background: C.panel,
              color: C.text,
              fontSize: 13,
              boxSizing: 'border-box',
              resize: 'vertical',
              fontFamily: 'inherit',
            }}
          />
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 12 }}>
          <button type="button" onClick={onDelete} style={{ ...ghostBtn(C.muted), color: C.err }}>
            删除标注
          </button>
          <button
            type="button"
            onClick={() => onUpdate({ note })}
            style={primarySmallBtn()}
          >
            保存笔记
          </button>
        </div>
      </div>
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


/** 摘要/长文本：默认夹 5 行，点一下展开。原来是 maxHeight+overflow:auto，
 *  外观上就是一段被切在句子中间的文字，看不出还能滚。 */
function CollapsibleText({ label, text }: { label: string; text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div style={{ marginTop: 10 }}>
      <div style={smallLabel()}>{label}</div>
      <p
        style={{
          margin: '6px 0 0',
          fontSize: 12,
          color: C.muted,
          lineHeight: 1.55,
          ...(open
            ? {}
            : {
                display: '-webkit-box',
                WebkitLineClamp: 5,
                WebkitBoxOrient: 'vertical' as const,
                overflow: 'hidden',
              }),
        }}
      >
        {text}
      </p>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        style={{
          marginTop: 4,
          border: 'none',
          background: 'transparent',
          color: C.accent,
          fontSize: 11,
          cursor: 'pointer',
          padding: 0,
        }}
      >
        {open ? '收起' : '展开'}
      </button>
    </div>
  );
}

/** 分析摘要在库里存的是 LLM 返回的 JSON 字符串（key_contributions / research_gap /
 *  methodology…）。此前直接当纯文本渲染，侧栏里就是一坨带引号和方括号的原始 JSON。
 *  能解析成对象就按字段排版，解析不了再回退纯文本。 */
const SUMMARY_LABELS: Record<string, string> = {
  key_contributions: '主要贡献',
  contributions: '主要贡献',
  research_gap: '研究空白',
  gaps: '研究空白',
  methodology: '方法',
  methods: '方法',
  limitations: '局限',
  findings: '主要发现',
  key_findings: '主要发现',
  conclusion: '结论',
  conclusions: '结论',
  summary: '概述',
  overview: '概述',
  relevance: '相关性',
  relevance_score: '相关性评分',
  relevance_reason: '相关性理由',
  potential_applications: '潜在应用',
  applications: '潜在应用',
  future_work: '后续工作',
  datasets: '数据集',
  keywords: '关键词',
};

/** 没有中文映射时把 snake_case 键名转成可读文案，别把原始字段名直接甩在界面上 */
function prettyKey(k: string): string {
  return SUMMARY_LABELS[k] ?? k.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

function AnalysisSummary({ raw }: { raw: string }) {
  let parsed: Record<string, unknown> | null = null;
  try {
    const v = JSON.parse(raw);
    if (v && typeof v === 'object' && !Array.isArray(v)) parsed = v as Record<string, unknown>;
  } catch {
    parsed = null;
  }
  if (!parsed) {
    return <CollapsibleText label="" text={raw} />;
  }
  const entries = Object.entries(parsed).filter(
    ([, v]) => v != null && (Array.isArray(v) ? v.length > 0 : String(v).trim() !== ''),
  );
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 6 }}>
      {entries.map(([k, v]) => (
        <div key={k}>
          <div style={{ fontSize: 11, color: C.muted, fontWeight: 600, marginBottom: 3 }}>
            {prettyKey(k)}
          </div>
          {Array.isArray(v) ? (
            <ul style={{ margin: 0, paddingLeft: 16, color: C.text, fontSize: 12, lineHeight: 1.55 }}>
              {v.map((item, i) => (
                <li key={i}>{String(item)}</li>
              ))}
            </ul>
          ) : (
            <div style={{ color: C.text, fontSize: 12, lineHeight: 1.55 }}>{String(v)}</div>
          )}
        </div>
      ))}
    </div>
  );
}
