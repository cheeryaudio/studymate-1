// 已下载文献的 PDF 全屏预览（pdf.js 原文渲染）
import { useState } from 'react';

import { getPaperPdfUrl } from '../api/client';
import { PdfJsViewer } from './PdfJsViewer';
import type { Paper } from '../types';
import { C } from '../theme/colors';

export interface PdfModalProps {
  paper: Paper;
  onClose: () => void;
}

export default function PdfModal({ paper, onClose }: PdfModalProps) {
  const [scale, setScale] = useState(1.2);
  const pdfUrl = getPaperPdfUrl(paper.id);

  const arxivAbs =
    paper.arxiv_id != null && String(paper.arxiv_id).trim()
      ? `https://arxiv.org/abs/${encodeURIComponent(String(paper.arxiv_id).replace(/^arXiv:/i, '').trim())}`
      : null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="pdf-modal-title"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1000,
        background: 'rgba(0,0,0,0.7)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 16,
        boxSizing: 'border-box',
      }}
      onClick={onClose}
    >
      <div
        style={{
          width: '90vw',
          height: '90vh',
          margin: 'auto',
          background: `var(--bg-secondary, ${C.panel})`,
          borderRadius: 'var(--radius, 12px)',
          border: `1px solid ${C.border}`,
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          boxSizing: 'border-box',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          style={{
            flexShrink: 0,
            display: 'flex',
            alignItems: 'center',
            gap: 12,
            padding: '10px 14px',
            borderBottom: `1px solid ${C.border}`,
            minHeight: 48,
          }}
        >
          <h2
            id="pdf-modal-title"
            title={paper.title}
            style={{
              margin: 0,
              flex: 1,
              fontSize: 15,
              fontWeight: 600,
              color: C.text,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {paper.title || '(无标题)'}
          </h2>
          <button
            type="button"
            onClick={() => setScale((s) => Math.max(0.7, s - 0.15))}
            style={toolbarBtn()}
            title="缩小"
          >
            −
          </button>
          <span style={{ color: C.muted, fontSize: 12 }}>{Math.round(scale * 100)}%</span>
          <button
            type="button"
            onClick={() => setScale((s) => Math.min(2.5, s + 0.15))}
            style={toolbarBtn()}
            title="放大"
          >
            +
          </button>
          {arxivAbs ? (
            <a
              href={arxivAbs}
              target="_blank"
              rel="noopener noreferrer"
              style={{ color: C.accent, fontSize: 13, textDecoration: 'none', flexShrink: 0 }}
            >
              在 arXiv 打开
            </a>
          ) : null}
          <button type="button" onClick={onClose} style={toolbarBtn()}>
            关闭
          </button>
        </div>
        <div style={{ flex: 1, minHeight: 0 }}>
          <PdfJsViewer url={pdfUrl} scale={scale} credentials />
        </div>
      </div>
    </div>
  );
}

function toolbarBtn(): React.CSSProperties {
  return {
    flexShrink: 0,
    border: `1px solid ${C.border}`,
    background: C.card,
    color: C.muted,
    borderRadius: 8,
    padding: '6px 12px',
    cursor: 'pointer',
    fontSize: 14,
  };
}
