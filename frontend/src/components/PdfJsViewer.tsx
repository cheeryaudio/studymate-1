// pdf.js 渲染 PDF 原文 + 文本层（支持划词选中）+ 标注高亮叠加层
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  getDocument,
  GlobalWorkerOptions,
  setLayerDimensions,
  TextLayer,
  type PDFDocumentProxy,
  type PDFPageProxy,
} from 'pdfjs-dist';

import '../styles/pdf-viewer.css';
import { buildPageLayout, computeVisibleRange, type PageSize } from './pdfVirtualization';
import { C } from '../theme/colors';
import type { Annotation, AnnotationColor } from '../types';

// 固定路径 public/pdf.worker.min.mjs，避免 Vite 哈希资源在 nginx 下 MIME/SPA 回退导致 worker 加载失败
GlobalWorkerOptions.workerSrc = `${import.meta.env.BASE_URL}pdf.worker.min.mjs`;

export type PdfJsViewerPhase = 'loading' | 'ready' | 'error';

/** 视口外预渲染的页数。给滚动留缓冲，避免快速滚动时出现空白页。 */
const OVERSCAN_PAGES = 2;
/** 页间距，与 pdf-viewer.css 的 .pdf-js-viewer__pages gap 保持一致。 */
const PAGE_GAP = 16;
/** .pdf-js-viewer__pages 的上内边距；offsets 从 0 起算，跳页时需补回。 */
const PAGES_PADDING_TOP = 16;
/** 未知尺寸页的兜底比例（A4 纵向），仅用于首屏占位，取到真实尺寸后覆盖。 */
const FALLBACK_ASPECT = 1.414;

export interface PdfSelectionInfo {
  page: number;
  text: string;
  occurrenceIndex: number;
  /** 选区的视口坐标（用于浮窗定位） */
  anchorX: number;
  anchorY: number;
}

/** 译文段落悬停联动：在指定页定位一段原文并铺半透明底色块。nonce 变化即重定位。 */
export interface PdfHighlightTarget {
  page: number;
  text: string;
  nonce: number;
}

export interface PdfJsViewerProps {
  url: string;
  credentials?: boolean;
  scale?: number;
  onPhaseChange?: (phase: PdfJsViewerPhase) => void;
  /** 选词完成（mouseup）回调，包含页号 / 文本 / 该页第几次出现 */
  onSelection?: (info: PdfSelectionInfo | null) => void;
  /** 标注列表（不分页，组件内部按 page 自行筛选） */
  annotations?: Annotation[];
  /** 点击某个高亮块 */
  onAnnotationClick?: (annotation: Annotation) => void;
  /** 译文段落联动高亮：悬停译文块时框出原文该段；null 清除 */
  highlight?: PdfHighlightTarget | null;
  contentRef?: React.MutableRefObject<HTMLDivElement | null>;
  className?: string;
  style?: React.CSSProperties;
}

/** 把 textLayer 里所有 span 的文本拼接成「页文本」，并返回每个 span 在该页文本中的起始偏移。 */
function buildPageText(textLayerEl: HTMLElement): { fullText: string; spans: { node: Text; start: number; end: number }[] } {
  const spans: { node: Text; start: number; end: number }[] = [];
  let cursor = 0;
  let fullText = '';
  // textLayer 里通常每个 span 一段文本；但有时是 br 或嵌套 span
  const walker = document.createTreeWalker(textLayerEl, NodeFilter.SHOW_TEXT);
  let n: Node | null = walker.nextNode();
  while (n) {
    const textNode = n as Text;
    const txt = textNode.data || '';
    spans.push({ node: textNode, start: cursor, end: cursor + txt.length });
    fullText += txt;
    cursor += txt.length;
    n = walker.nextNode();
  }
  return { fullText, spans };
}

/** 用 (selectionText, occurrenceIndex) 在拼接页文本中定位 → 转换为 Range（基于 textNode）。 */
function locateRangeForOccurrence(
  layout: { fullText: string; spans: { node: Text; start: number; end: number }[] },
  selectionText: string,
  occurrenceIndex: number,
): Range | null {
  if (!selectionText) return null;
  // 找到 occurrenceIndex 次出现处
  let from = 0;
  let foundAt = -1;
  for (let k = 0; k <= occurrenceIndex; k++) {
    const idx = layout.fullText.indexOf(selectionText, from);
    if (idx === -1) return null;
    foundAt = idx;
    from = idx + Math.max(1, selectionText.length);
  }
  if (foundAt < 0) return null;
  const endAt = foundAt + selectionText.length;
  // 找到首尾所在的 textNode + 局部偏移
  const startSpan = layout.spans.find((s) => s.start <= foundAt && foundAt < s.end);
  const endSpan = layout.spans.find((s) => s.start < endAt && endAt <= s.end);
  if (!startSpan || !endSpan) return null;
  const range = document.createRange();
  range.setStart(startSpan.node, foundAt - startSpan.start);
  range.setEnd(endSpan.node, endAt - endSpan.start);
  return range;
}

