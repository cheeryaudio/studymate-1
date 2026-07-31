// 种子解析可信度提示。老实现标题搜索直接取第一条，整张图可能画的是别的论文而用户毫不知情。
// 现在：低置信度就明说，并把候选摆出来让用户改选。
import { useState } from 'react';
import { AlertTriangle, ChevronDown } from 'lucide-react';

import { C } from '../../theme/colors';
import type { SeedCandidate } from '../../types';
import { shortTitle } from './model';

interface Props {
  confidence: number;
  resolvedBy: string;
  candidates: SeedCandidate[];
  onPick: (openalexId: string) => void;
}

export function SeedBanner({ confidence, resolvedBy, candidates, onPick }: Props) {
  const [open, setOpen] = useState(false);
  if (resolvedBy !== 'title' || confidence >= 0.62) return null;

  return (
    <div style={box}>
      <AlertTriangle size={14} style={{ color: '#fbbf24', flexShrink: 0, marginTop: 1 }} />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: 12.5, color: C.text }}>
          这篇没有 DOI，是按标题在 OpenAlex 里搜到的，相似度只有 {(confidence * 100).toFixed(0)}%——
          图里的关系可能不属于你这篇论文。
        </div>
        {candidates.length > 0 && (
          <>
            <button onClick={() => setOpen((v) => !v)} style={toggle}>
              换一篇作为种子 <ChevronDown size={12} style={{ transform: open ? 'rotate(180deg)' : undefined }} />
            </button>
            {open && (
              <div style={{ display: 'grid', gap: 4, marginTop: 6 }}>
                {candidates.map((c) => (
                  <button key={c.openalex_id} onClick={() => onPick(c.openalex_id)} style={item} title={c.title}>
                    <span style={{ color: C.textSecondary }}>{shortTitle(c.title, 78)}</span>
                    <span style={{ color: C.placeholder, fontSize: 11 }}>
                      {c.year ?? '—'} · 被引 {c.cited_by_count} · 匹配 {(c.score * 100).toFixed(0)}%
                    </span>
                  </button>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

const box: React.CSSProperties = {
  display: 'flex', gap: 8, alignItems: 'flex-start',
  padding: '10px 14px', borderBottom: `1px solid ${C.border}`,
  background: 'rgba(251,191,36,0.06)',
};
const toggle: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 4, marginTop: 4, padding: 0,
  border: 'none', background: 'transparent', color: C.muted, fontSize: 12, cursor: 'pointer',
};
const item: React.CSSProperties = {
  display: 'grid', gap: 2, textAlign: 'left', padding: '6px 9px',
  borderRadius: 7, border: `1px solid ${C.border}`, background: C.card,
  fontSize: 12, cursor: 'pointer',
};
