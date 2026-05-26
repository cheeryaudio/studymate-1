// pdf.js 渲染 PDF 原文 + 文本层（支持划词选中）+ 标注高亮叠加层
import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  getDocument,
  GlobalWorkerOptions,
  setLayerDimensions,
  TextLayer,
  type PDFDocumentProxy,
  type PDFPageProxy,
} from 'pdfjs-dist';

import '../styles/pdf-viewer.css';
import { C } from '../theme/colors';
import type { Annotation, AnnotationColor } from '../types';

// 固定路径 public/pdf.worker.min.mjs，避免 Vite 哈希资源在 nginx 下 MIME/SPA 回退导致 worker 加载失败
GlobalWorkerOptions.workerSrc = `${import.meta.env.BASE_URL}pdf.worker.min.mjs`;

export type PdfJsViewerPhase = 'loading' | 'ready' | 'error';

export interface PdfSelectionInfo {
  page: number;
  text: string;
  occurrenceIndex: number;
  /** 选区的视口坐标（用于浮窗定位） */
  anchorX: number;
  anchorY: number;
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

function PdfPageView({
  pdf,
  pageNumber,
  scale,
  annotations,
  onAnnotationClick,
}: {
  pdf: PDFDocumentProxy;
  pageNumber: number;
  scale: number;
  annotations: Annotation[];
  onAnnotationClick?: (a: Annotation) => void;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const annotLayerRef = useRef<HTMLDivElement>(null);
  const [textLayerReady, setTextLayerReady] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let renderTask: { cancel: () => void; promise: Promise<void> } | null = null;
    let textLayer: TextLayer | null = null;

    void (async () => {
      const page: PDFPageProxy = await pdf.getPage(pageNumber);
      if (cancelled) return;

      const viewport = page.getViewport({ scale });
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
      setTextLayerReady((v) => v + 1);
    })().catch(() => {
      /* 单页失败时忽略 */
    });

    return () => {
      cancelled = true;
      renderTask?.cancel();
      textLayer?.cancel();
    };
  }, [pdf, pageNumber, scale]);

  // 重绘高亮叠加层
  useEffect(() => {
    const textEl = textRef.current;
    const annotEl = annotLayerRef.current;
    const wrap = wrapRef.current;
    if (!textEl || !annotEl || !wrap) return;
    annotEl.innerHTML = '';
    if (!annotations.length) return;
    if (!textLayerReady) return;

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
  }, [annotations, textLayerReady, scale, onAnnotationClick]);

  return (
    <div className="pdf-js-viewer__page" ref={wrapRef} data-page={pageNumber}>
      <canvas ref={canvasRef} />
      <div className="textLayer" ref={textRef} />
      <div className="pdf-annot-layer" ref={annotLayerRef} />
    </div>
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
  contentRef,
  className,
  style,
}: PdfJsViewerProps) {
  const [phase, setPhase] = useState<PdfJsViewerPhase>('loading');
  const [pdfDoc, setPdfDoc] = useState<PDFDocumentProxy | null>(null);
  const [numPages, setNumPages] = useState(0);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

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
    if (contentRef) contentRef.current = el;
  };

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
        {Array.from({ length: numPages }, (_, i) => (
          <PdfPageView
            key={`${url}-p${i + 1}-s${scale}`}
            pdf={pdfDoc}
            pageNumber={i + 1}
            scale={scale}
            annotations={annotationsByPage[i + 1] || []}
            onAnnotationClick={onAnnotationClick}
          />
        ))}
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
