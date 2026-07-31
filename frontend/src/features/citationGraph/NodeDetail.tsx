// 节点详情侧栏。关键是「为什么连在一起」那一段：把每条边翻译成人话，
// 用户不用猜连线含义 —— 这是"关联不清晰"最直接的解药。
import { useMemo, useState } from 'react';
import {
  BookOpen, ChevronDown, ChevronUp, ExternalLink, FileText, Network, Plus, X,
} from 'lucide-react';

import { C } from '../../theme/colors';
import type { CitationEdge, CitationNode } from '../../types';
import { GC, RELATION_LABEL, shortTitle } from './model';

interface Props {
  node: CitationNode;
  edges: CitationEdge[];
  nodeById: Map<string, CitationNode>;
  isSeed: boolean;
  added: boolean;
  busy: boolean;
  marked: boolean;
  onClose: () => void;
  onOpenReader: (paperId: string) => void;
  onAdd: (n: CitationNode) => void;
  onExpand: (id: string) => void;
  onCollapse: (id: string) => void;
  onToggleMark: (id: string) => void;
  onFocus: (id: string) => void;
}

interface Relationship {
  other: CitationNode;
  kind: 'reference' | 'citation' | 'related' | 'similar';
  detail: string;
  weight: number;
}

export function NodeDetail(p: Props) {
  const { node } = p;
  const [showAbstract, setShowAbstract] = useState(false);

  const rels = useMemo<Relationship[]>(() => {
    const out: Relationship[] = [];
    for (const e of p.edges) {
      const isSource = e.source === node.openalex_id;
      const isTarget = e.target === node.openalex_id;
      if (!isSource && !isTarget) continue;
      const other = p.nodeById.get(isSource ? e.target : e.source);
      if (!other) continue;
      if (e.type === 'similar') {
        const bits: string[] = [];
        if ((e.coupling ?? 0) > 0) bits.push('共享参考文献');
        if ((e.cocitation ?? 0) > 0) bits.push(`被同 ${e.cocitation} 篇一起引用`);
        out.push({
          other, kind: 'similar',
          detail: `${bits.join(' · ') || '内容相近'}（相似度 ${(e.weight ?? 0).toFixed(2)}）`,
          weight: e.weight ?? 0,
        });
      } else if (e.type === 'related') {
        out.push({ other, kind: 'related', detail: 'OpenAlex 推荐的相似工作', weight: 0.2 });
      } else {
        // reference / citation 边方向：source 引用 target
        out.push({
          other,
          kind: isSource ? 'reference' : 'citation',
          detail: isSource ? '本篇引用了它' : '它引用了本篇',
          weight: 1,
        });
      }
    }
    return out.sort((a, b) => b.weight - a.weight);
  }, [p.edges, p.nodeById, node.openalex_id]);

  const relationTags = node.relations?.length ? node.relations : [node.relation];

  return (
    <aside style={panel}>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8, marginBottom: 10 }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginBottom: 6 }}>
            {relationTags.map((r) => (
              <span key={r} style={{ ...tag, ...(r === 'seed' ? { borderColor: GC.seed, color: GC.seed } : null) }}>
                {RELATION_LABEL[r] || r}
              </span>
            ))}
            {node.in_library && <span style={{ ...tag, borderColor: GC.inLibraryRing, color: GC.inLibraryRing }}>已在库</span>}
          </div>
          <h2 style={{ fontSize: 14.5, fontWeight: 650, color: C.text, lineHeight: 1.45, margin: 0 }}>
            {node.title}
          </h2>
        </div>
        <button onClick={p.onClose} style={iconBtn} title="关闭">
          <X size={14} />
        </button>
      </div>

      <div style={{ fontSize: 12, color: C.muted, lineHeight: 1.6, marginBottom: 10 }}>
        {node.authors.slice(0, 6).join(', ')}
        {node.authors.length > 6 ? ' 等' : ''}
        {node.venue ? <div style={{ fontStyle: 'italic', marginTop: 2 }}>{node.venue}</div> : null}
      </div>

      <div style={statRow}>
        <Stat label="年份" value={node.year ? String(node.year) : '—'} />
        <Stat label="被引" value={String(node.cited_by_count)} />
        <Stat label="参考文献" value={node.ref_count ? String(node.ref_count) : '—'} />
      </div>

      {node.abstract && (
        <div style={{ marginBottom: 12 }}>
          <button onClick={() => setShowAbstract((v) => !v)} style={linkBtn}>
            <FileText size={12} /> 摘要 {showAbstract ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
          </button>
          {showAbstract && (
            <p style={{ fontSize: 12, color: C.textSecondary, lineHeight: 1.65, margin: '6px 0 0' }}>
              {node.abstract}
            </p>
          )}
        </div>
      )}

      {/* 动作 */}
      <div style={{ display: 'grid', gap: 6, marginBottom: 14 }}>
        {node.in_library && node.paper_id ? (
          <button style={primaryBtn} onClick={() => p.onOpenReader(node.paper_id!)}>
            <BookOpen size={14} /> 在阅读器打开
          </button>
        ) : p.added ? (
          <div style={{ ...noteBox, color: GC.inLibraryRing, borderColor: GC.inLibraryRing }}>✓ 已加入文献库（下载中）</div>
        ) : (
          <button style={{ ...primaryBtn, opacity: p.busy ? 0.6 : 1 }} disabled={p.busy} onClick={() => p.onAdd(node)}>
            <Plus size={14} /> 加入文献库并下载
          </button>
        )}

        {p.isSeed ? (
          node.relation !== 'seed' && (
            <button style={ghostBtn} onClick={() => p.onCollapse(node.openalex_id)}>
              <Network size={14} /> 收起这个展开点
            </button>
          )
        ) : (
          <button style={ghostBtn} onClick={() => p.onExpand(node.openalex_id)} title="也可以在图上双击这个节点">
            <Network size={14} /> 展开它的引文网络
          </button>
        )}

        {!node.in_library && (
          <button style={ghostBtn} onClick={() => p.onToggleMark(node.openalex_id)}>
            {p.marked ? '取消选择' : '加入多选（批量入库）'}
          </button>
        )}

        <div style={{ display: 'flex', gap: 6 }}>
          {node.oa_url && (
            <a href={node.oa_url} target="_blank" rel="noreferrer" style={{ ...ghostBtn, flex: 1, textDecoration: 'none' }}>
              <ExternalLink size={12} /> 开放全文
            </a>
          )}
          {node.doi && (
            <a href={`https://doi.org/${node.doi}`} target="_blank" rel="noreferrer" style={{ ...ghostBtn, flex: 1, textDecoration: 'none' }}>
              <ExternalLink size={12} /> DOI
            </a>
          )}
        </div>
      </div>

      {/* 为什么连在一起 */}
      <div style={{ fontSize: 12, fontWeight: 600, color: C.text, marginBottom: 8 }}>
        关联 {rels.length} 条
      </div>
      {rels.length === 0 ? (
        <div style={{ fontSize: 12, color: C.placeholder }}>这个节点在当前网络中没有连线。</div>
      ) : (
        <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 6 }}>
          {rels.slice(0, 40).map((r, i) => (
            <li key={`${r.other.openalex_id}-${r.kind}-${i}`}>
              <button style={relItem} onClick={() => p.onFocus(r.other.openalex_id)} title={r.other.title}>
                <span style={{ ...kindDot, background: KIND_COLOR[r.kind] }} />
                <span style={{ minWidth: 0 }}>
                  <span style={{ display: 'block', color: C.textSecondary, fontSize: 12, lineHeight: 1.4 }}>
                    {shortTitle(r.other.title, 60)}
                  </span>
                  <span style={{ display: 'block', color: C.placeholder, fontSize: 11, marginTop: 2 }}>
                    {r.detail}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}

const KIND_COLOR: Record<Relationship['kind'], string> = {
  reference: '#71717a',
  citation: '#a1a1aa',
  related: GC.edgeSimilar,
  similar: GC.match,
};

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div style={{ fontSize: 10.5, color: C.placeholder }}>{label}</div>
      <div style={{ fontSize: 13, color: C.text, fontWeight: 600 }}>{value}</div>
    </div>
  );
}

const panel: React.CSSProperties = {
  width: 340, flexShrink: 0, borderLeft: `1px solid ${C.border}`,
  background: C.panel, padding: 16, overflowY: 'auto',
};
const tag: React.CSSProperties = {
  fontSize: 10.5, padding: '2px 7px', borderRadius: 999,
  border: `1px solid ${C.border}`, color: C.muted,
};
const statRow: React.CSSProperties = {
  display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8,
  padding: '10px 0', borderTop: `1px solid ${C.border}`, borderBottom: `1px solid ${C.border}`,
  marginBottom: 12,
};
const primaryBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 6, justifyContent: 'center',
  padding: '8px 12px', borderRadius: 8, border: 'none',
  background: C.accentBtn, color: C.accentBtnText, fontSize: 13, fontWeight: 600, cursor: 'pointer',
};
const ghostBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 6, justifyContent: 'center',
  padding: '7px 12px', borderRadius: 8, border: `1px solid ${C.border}`,
  background: 'transparent', color: C.textSecondary, fontSize: 12.5, cursor: 'pointer',
};
const linkBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 5, padding: 0,
  border: 'none', background: 'transparent', color: C.muted, fontSize: 12, cursor: 'pointer',
};
const noteBox: React.CSSProperties = {
  padding: '8px 12px', borderRadius: 8, border: `1px solid ${C.border}`,
  fontSize: 12.5, textAlign: 'center',
};
const iconBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
  width: 26, height: 26, borderRadius: 6, border: `1px solid ${C.border}`,
  background: 'transparent', color: C.muted, cursor: 'pointer', flexShrink: 0,
};
const relItem: React.CSSProperties = {
  display: 'flex', alignItems: 'flex-start', gap: 8, width: '100%', textAlign: 'left',
  padding: '7px 8px', borderRadius: 8, border: `1px solid transparent`,
  background: C.card, color: 'inherit', cursor: 'pointer',
};
const kindDot: React.CSSProperties = {
  width: 7, height: 7, borderRadius: 4, marginTop: 5, flexShrink: 0,
};
