// 轻量 Markdown：换行、**粗体**、`行内代码`、```代码块```（无外部依赖）。
import React from 'react';

import { C } from '../theme/colors';

function parseBoldSegment(text: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const re = /\*\*(.+?)\*\*/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) {
      nodes.push(
        <span key={`${keyPrefix}-t${k++}`}>{text.slice(last, m.index)}</span>,
      );
    }
    nodes.push(<strong key={`${keyPrefix}-b${k++}`}>{m[1]}</strong>);
    last = m.index + m[0].length;
  }
  if (last < text.length) {
    nodes.push(<span key={`${keyPrefix}-t${k++}`}>{text.slice(last)}</span>);
  }
  if (nodes.length === 0) {
    nodes.push(<span key={`${keyPrefix}-e`}>{text}</span>);
  }
  return nodes;
}

function lineToNodes(line: string, keyPrefix: string): React.ReactNode {
  const parts: React.ReactNode[] = [];
  let remaining = line;
  let k = 0;
  while (remaining.length > 0) {
    const i = remaining.indexOf('`');
    if (i === -1) {
      parts.push(...parseBoldSegment(remaining, `${keyPrefix}-b${k++}`));
      break;
    }
    if (i > 0) {
      parts.push(...parseBoldSegment(remaining.slice(0, i), `${keyPrefix}-b${k++}`));
    }
    remaining = remaining.slice(i + 1);
    const j = remaining.indexOf('`');
    if (j === -1) {
      parts.push(
        <code key={`${keyPrefix}-c${k++}`} style={{ fontFamily: 'monospace' }}>
          {remaining}
        </code>,
      );
      break;
    }
    parts.push(
      <code key={`${keyPrefix}-c${k++}`} style={{ fontFamily: 'monospace' }}>
        {remaining.slice(0, j)}
      </code>,
    );
    remaining = remaining.slice(j + 1);
  }
  return <>{parts}</>;
}

export function renderMarkdown(text: string): React.ReactElement {
  const segments = text.split('```');
  const out: React.ReactNode[] = [];
  for (let i = 0; i < segments.length; i++) {
    if (i % 2 === 1) {
      let code = segments[i];
      const nl = code.indexOf('\n');
      if (nl !== -1) {
        const first = code.slice(0, nl).trim();
        if (/^[\w-]+$/.test(first)) {
          code = code.slice(nl + 1);
        }
      }
      out.push(
        <pre
          key={`md-pre-${i}`}
          style={{
            margin: '8px 0',
            padding: 12,
            borderRadius: 8,
            background: C.bg,
            border: `1px solid ${C.border}`,
            overflow: 'auto',
            fontSize: 13,
            fontFamily: 'ui-monospace, monospace',
          }}
        >
          {code.replace(/\n$/, '')}
        </pre>,
      );
    } else {
      const lines = segments[i].split('\n');
      lines.forEach((line, li) => {
        out.push(
          <React.Fragment key={`md-fr-${i}-${li}`}>
            {li > 0 ? <br /> : null}
            {lineToNodes(line, `md-${i}-${li}`)}
          </React.Fragment>,
        );
      });
    }
  }
  return <div style={{ wordBreak: 'break-word' }}>{out}</div>;
}
