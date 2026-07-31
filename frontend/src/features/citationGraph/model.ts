// 引文图谱的纯数据层：视觉编码、筛选、邻接索引。无 React、无 D3 副作用，便于单测。
import { interpolateRgb, scaleSqrt } from 'd3';

import type { CitationEdge, CitationGraph, CitationNode } from '../../types';

export type LayoutMode = 'cluster' | 'timeline' | 'flow';

export const LAYOUT_LABEL: Record<LayoutMode, string> = {
  cluster: '主题聚类',
  timeline: '时间轴',
  flow: '引用流向',
};

export const LAYOUT_HINT: Record<LayoutMode, string> = {
  cluster: '按内容相似度聚成主题团，越近越像',
  timeline: '横轴＝发表年份，看领域怎么演进',
  flow: '左＝本文引用的，右＝引用本文的',
};

export const RELATION_LABEL: Record<string, string> = {
  seed: '种子文献',
  reference: '参考文献（本文引用）',
  citation: '被引（引用本文）',
  related: '相似工作（OpenAlex 推荐）',
};

export const RELATION_SHORT: Record<string, string> = {
  reference: '参考',
  citation: '被引',
  related: 'OA推荐',
};

/** 全局黑白主题下的图谱配色：只有"种子"用暖色，其余靠明度/形状编码 */
export const GC = {
  seed: '#fbbf24',
  seedGlow: 'rgba(251,191,36,0.18)',
  inLibraryRing: '#10b981',
  edgeCite: '#5b5b62',
  edgeSimilar: '#3a3a41',
  edgeHot: '#fafafa',
  match: '#60a5fa',
  nodeStroke: '#000000',
  unknownYear: '#27272a',
};

const YEAR_RAMP = interpolateRgb('#4b4b52', '#ffffff');

export interface GraphFilters {
  relations: Record<'reference' | 'citation' | 'related', boolean>;
  minCitations: number;
  yearFrom: number | null;
  yearTo: number | null;
  onlyOutside: boolean;
  query: string;
}

export const DEFAULT_FILTERS: GraphFilters = {
  relations: { reference: true, citation: true, related: true },
  minCitations: 0,
  yearFrom: null,
  yearTo: null,
  onlyOutside: false,
  query: '',
};

export function filtersAreDefault(f: GraphFilters, yearRange: [number, number]): boolean {
  return (
    f.relations.reference &&
    f.relations.citation &&
    f.relations.related &&
    f.minCitations === 0 &&
    (f.yearFrom === null || f.yearFrom <= yearRange[0]) &&
    (f.yearTo === null || f.yearTo >= yearRange[1]) &&
    !f.onlyOutside
  );
}

/** 所有节点（种子在最前），后端把主种子单独放在 seed 字段 */
export function allNodes(graph: CitationGraph): CitationNode[] {
  return [graph.seed, ...graph.nodes];
}

export interface GraphScales {
  radius: (n: CitationNode) => number;
  fill: (n: CitationNode) => string;
  yearRange: [number, number];
  maxCitations: number;
}

export function buildScales(nodes: CitationNode[]): GraphScales {
  const years = nodes.map((n) => n.year).filter((y): y is number => typeof y === 'number' && y > 1500);
  const minY = years.length ? Math.min(...years) : 2000;
  const maxY = years.length ? Math.max(...years) : 2025;
  const maxC = Math.max(1, ...nodes.map((n) => n.cited_by_count || 0));

  // 尺寸：线性/纯 sqrt 会被一两篇万引神作压扁——把域截在 90 分位，
  // 超出的一律封顶，中间层才有区分度。
  const sortedC = nodes.map((n) => n.cited_by_count || 0).sort((a, b) => a - b);
  const cap = sortedC.length ? Math.max(1, sortedC[Math.floor(sortedC.length * 0.9)]) : 1;
  const r = scaleSqrt().domain([0, cap]).range([4.5, 18]).clamp(true);

  // 年份：直接按年份线性映射时，论文集中在近三年就全是白点。
  // 改成按年份排名取分位 —— 不管分布多挤，明度都铺满整个梯度。
  const uniqYears = [...new Set(years)].sort((a, b) => a - b);
  const rank = new Map<number, number>();
  uniqYears.forEach((y, i) => rank.set(y, uniqYears.length > 1 ? i / (uniqYears.length - 1) : 0.5));

  return {
    yearRange: [minY, maxY],
    maxCitations: maxC,
    radius: (n) =>
      n.is_seed || n.relation === 'seed'
        ? Math.max(14, r(n.cited_by_count || 0))
        : r(n.cited_by_count || 0),
    fill: (n) => {
      if (n.is_seed || n.relation === 'seed') return GC.seed;
      if (typeof n.year !== 'number') return GC.unknownYear;
      return YEAR_RAMP(rank.get(n.year) ?? 0.5);
    },
  };
}