/**
 * 去掉全部空白并小写化，返回 norm[i] → 原始字符串下标 的映射。
 * 关键：pdf.js 文本层把相邻 span 直接拼接（常缺词间空格，如 "org Impacts" → "orgImpacts"），
 * 而后端抽取的原文有空格。仅折叠空白治不了「缺空格」，必须把两边空白全删，才能稳定匹配；
 * 首尾再映射回原始下标，Range 仍跨整段（含其间空白）。
 */
function normalizeWithMap(s: string): { norm: string; map: number[] } {
  const map: number[] = [];
  let norm = '';
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (/\s/.test(ch)) continue;
    norm += ch.toLowerCase();
    map.push(i);
  }
  return { norm, map };
}

/**
 * 在拼接页文本中按「归一化后子串」定位一段原文 → Range。
 * 后端抽取时折叠了空白，与 pdf.js 文本层不完全一致，故归一化匹配；
 * 整段匹配失败时退化到「开头一段锚点」，至少高亮段首。
 */
function locateRangeNormalized(
  layout: { fullText: string; spans: { node: Text; start: number; end: number }[] },
  sourceText: string,
): Range | null {
  if (!sourceText.trim()) return null;
  const { norm: nFull, map } = normalizeWithMap(layout.fullText);
  const nSrc = normalizeWithMap(sourceText).norm.trim();
  if (!nSrc) return null;

  let idx = nFull.indexOf(nSrc);
  let matchLen = nSrc.length;
  if (idx === -1) {
    const anchor = nSrc.slice(0, 60);
    idx = nFull.indexOf(anchor);
    if (idx === -1) return null;
    matchLen = anchor.length;
  }
  const origStart = map[idx];
  const origEnd = map[Math.min(idx + matchLen - 1, map.length - 1)] + 1;
  const startSpan = layout.spans.find((s) => s.start <= origStart && origStart < s.end);
  const endSpan = layout.spans.find((s) => s.start < origEnd && origEnd <= s.end);
  if (!startSpan || !endSpan) return null;
  const range = document.createRange();
  range.setStart(startSpan.node, origStart - startSpan.start);
  range.setEnd(endSpan.node, origEnd - endSpan.start);
  return range;
}

