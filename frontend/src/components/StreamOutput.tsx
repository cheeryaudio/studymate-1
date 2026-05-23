// 复用：Markdown 流式展示 + 光标。
import React from 'react';

import { C } from '../theme/colors';
import { renderMarkdown } from '../utils/renderMarkdown';

export interface StreamOutputProps {
  content: string;
  streamingContent?: string;
  isStreaming: boolean;
  placeholder?: string;
  minHeight?: number;
  /** true：独立面板样式；false：嵌入气泡内仅内容区 */
  boxed?: boolean;
}

export function StreamOutput({
  content,
  streamingContent = '',
  isStreaming,
  placeholder = '暂无输出',
  minHeight = 120,
  boxed = true,
}: StreamOutputProps) {
  const stream = streamingContent ?? '';
  const idle = !content && !stream && !isStreaming;
  const accent = `var(--color-accent, ${C.accent})`;

  let inner: React.ReactNode;
  if (idle) {
    inner = (
      <span style={{ color: `var(--text-muted, ${C.muted})`, fontStyle: 'italic' }}>
        {placeholder}
      </span>
    );
  } else {
    inner = (
      <>
        {content || stream ? renderMarkdown(content + stream) : null}
        {isStreaming ? (
          <span
            style={{
              display: 'inline-block',
              width: 8,
              height: '1.1em',
              marginLeft: 2,
              verticalAlign: 'text-bottom',
              background: accent,
              animation: 'sm-stream-caret 1s step-end infinite',
            }}
          />
        ) : null}
        <style>{`
          @keyframes sm-stream-caret { 50% { opacity: 0.15; } }
        `}</style>
      </>
    );
  }

  if (!boxed) {
    return (
      <div style={{ fontSize: 14, lineHeight: 1.55, color: C.text }}>{inner}</div>
    );
  }

  return (
    <div
      style={{
        marginTop: 16,
        background: `var(--bg-primary, ${C.bg})`,
        borderRadius: 'var(--radius, 10px)',
        padding: 16,
        minHeight,
        maxHeight: 420,
        overflowY: 'auto',
        border: `1px solid var(--border, ${C.border})`,
        color: C.text,
        fontSize: 14,
        lineHeight: 1.55,
      }}
    >
      {inner}
    </div>
  );
}
