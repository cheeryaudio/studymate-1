// pdf.js 渲染 PDF 原文 + 文本层（支持划词选中）
import React, { useEffect, useRef, useState } from 'react';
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

// 固定路径 public/pdf.worker.min.mjs，避免 Vite 哈希资源在 nginx 下 MIME/SPA 回退导致 worker 加载失败
GlobalWorkerOptions.workerSrc = `${import.meta.env.BASE_URL}pdf.worker.min.mjs`;

export type PdfJsViewerPhase = 'loading' | 'ready' | 'error';

export interface PdfJsViewerProps {
  url: string;
  credentials?: boolean;
  scale?: number;
  onPhaseChange?: (phase: PdfJsViewerPhase) => void;
  onMouseUp?: () => void;
  contentRef?: React.MutableRefObject<HTMLDivElement | null>;
  className?: string;
  style?: React.CSSProperties;
}

function PdfPageView({
  pdf,
  pageNumber,
  scale,
}: {
  pdf: PDFDocumentProxy;
  pageNumber: number;
  scale: number;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);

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
    })().catch(() => {
      /* 单页失败时忽略，避免整文档中断 */
    });

    return () => {
      cancelled = true;
      renderTask?.cancel();
      textLayer?.cancel();
    };
  }, [pdf, pageNumber, scale]);

  return (
    <div className="pdf-js-viewer__page" ref={wrapRef}>
      <canvas ref={canvasRef} />
      <div className="textLayer" ref={textRef} />
    </div>
  );
}

export function PdfJsViewer({
  url,
  credentials = true,
  scale = 1.35,
  onPhaseChange,
  onMouseUp,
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
      onMouseUp={onMouseUp}
    >
      <div className="pdf-js-viewer__pages">
        {Array.from({ length: numPages }, (_, i) => (
          <PdfPageView key={`${url}-p${i + 1}-s${scale}`} pdf={pdfDoc} pageNumber={i + 1} scale={scale} />
        ))}
      </div>
    </div>
  );
}