function PdfPageView({
  pdf,
  pageNumber,
  scale,
  annotations,
  onAnnotationClick,
  highlightText,
  initialSize,
  onSizeMeasured,
}: {
  pdf: PDFDocumentProxy;
  pageNumber: number;
  scale: number;
  annotations: Annotation[];
  onAnnotationClick?: (a: Annotation) => void;
  highlightText?: string | null;
  /** 渲染完成前先按占位尺寸撑开，避免滚动位置跳动。 */
  initialSize: PageSize;
  onSizeMeasured?: (pageNumber: number, size: PageSize) => void;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const annotLayerRef = useRef<HTMLDivElement>(null);
  const hoverLayerRef = useRef<HTMLDivElement>(null);
  // 记录「当前 textLayer 是按哪个 scale 渲染的」。key 不含 scale 后组件会被复用，
  // 缩放期间叠加层必须等新文本层就绪，否则会用旧 span 位置减新页框尺寸 → 高亮错位。
  const [renderedScale, setRenderedScale] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    let renderTask: { cancel: () => void; promise: Promise<void> } | null = null;
    let textLayer: TextLayer | null = null;

    // 重绘开始即作废旧文本层标记，避免叠加层在新层就绪前按旧 scale 绘制。
    setRenderedScale(null);

    void (async () => {
      const page: PDFPageProxy = await pdf.getPage(pageNumber);
      if (cancelled) return;

      const viewport = page.getViewport({ scale });
      // 上报未缩放尺寸，供未渲染页计算占位高度。
      onSizeMeasured?.(pageNumber, {
        width: viewport.width / scale,
        height: viewport.height / scale,
      });
      const canvas = canvasRef.current;
      const textDiv = textRef.current;
      const wrap = wrapRef.current;
      if (!canvas || !textDiv || !wrap) return;

      const ctx = canvas.getContext('2d');
      if (!ctx) return;

      const outputScale = window.devicePixelRatio || 1;
      canvas.width = Math.floor(viewport.width * outputScale);
      canvas.height = Math.floor(viewport.height * outputScale);
      canvas.style.width = `${viewport.width}px`;
      canvas.style.height = `${viewport.height}px`;

      wrap.style.width = `${viewport.width}px`;
      wrap.style.height = `${viewport.height}px`;

      ctx.setTransform(outputScale, 0, 0, outputScale, 0, 0);

      renderTask = page.render({
        canvasContext: ctx,
        viewport,
      });
      await renderTask.promise;
      if (cancelled) return;

      textDiv.innerHTML = '';
      setLayerDimensions(textDiv, viewport);
      textLayer = new TextLayer({
        textContentSource: page.streamTextContent(),
        container: textDiv,
        viewport,
      });
      await textLayer.render();
      if (cancelled) return;
      setRenderedScale(scale);
    })().catch(() => {
      /* 单页失败时忽略；占位尺寸仍在，不影响其余页滚动 */
    });

    return () => {
      cancelled = true;
      renderTask?.cancel();
      textLayer?.cancel();
    };
  }, [pdf, pageNumber, scale, onSizeMeasured]);

  // 重绘高亮叠加层
  useEffect(() => {
    const textEl = textRef.current;
    const annotEl = annotLayerRef.current;
    const wrap = wrapRef.current;
    if (!textEl || !annotEl || !wrap) return;
    annotEl.innerHTML = '';
    if (!annotations.length) return;
    if (renderedScale !== scale) return;

    const layout = buildPageText(textEl);
    const wrapRect = wrap.getBoundingClientRect();

    for (const ann of annotations) {
      const range = locateRangeForOccurrence(layout, ann.selection_text, ann.occurrence_index);
      if (!range) continue;
      const rects = Array.from(range.getClientRects());
      for (const r of rects) {
        if (r.width === 0 || r.height === 0) continue;
        const el = document.createElement('div');
        el.className = 'pdf-annot-rect';
        el.dataset.color = ann.color;
        el.dataset.annotationId = ann.id;
        el.style.left = `${r.left - wrapRect.left}px`;
        el.style.top = `${r.top - wrapRect.top}px`;
        el.style.width = `${r.width}px`;
        el.style.height = `${r.height}px`;
        if (ann.note) el.title = ann.note;
        if (onAnnotationClick) {
          el.addEventListener('click', (e) => {
            e.stopPropagation();
            onAnnotationClick(ann);
          });
        }
        annotEl.appendChild(el);
      }
    }
  }, [annotations, renderedScale, scale, onAnnotationClick]);

  // 译文段落悬停联动：按行合并成描边方框，用页面百分比定位（PDF 等比缩放不重排，
  // 百分比天然随缩放自适应；再按行合并多 span 子矩形，消除重叠）。
  useEffect(() => {
    const textEl = textRef.current;
    const hoverEl = hoverLayerRef.current;
    const wrap = wrapRef.current;
    if (!textEl || !hoverEl || !wrap) return;
    hoverEl.innerHTML = '';
    if (!highlightText || renderedScale !== scale) return;

    const layout = buildPageText(textEl);
    const range = locateRangeNormalized(layout, highlightText);
    if (!range) return;
    const wrapRect = wrap.getBoundingClientRect();
    if (wrapRect.width === 0 || wrapRect.height === 0) return;

    // 转成相对 wrap 的本地坐标
    const raw = Array.from(range.getClientRects())
      .filter((r) => r.width > 0 && r.height > 0)
      .map((r) => ({
        left: r.left - wrapRect.left,
        top: r.top - wrapRect.top,
        right: r.right - wrapRect.left,
        bottom: r.bottom - wrapRect.top,
      }))
      .sort((a, b) => a.top - b.top || a.left - b.left);

    // 按行合并：纵向重叠过半视为同一行，合并其横向范围
    const lines: { left: number; top: number; right: number; bottom: number }[] = [];
    for (const r of raw) {
      const cur = lines[lines.length - 1];
      const h = r.bottom - r.top;
      if (cur && r.top < cur.bottom - h * 0.5) {
        cur.left = Math.min(cur.left, r.left);
        cur.right = Math.max(cur.right, r.right);
        cur.top = Math.min(cur.top, r.top);
        cur.bottom = Math.max(cur.bottom, r.bottom);
      } else {
        lines.push({ ...r });
      }
    }

    const W = wrapRect.width;
    const H = wrapRect.height;
    const pad = 1.5; // px：方框略微外扩，框住文字边缘
    for (const b of lines) {
      // 过滤退化碎片（匹配起止落在行中间产生的极窄/极矮残框），避免缩放时出现小条
      if (b.right - b.left < 8 || b.bottom - b.top < 5) continue;
      const left = Math.max(0, b.left - pad);
      const top = Math.max(0, b.top - pad);
      const width = Math.min(W, b.right + pad) - left;
      const height = Math.min(H, b.bottom + pad) - top;
      const el = document.createElement('div');
      el.className = 'pdf-hover-rect';
      // 百分比定位：wrap 随缩放等比变化时，方框自动跟着缩放
      el.style.left = `${(left / W) * 100}%`;
      el.style.top = `${(top / H) * 100}%`;
      el.style.width = `${(width / W) * 100}%`;
      el.style.height = `${(height / H) * 100}%`;
      hoverEl.appendChild(el);
    }
  }, [highlightText, renderedScale, scale]);

  return (
    <div
      className="pdf-js-viewer__page"
      ref={wrapRef}
      data-page={pageNumber}
      style={{ width: initialSize.width * scale, height: initialSize.height * scale }}
    >
      <canvas ref={canvasRef} />
      <div className="textLayer" ref={textRef} />
      <div className="pdf-annot-layer" ref={annotLayerRef} />
      <div className="pdf-hover-layer" ref={hoverLayerRef} />
    </div>
  );
}

