// 引文网络图谱（P1-3，ResearchRabbit / Connected Papers 式）：以一篇文献为种子，
// 用 OpenAlex 拉参考文献/被引/相似工作，D3 力导向图展示；库内绿、库外蓝，
// 库外节点可一键加入文献库（复用下载链路）。
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import * as d3 from 'd3';
import { ArrowLeft, Plus, BookOpen, Loader2, ExternalLink } from 'lucide-react';

import { citationGraphApi, papersApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { CitationGraph, CitationNode } from '../types';
import { C } from '../theme/colors';

type SimNode = CitationNode & d3.SimulationNodeDatum;
type SimLink = d3.SimulationLinkDatum<SimNode> & { type: string };

const RELATION_LABEL: Record<string, string> = {
  seed: '种子文献',
  reference: '参考文献（本文引用）',
  citation: '被引（引用本文）',
  related: '相似工作',
};

// 边按关系着色
const EDGE_COLOR: Record<string, string> = {
  reference: '#6366f1',
  citation: '#10b981',
  related: '#a3a3a3',
};

function nodeRadius(n: CitationNode): number {
  if (n.relation === 'seed') return 16;
  return 6 + Math.min(10, Math.log10((n.cited_by_count || 0) + 1) * 3);
}

function nodeFill(n: CitationNode): string {
  if (n.relation === 'seed') return '#fbbf24'; // 种子金色
  return n.in_library ? '#10b981' : '#3b82f6'; // 库内绿 / 库外蓝
}

export function CitationGraphPage() {
  const { paperId = '' } = useParams();
  const navigate = useNavigate();
  const svgRef = useRef<SVGSVGElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const [graph, setGraph] = useState<CitationGraph | null>(null);
  const [seedTitle, setSeedTitle] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<CitationNode | null>(null);
  const [adding, setAdding] = useState(false);
  // openalex_id -> 已加入（本会话内乐观标记）
  const [addedIds, setAddedIds] = useState<Set<string>>(new Set());

  const load = useCallback(async () => {
    if (!paperId) return;
    setLoading(true);
    setError(null);
    try {
      const [g, p] = await Promise.allSettled([
        citationGraphApi.get(paperId),
        papersApi.getPaper(paperId),
      ]);
      if (p.status === 'fulfilled') setSeedTitle(p.value.title || '');
      if (g.status === 'fulfilled') setGraph(g.value);
      else {
        const msg = (g.reason as { message?: string })?.message || '加载引文图谱失败';
        setError(msg);
      }
    } finally {
      setLoading(false);
    }
  }, [paperId]);

  useEffect(() => {
    void load();
  }, [load]);

  const counts = useMemo(() => {
    const c = { reference: 0, citation: 0, related: 0, inLib: 0 };
    for (const n of graph?.nodes || []) {
      if (n.relation === 'reference') c.reference++;
      else if (n.relation === 'citation') c.citation++;
      else if (n.relation === 'related') c.related++;
      if (n.in_library) c.inLib++;
    }
    return c;
  }, [graph]);

  // D3 力导向渲染
  useEffect(() => {
    const wrapper = wrapRef.current;
    const svgEl = svgRef.current;
    if (!wrapper || !svgEl || !graph) return;

    const width = wrapper.clientWidth;
    const height = wrapper.clientHeight;
    const svg = d3.select(svgEl);
    svg.selectAll('*').remove();
    svg.attr('width', width).attr('height', height).style('cursor', 'grab');

    const root = svg.append('g');

    const simNodes: SimNode[] = [graph.seed, ...graph.nodes].map((n) => ({ ...n }));
    const byId = new Map(simNodes.map((n) => [n.openalex_id, n]));
    const simLinks: SimLink[] = (graph.edges || [])
      .filter((e) => byId.has(e.source) && byId.has(e.target))
      .map((e) => ({ source: e.source, target: e.target, type: e.type }));

    // 箭头
    const defs = svg.append('defs');
    for (const [t, col] of Object.entries(EDGE_COLOR)) {
      defs
        .append('marker')
        .attr('id', `arrow-${t}`)
        .attr('viewBox', '0 -5 10 10')
        .attr('refX', 18)
        .attr('refY', 0)
        .attr('markerWidth', 5)
        .attr('markerHeight', 5)
        .attr('orient', 'auto')
        .append('path')
        .attr('d', 'M0,-5L10,0L0,5')
        .attr('fill', col)
        .attr('opacity', 0.6);
    }

    const link = root
      .append('g')
      .selectAll('line')
      .data(simLinks)
      .join('line')
      .attr('stroke', (d) => EDGE_COLOR[d.type] || '#666')
      .attr('stroke-opacity', 0.35)
      .attr('stroke-width', 1)
      .attr('marker-end', (d) => `url(#arrow-${d.type})`);

    const node = root
      .append('g')
      .selectAll<SVGCircleElement, SimNode>('circle')
      .data(simNodes)
      .join('circle')
      .attr('r', (d) => nodeRadius(d))
      .attr('fill', (d) => nodeFill(d))
      .attr('stroke', '#000')
      .attr('stroke-width', 1.5)
      .style('cursor', 'pointer')
      .on('click', (_e, d) => setSelected(d));

    const label = root
      .append('g')
      .selectAll<SVGTextElement, SimNode>('text')
      .data(simNodes)
      .join('text')
      .text((d) => (d.relation === 'seed' ? (d.title || '').slice(0, 40) : ''))
      .attr('font-size', 11)
      .attr('fill', C.textSecondary)
      .attr('dx', 18)
      .attr('dy', 4)
      .style('pointer-events', 'none');

    node.append('title').text((d) => `${d.title}\n${RELATION_LABEL[d.relation]} · 被引 ${d.cited_by_count}`);

    const sim = d3
      .forceSimulation<SimNode>(simNodes)
      .force(
        'link',
        d3.forceLink<SimNode, SimLink>(simLinks).id((d) => d.openalex_id).distance(70).strength(0.5),
      )
      .force('charge', d3.forceManyBody().strength(-220))
      .force('center', d3.forceCenter(width / 2, height / 2))
      .force('collide', d3.forceCollide<SimNode>().radius((d) => nodeRadius(d) + 6));

    // 种子钉在中心
    const seed = byId.get(graph.seed_id);
    if (seed) {
      seed.fx = width / 2;
      seed.fy = height / 2;
    }

    sim.on('tick', () => {
      link
        .attr('x1', (d) => (d.source as SimNode).x ?? 0)
        .attr('y1', (d) => (d.source as SimNode).y ?? 0)
        .attr('x2', (d) => (d.target as SimNode).x ?? 0)
        .attr('y2', (d) => (d.target as SimNode).y ?? 0);
      node.attr('cx', (d) => d.x ?? 0).attr('cy', (d) => d.y ?? 0);
      label.attr('x', (d) => d.x ?? 0).attr('y', (d) => d.y ?? 0);
    });

    const drag = d3
      .drag<SVGCircleElement, SimNode>()
      .on('start', (event, d) => {
        if (!event.active) sim.alphaTarget(0.3).restart();
        d.fx = d.x;
        d.fy = d.y;
      })
      .on('drag', (event, d) => {
        d.fx = event.x;
        d.fy = event.y;
      })
      .on('end', (event, d) => {
        if (!event.active) sim.alphaTarget(0);
        if (d.relation !== 'seed') {
          d.fx = null;
          d.fy = null;
        }
      });
    node.call(drag);

    const zoom = d3
      .zoom<SVGSVGElement, unknown>()
      .scaleExtent([0.2, 4])
      .on('zoom', (event) => root.attr('transform', event.transform.toString()));
    svg.call(zoom);

    return () => {
      sim.stop();
    };
  }, [graph]);

  const addToLibrary = async (n: CitationNode) => {
    setAdding(true);
    try {
      await citationGraphApi.add({
        title: n.title,
        doi: n.doi,
        openalex_id: n.openalex_id,
        year: n.year,
        authors: n.authors,
      });
      setAddedIds((prev) => new Set(prev).add(n.openalex_id));
      toast.success('已加入文献库并开始下载');
    } catch (e) {
      const msg = (e as { message?: string })?.message || '加入失败';
      toast.error(msg);
    } finally {
      setAdding(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {/* 头 */}
      {/* 右侧 44px：收起态的侧栏把手贴在视口右缘，否则会压住最右侧的图例计数 */}
      <div style={{ padding: '14px 44px 14px 20px', borderBottom: `1px solid ${C.border}`, display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <button onClick={() => navigate(-1)} style={ghostBtn}>
          <ArrowLeft size={14} /> 返回
        </button>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 15, fontWeight: 700, color: C.text }}>引文网络图谱</div>
          <div style={{ fontSize: 12, color: C.muted, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 600 }}>
            {seedTitle || paperId}
          </div>
        </div>
        {graph && (
          <div style={{ marginLeft: 'auto', display: 'flex', gap: 14, fontSize: 12, color: C.muted }}>
            <Legend color="#6366f1" label={`参考 ${counts.reference}`} />
            <Legend color="#10b981" label={`被引 ${counts.citation}`} />
            <Legend color="#a3a3a3" label={`相似 ${counts.related}`} />
            <Legend color="#10b981" label={`库内 ${counts.inLib}`} ring />
            <Legend color="#3b82f6" label="库外" />
          </div>
        )}
      </div>

      <div style={{ flex: 1, display: 'flex', minHeight: 0 }}>
        {/* 图 */}
        <div ref={wrapRef} style={{ flex: 1, position: 'relative', background: C.bg }}>
          {loading && <Centered><Loader2 size={20} style={{ animation: 'spin 1s linear infinite' }} /> &nbsp;正在从 OpenAlex 拉取引文网络…</Centered>}
          {error && !loading && (
            <Centered>
              <div style={{ textAlign: 'center', color: C.muted, maxWidth: 420 }}>
                <div style={{ marginBottom: 8 }}>{error}</div>
                <div style={{ fontSize: 12 }}>该文献可能缺少 DOI 或未被 OpenAlex 收录。</div>
              </div>
            </Centered>
          )}
          <svg ref={svgRef} style={{ width: '100%', height: '100%', display: loading || error ? 'none' : 'block' }} />
        </div>

        {/* 详情侧栏 */}
        {selected && (
          <div style={{ width: 320, flexShrink: 0, borderLeft: `1px solid ${C.border}`, background: C.panel, padding: 16, overflowY: 'auto' }}>
            <div style={{ fontSize: 11, color: C.muted, marginBottom: 4 }}>{RELATION_LABEL[selected.relation]}</div>
            <div style={{ fontSize: 14, fontWeight: 600, color: C.text, lineHeight: 1.4, marginBottom: 8 }}>{selected.title}</div>
            <div style={{ fontSize: 12, color: C.muted, lineHeight: 1.5, marginBottom: 4 }}>
              {selected.authors.slice(0, 5).join(', ')}
              {selected.authors.length > 5 ? ' 等' : ''}
            </div>
            <div style={{ fontSize: 12, color: C.muted, marginBottom: 12 }}>
              {selected.year ? `${selected.year} · ` : ''}被引 {selected.cited_by_count}
              {selected.doi ? (
                <>
                  {' · '}
                  <a href={`https://doi.org/${selected.doi}`} target="_blank" rel="noreferrer" style={{ color: C.accent }}>
                    DOI <ExternalLink size={10} style={{ display: 'inline', verticalAlign: 'middle' }} />
                  </a>
                </>
              ) : null}
            </div>
            {selected.in_library && selected.paper_id ? (
              <button style={primaryBtn} onClick={() => navigate(`/papers/${selected.paper_id}/read`)}>
                <BookOpen size={14} /> 在阅读器打开
              </button>
            ) : selected.relation === 'seed' ? null : addedIds.has(selected.openalex_id) ? (
              <div style={{ fontSize: 12, color: C.ok }}>✓ 已加入文献库（下载中）</div>
            ) : (
              <button style={{ ...primaryBtn, opacity: adding ? 0.6 : 1 }} disabled={adding} onClick={() => addToLibrary(selected)}>
                {adding ? <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> : <Plus size={14} />} 加入文献库并下载
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function Legend({ color, label, ring }: { color: string; label: string; ring?: boolean }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
      <span style={{ width: 10, height: 10, borderRadius: 5, background: ring ? 'transparent' : color, border: ring ? `2px solid ${color}` : 'none' }} />
      {label}
    </span>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', color: C.muted, fontSize: 13 }}>
      {children}
    </div>
  );
}

const ghostBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 11px',
  borderRadius: 8, border: `1px solid ${C.border}`, background: 'transparent', color: C.text, fontSize: 13, cursor: 'pointer',
};
const primaryBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 6, padding: '8px 14px',
  borderRadius: 8, border: 'none', background: C.accentBtn, color: C.accentBtnText, fontSize: 13, fontWeight: 600, cursor: 'pointer', width: '100%', justifyContent: 'center',
};