export function matchesQuery(n: CitationNode, q: string): boolean {
  const s = q.trim().toLowerCase();
  if (!s) return false;
  return (
    n.title.toLowerCase().includes(s) ||
    (n.venue || '').toLowerCase().includes(s) ||
    n.authors.some((a) => a.toLowerCase().includes(s)) ||
    String(n.year || '').includes(s)
  );
}

/** 通过筛选的节点 id 集合。种子永远保留，否则图会失去锚点。 */
export function visibleNodeIds(nodes: CitationNode[], f: GraphFilters): Set<string> {
  const out = new Set<string>();
  for (const n of nodes) {
    if (n.is_seed || n.relation === 'seed') {
      out.add(n.openalex_id);
      continue;
    }
    const rels = n.relations?.length ? n.relations : [n.relation];
    const relOk = rels.some((r) => f.relations[r as keyof GraphFilters['relations']] === true);
    if (!relOk) continue;
    if ((n.cited_by_count || 0) < f.minCitations) continue;
    if (f.onlyOutside && n.in_library) continue;
    if (typeof n.year === 'number') {
      if (f.yearFrom !== null && n.year < f.yearFrom) continue;
      if (f.yearTo !== null && n.year > f.yearTo) continue;
    }
    out.add(n.openalex_id);
  }
  return out;
}

export interface Adjacency {
  neighbours: Map<string, Set<string>>;
  edgesOf: Map<string, Set<number>>;
}

export function buildAdjacency(edges: CitationEdge[]): Adjacency {
  const neighbours = new Map<string, Set<string>>();
  const edgesOf = new Map<string, Set<number>>();
  const push = <T,>(m: Map<string, Set<T>>, k: string, v: T) => {
    let s = m.get(k);
    if (!s) m.set(k, (s = new Set<T>()));
    s.add(v);
  };
  edges.forEach((e, i) => {
    push(neighbours, e.source, e.target);
    push(neighbours, e.target, e.source);
    push(edgesOf, e.source, i);
    push(edgesOf, e.target, i);
  });
  return { neighbours, edgesOf };
}

export interface RelationCounts {
  reference: number;
  citation: number;
  related: number;
  inLibrary: number;
  outside: number;
  similarEdges: number;
}

export function countRelations(nodes: CitationNode[], edges: CitationEdge[]): RelationCounts {
  const c: RelationCounts = {
    reference: 0, citation: 0, related: 0, inLibrary: 0, outside: 0, similarEdges: 0,
  };
  for (const n of nodes) {
    if (n.relation === 'seed') continue;
    const rels = new Set(n.relations?.length ? n.relations : [n.relation]);
    if (rels.has('reference')) c.reference++;
    if (rels.has('citation')) c.citation++;
    if (rels.has('related')) c.related++;
    if (n.in_library) c.inLibrary++;
    else c.outside++;
  }
  c.similarEdges = edges.filter((e) => e.type === 'similar').length;
  return c;
}

/** 一句话解释这条边为什么存在 —— 「关联不清晰」的直接解药 */
export function explainEdge(e: CitationEdge, titleOf: (id: string) => string): string {
  const a = titleOf(e.source);
  const b = titleOf(e.target);
  switch (e.type) {
    case 'reference':
      return `《${a}》引用了《${b}》`;
    case 'citation':
      return `《${a}》引用了《${b}》`;
    case 'related':
      return `OpenAlex 认为《${a}》与《${b}》主题相关`;
    case 'similar': {
      const bits: string[] = [];
      if (e.coupling && e.coupling > 0) bits.push('共享参考文献');
      if (e.cocitation && e.cocitation > 0) bits.push(`被同 ${e.cocitation} 篇文献一起引用`);
      const why = bits.length ? bits.join('、') : '内容相近';
      return `《${a}》与《${b}》${why}（相似度 ${(e.weight ?? 0).toFixed(2)}）`;
    }
    default:
      return `${a} — ${b}`;
  }
}

export function shortTitle(t: string, n = 46): string {
  return t.length > n ? `${t.slice(0, n)}…` : t;
}