/** 未渲染页的占位：保留 data-page 与真实高度，使滚动条长度和跳页定位保持正确。 */
function PdfPagePlaceholder({
  pageNumber,
  size,
  scale,
}: {
  pageNumber: number;
  size: PageSize;
  scale: number;
}) {
  return (
    <div
      className="pdf-js-viewer__page pdf-js-viewer__page--placeholder"
      data-page={pageNumber}
      style={{ width: size.width * scale, height: size.height * scale }}
    />
  );
}

export function PdfJsViewer({
  url,
  credentials = true,
  scale = 1.35,
  onPhaseChange,
  onSelection,
  annotations,
  onAnnotationClick,
  highlight,
  contentRef,
  className,
  style,
}: PdfJsViewerProps) {
  const [phase, setPhase] = useState<PdfJsViewerPhase>('loading');
  const [pdfDoc, setPdfDoc] = useState<PDFDocumentProxy | null>(null);
  const [numPages, setNumPages] = useState(0);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const scrollElRef = useRef<HTMLDivElement | null>(null);
  /** 每页未缩放尺寸；先用首页尺寸兜底，各页渲染后回填真实值。 */
  const [pageSizes, setPageSizes] = useState<Record<number, PageSize>>({});
  const [visibleRange, setVisibleRange] = useState({ start: 1, end: 1 });

  const handleSizeMeasured = useCallback((pageNumber: number, size: PageSize) => {
    setPageSizes((current) => {
      const known = current[pageNumber];
      if (known && Math.abs(known.height - size.height) < 0.5 && Math.abs(known.width - size.width) < 0.5) {
        return current;
      }
      return { ...current, [pageNumber]: size };
    });
  }, []);

  const setPhaseSafe = (p: PdfJsViewerPhase) => {
    setPhase(p);
    onPhaseChange?.(p);
  };

  useEffect(() => {
    let cancelled = false;
    const ac = new AbortController();
    let doc: PDFDocumentProxy | null = null;

    setPhaseSafe('loading');
    setPdfDoc(null);
    setNumPages(0);
    setErrorMsg(null);
    setPageSizes({});
    setVisibleRange({ start: 1, end: 1 });

    void (async () => {
      const res = await fetch(url, {
        credentials: credentials ? 'include' : 'same-origin',
        signal: ac.signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.arrayBuffer();
      if (cancelled) return;

      const task = getDocument({ data });
      doc = await task.promise;
      if (cancelled) {
        void doc.destroy();
        return;
      }
      // 先量首页尺寸做全局占位基准，避免首屏用错误比例撑开滚动条。
      try {
        const firstPage = await doc.getPage(1);
        if (cancelled) return;
        const base = firstPage.getViewport({ scale: 1 });
        setPageSizes({ 1: { width: base.width, height: base.height } });
      } catch {
        /* 量不到就用 A4 兜底 */
      }
      setPdfDoc(doc);
      setNumPages(doc.numPages);
      setPhaseSafe('ready');
    })().catch((e: unknown) => {
      if (cancelled || ac.signal.aborted) return;
      const msg = e instanceof Error ? e.message : '加载失败';
      setErrorMsg(msg);
      setPhaseSafe('error');
    });

    return () => {
      cancelled = true;
      ac.abort();
      if (doc) void doc.destroy();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- url 变更时重载
  }, [url, credentials]);

  const assignScrollRef = (el: HTMLDivElement | null) => {
    scrollElRef.current = el;
    if (contentRef) contentRef.current = el;
  };

  /** 各页未缩放尺寸（缺失的用首页/A4 兜底），以及每页在容器内的累计顶部偏移。 */
  const layoutMetrics = useMemo(() => {
    const fallbackWidth = pageSizes[1]?.width ?? 800;
    const fallback: PageSize = pageSizes[1] ?? {
      width: fallbackWidth,
      height: fallbackWidth * FALLBACK_ASPECT,
    };
    return buildPageLayout(numPages, pageSizes, scale, PAGE_GAP, fallback);
  }, [pageSizes, numPages, scale]);

  /** 由滚动位置推导应渲染的页范围；未渲染页用等高占位，滚动条长度保持真实。 */
  const recomputeVisibleRange = useCallback(() => {
    const container = scrollElRef.current;
    if (!container || numPages === 0) return;
    const next = computeVisibleRange(
      layoutMetrics,
      scale,
      container.scrollTop,
      container.clientHeight,
      numPages,
      OVERSCAN_PAGES,
    );
    setVisibleRange((current) =>
      current.start === next.start && current.end === next.end ? current : next,
    );
  }, [layoutMetrics, numPages, scale]);

  useEffect(() => {
    if (phase !== 'ready') return;
    const container = scrollElRef.current;
    if (!container) return;

    recomputeVisibleRange();
    let frame = 0;
    const onScroll = () => {
      if (frame) return;
      frame = window.requestAnimationFrame(() => {
        frame = 0;
        recomputeVisibleRange();
      });
    };
    container.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => {
      if (frame) window.cancelAnimationFrame(frame);
      container.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
    };
  }, [phase, recomputeVisibleRange]);

  // 悬停译文段落 / 引用溯源时，把对应原文所在页滚到可视区中部。
  // 用布局模型直接定位而非 scrollIntoView({behavior:'smooth'})：平滑滚动会逐帧穿过
  // 沿途每一页，虚拟化据此把它们逐个挂载又取消（长文档可达上千次 getPage/render），
  // 且中途测得的真实页高会改写 offsets，把动画目标挪走导致落点偏移。
  useEffect(() => {
    if (!highlight) return;
    const container = scrollElRef.current;
    if (!container) return;
    const index = highlight.page - 1;
    const offset = layoutMetrics.offsets[index];
    if (offset == null) return;
    const pageHeight = layoutMetrics.sizes[index].height * scale;
    const target = offset + PAGES_PADDING_TOP - Math.max(0, (container.clientHeight - pageHeight) / 2);
    container.scrollTop = Math.max(0, target);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- nonce 变化即重定位
  }, [highlight?.page, highlight?.nonce]);

  /** mouseup: 解析当前 Selection → 计算页号 + 该页文本中第几次出现 */
  const handleMouseUp = (e: React.MouseEvent<HTMLDivElement>) => {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed) {
      onSelection?.(null);
      return;
    }
    const text = sel.toString().trim();
    if (!text) {
      onSelection?.(null);
      return;
    }
    const range = sel.getRangeAt(0);
    // 找到选区所属的页面 wrapper（含 data-page）
    let node: Node | null = range.startContainer;
    let pageEl: HTMLElement | null = null;
    while (node) {
      if (node instanceof HTMLElement && node.dataset?.page) {
        pageEl = node;
        break;
      }
      node = node.parentNode;
    }
    if (!pageEl) {
      onSelection?.(null);
      return;
    }
    const page = Number(pageEl.dataset.page || '0');
    const textLayerEl = pageEl.querySelector<HTMLDivElement>('.textLayer');
    if (!textLayerEl) {
      onSelection?.(null);
      return;
    }
    const layout = buildPageText(textLayerEl);
    // 选区文本可能跨多 span；用 range 计算该选区在拼接文本中的起始偏移
    // 通过比较 range.startContainer 与 spans 列表
    const startSpan = layout.spans.find((s) => s.node === range.startContainer);
    if (!startSpan) {
      onSelection?.(null);
      return;
    }
    const selectionStart = startSpan.start + range.startOffset;
    // occurrenceIndex = 选区起点之前，相同 selectionText 在 fullText 中出现的次数
    let occurrenceIndex = 0;
    let from = 0;
    while (true) {
      const idx = layout.fullText.indexOf(text, from);
      if (idx === -1 || idx >= selectionStart) break;
      occurrenceIndex++;
      from = idx + Math.max(1, text.length);
    }
    onSelection?.({
      page,
      text,
      occurrenceIndex,
      anchorX: e.clientX,
      anchorY: e.clientY,
    });
  };

  const annotationsByPage = useMemo(() => {
    const map: Record<number, Annotation[]> = {};
    if (annotations) {
      for (const a of annotations) {
        (map[a.page] = map[a.page] || []).push(a);
      }
    }
    return map;
  }, [annotations]);

  if (phase === 'loading') {
    return (
      <div className={className} style={{ ...style, color: C.muted, padding: 24, textAlign: 'center' }}>
        PDF 加载中…
      </div>
    );
  }

  if (phase === 'error') {
    return (
      <div className={className} style={{ ...style, color: C.errText, padding: 24, textAlign: 'center' }}>
        PDF 加载失败{errorMsg ? `（${errorMsg}）` : ''}
      </div>
    );
  }

  if (!pdfDoc) return null;

  return (
    <div
      ref={assignScrollRef}
      className={`pdf-js-viewer ${className ?? ''}`.trim()}
      style={{
        height: '100%',
        overflow: 'auto',
        background: C.bg,
        ...style,
      }}
      onMouseUp={handleMouseUp}
    >
      <div className="pdf-js-viewer__pages">
        {Array.from({ length: numPages }, (_, i) => {
          const pageNumber = i + 1;
          const size = layoutMetrics.sizes[i];
          // 溯源/译文联动的目标页始终渲染，避免滚动到位前拿不到文本层。
          const isHighlightTarget = highlight?.page === pageNumber;
          const shouldRender =
            isHighlightTarget ||
            (pageNumber >= visibleRange.start && pageNumber <= visibleRange.end);

          if (!shouldRender) {
            return (
              <PdfPagePlaceholder
                key={`${url}-p${pageNumber}`}
                pageNumber={pageNumber}
                size={size}
                scale={scale}
              />
            );
          }
          // key 不含 scale：缩放时复用同一实例重绘当前页，不再整本卸载重建。
          return (
            <PdfPageView
              key={`${url}-p${pageNumber}`}
              pdf={pdfDoc}
              pageNumber={pageNumber}
              scale={scale}
              initialSize={size}
              onSizeMeasured={handleSizeMeasured}
              annotations={annotationsByPage[pageNumber] || []}
              onAnnotationClick={onAnnotationClick}
              highlightText={isHighlightTarget ? highlight.text : null}
            />
          );
        })}
      </div>
    </div>
  );
}

/** 颜色 token 提供给上层使用 */
export const ANNOTATION_COLORS: AnnotationColor[] = [
  'yellow',
  'green',
  'blue',
  'red',
  'purple',
  'gray',
];

export const ANNOTATION_COLOR_LABELS: Record<AnnotationColor, string> = {
  yellow: '黄 · 重点',
  green: '绿 · 同意',
  blue: '蓝 · 方法',
  red: '红 · 疑问',
  purple: '紫 · 引用候选',
  gray: '灰 · 其他',
};

export const ANNOTATION_COLOR_CSS: Record<AnnotationColor, string> = {
  yellow: 'rgba(255, 226, 109, 0.85)',
  green: 'rgba(134, 239, 172, 0.85)',
  blue: 'rgba(147, 197, 253, 0.85)',
  red: 'rgba(252, 165, 165, 0.85)',
  purple: 'rgba(216, 180, 254, 0.85)',
  gray: 'rgba(212, 212, 212, 0.85)',
};
