// D3 渲染层。两层 effect 分工：
//   A. [graph, layout] → 重建 DOM + 力模拟（重）
//   B. [筛选/悬停/选中/搜索] → 只改属性，不重建（轻）
// 这样调筛选、划过节点都不会把图重新甩一遍，是"操作性"的基础。
import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react';
import * as d3 from 'd3';

import type { CitationEdge, CitationNode } from '../../types';
import {
  GC,
  buildAdjacency,
  buildScales,
  matchesQuery,
  shortTitle,
  type LayoutMode,
} from './model';

type SimNode = CitationNode & d3.SimulationNodeDatum & {
  _fixedX?: number;
  /** 有几条相似度边 —— 为 0 的孤立点要额外往中心收，否则会被斥力甩出画面 */
  _simDeg?: number;
};
type SimLink = d3.SimulationLinkDatum<SimNode> & CitationEdge;

export interface GraphCanvasHandle {
  fit: () => void;
  reheat: () => void;
  focus: (id: string) => void;
}

interface Props {
  nodes: CitationNode[];
  edges: CitationEdge[];
  layout: LayoutMode;
  visibleIds: Set<string>;
  query: string;
  hoverId: string | null;
  selectedId: string | null;
  marked: Set<string>;
  /** 上一轮的坐标，展开后重新拉取时保持画面稳定 */
  positionsRef: React.MutableRefObject<Map<string, { x: number; y: number }>>;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
  onExpand: (id: string) => void;
  onToggleMark: (id: string) => void;
}

const MAX_LABELS = 70;

export const GraphCanvas = forwardRef<GraphCanvasHandle, Props>(function GraphCanvas(
  {
    nodes, edges, layout, visibleIds, query, hoverId, selectedId, marked,
    positionsRef, onHover, onSelect, onExpand, onToggleMark,
  },
  ref,
) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);

  // 供 effect B / zoom 回调读取最新值，避免闭包捕获陈旧状态
  const cb = useRef({ onHover, onSelect, onExpand, onToggleMark });
  cb.current = { onHover, onSelect, onExpand, onToggleMark };
  const visRef = useRef(visibleIds); visRef.current = visibleIds;
  const focusRef = useRef<string | null>(null);
  const queryRef = useRef(query); queryRef.current = query;
  const selRef = useRef<string | null>(selectedId); selRef.current = selectedId;
  const markedRef = useRef(marked); markedRef.current = marked;
  // 邻接表：effect A 的标签优先级和 effect B 的高亮共用
  const adjacencyRef = useRef<ReturnType<typeof buildAdjacency>>(buildAdjacency(edges));

  const gRef = useRef<{
    node: d3.Selection<SVGGElement, SimNode, SVGGElement, unknown>;
    link: d3.Selection<SVGLineElement, SimLink, SVGGElement, unknown>;
    sim: d3.Simulation<SimNode, SimLink>;
    zoom: d3.ZoomBehavior<SVGSVGElement, unknown>;
    svg: d3.Selection<SVGSVGElement, unknown, null, undefined>;
    simNodes: SimNode[];
    size: { w: number; h: number };
    relabel: () => void;
    applyStyles: () => void;
  } | null>(null);

  useImperativeHandle(ref, () => ({
    fit: () => fitToView(),
    reheat: () => gRef.current?.sim.alpha(0.8).restart(),
    focus: (id: string) => focusNode(id),
  }));

  function fitToView() {
    const g = gRef.current;
    if (!g) return;
    const pts = g.simNodes.filter((n) => visRef.current.has(n.openalex_id) && n.x != null);
    if (!pts.length) return;
    const xs = pts.map((n) => n.x as number);
    const ys = pts.map((n) => n.y as number);
    // 标签画在节点右侧，只按节点坐标取景会把最右一列的标题切掉，右边多留一截
    const pad = 45;
    const padRight = 190;
    const x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + padRight;
    const y0 = Math.min(...ys) - pad, y1 = Math.max(...ys) + pad;
    const { w, h } = g.size;
    const k = Math.min(2.2, Math.max(0.15, Math.min(w / (x1 - x0), h / (y1 - y0))));
    const t = d3.zoomIdentity
      .translate(w / 2 - (k * (x0 + x1)) / 2, h / 2 - (k * (y0 + y1)) / 2)
      .scale(k);
    g.svg.transition().duration(500).call(g.zoom.transform, t);
  }

  function focusNode(id: string) {
    const g = gRef.current;
    if (!g) return;
    const n = g.simNodes.find((x) => x.openalex_id === id);
    if (!n || n.x == null) return;
    const { w, h } = g.size;
    const k = 1.6;
    const t = d3.zoomIdentity.translate(w / 2 - k * n.x, h / 2 - k * (n.y as number)).scale(k);
    g.svg.transition().duration(450).call(g.zoom.transform, t);
  }

  // ---------- effect A：构建 ----------
  useEffect(() => {
    const wrapper = wrapRef.current;
    const svgEl = svgRef.current;
    if (!wrapper || !svgEl || !nodes.length) return;

    const w = wrapper.clientWidth || 900;
    const h = wrapper.clientHeight || 600;
    const svg = d3.select(svgEl);
    svg.selectAll('*').remove();
    svg.attr('viewBox', `0 0 ${w} ${h}`).style('cursor', 'grab');

    // 用户自己拖过/缩放过之后就别再自动 fit，抢镜头很讨厌
    let userMoved = false;
    const scales = buildScales(nodes);
    const prev = positionsRef.current;
    const simNodes: SimNode[] = nodes.map((n) => {
      const p = prev.get(n.openalex_id);
      return {
        ...n,
        x: p?.x ?? w / 2 + (Math.random() - 0.5) * 240,
        y: p?.y ?? h / 2 + (Math.random() - 0.5) * 240,
      };
    });
    const byId = new Map(simNodes.map((n) => [n.openalex_id, n]));
    const simLinks: SimLink[] = edges
      .filter((e) => byId.has(e.source) && byId.has(e.target))
      .map((e) => ({ ...e })) as SimLink[];

    simNodes.forEach((n) => { n._simDeg = 0; });
    for (const e of simLinks) {
      if (e.type !== 'similar') continue;
      const a = byId.get(e.source as unknown as string);
      const b = byId.get(e.target as unknown as string);
      if (a) a._simDeg = (a._simDeg ?? 0) + 1;
      if (b) b._simDeg = (b._simDeg ?? 0) + 1;
    }

    const defs = svg.append('defs');
    for (const [id, color] of [['cite', GC.edgeCite], ['hot', GC.edgeHot]] as const) {
      defs.append('marker')
        .attr('id', `cg-arrow-${id}`)
        .attr('viewBox', '0 -5 10 10')
        .attr('refX', 10).attr('refY', 0)
        .attr('markerWidth', 4).attr('markerHeight', 4)
        .attr('orient', 'auto')
        .append('path').attr('d', 'M0,-5L10,0L0,5').attr('fill', color);
    }
    const glow = defs.append('radialGradient').attr('id', 'cg-seed-glow');
    glow.append('stop').attr('offset', '0%').attr('stop-color', GC.seed).attr('stop-opacity', 0.32);
    glow.append('stop').attr('offset', '100%').attr('stop-color', GC.seed).attr('stop-opacity', 0);

    // 坐标轴/列标题不进 zoom 图层：跟着缩放会被推出视口（之前时间轴的年份刻度就看不见了）
    const axisLayer = svg.append('g').attr('class', 'cg-axis');
    const root = svg.append('g');
    const linkLayer = root.append('g').attr('class', 'cg-links');
    const nodeLayer = root.append('g').attr('class', 'cg-nodes');

    const link = linkLayer
      .selectAll<SVGLineElement, SimLink>('line')
      .data(simLinks)
      .join('line')
      .attr('stroke-linecap', 'round');

    const node = nodeLayer
      .selectAll<SVGGElement, SimNode>('g')
      .data(simNodes, (d) => d.openalex_id)
      .join('g')
      .attr('class', 'cg-node')
      .style('cursor', 'pointer');

    node.filter((d) => !!d.is_seed || d.relation === 'seed')
      .append('circle')
      .attr('class', 'cg-glow')
      .attr('r', (d) => scales.radius(d) * 3.2)
      .attr('fill', 'url(#cg-seed-glow)')
      .style('pointer-events', 'none');

    node.append('circle')
      .attr('class', 'cg-ring')
      .attr('r', (d) => scales.radius(d) + 3.5)
      .attr('fill', 'none')
      .attr('stroke', GC.inLibraryRing)
      .attr('stroke-width', 1.8)
      .attr('opacity', (d) => (d.in_library ? 1 : 0));

    node.append('circle')
      .attr('class', 'cg-mark')
      .attr('r', (d) => scales.radius(d) + 7)
      .attr('fill', 'none')
      .attr('stroke', GC.match)
      .attr('stroke-width', 1.6)
      .attr('stroke-dasharray', '3 3')
      .attr('opacity', 0);

    node.append('circle')
      .attr('class', 'cg-core')
      .attr('r', (d) => scales.radius(d))
      .attr('fill', (d) => scales.fill(d))
      .attr('stroke', GC.nodeStroke)
      .attr('stroke-width', 1);

    const label = node.append('text')
      .attr('class', 'cg-label')
      .text((d) => shortTitle(d.title, d.is_seed ? 44 : 30))
      .attr('x', 0)
      .attr('dy', 3.5)
      .attr('font-size', (d) => (d.is_seed ? 12 : 10.5))
      .attr('fill', '#a1a1aa')
      .attr('paint-order', 'stroke')
      .attr('stroke', '#000')
      .attr('stroke-width', 3.5)
      .attr('stroke-linejoin', 'round')
      .attr('opacity', 0)
      .style('pointer-events', 'none');

    node.append('title').text((d) => {
      const rels = (d.relations?.length ? d.relations : [d.relation]).join(' / ');
      return `${d.title}\n${d.year ?? '年份未知'} · 被引 ${d.cited_by_count} · ${rels}\n双击可展开它的引文网络`;
    });

    // ---------- 标签排布：贪心防重叠 ----------
    // 之前只按被引量取前 N 个，结果密集区标签互相压成一团。
    // 改成按优先级依次放置，与已放置标签相交就跳过。
    const shownLabels = new Set<string>();
    let zoomK = 1;
    // 标签反向缩放，恒定为屏幕像素大小：缩小时不会糊成蚂蚁，放大时占的图坐标更少、
    // 于是能自动露出更多标签。宽度直接量真实文本（按字符数估算在中英混排下必然算错）。
    const labelPx = new Map<string, { w: number; h: number }>();
    label.each(function (d) {
      const fs = d.is_seed ? 12 : 10.5;
      let w = 0;
      try { w = (this as SVGTextElement).getComputedTextLength(); } catch { w = 0; }
      labelPx.set(d.openalex_id, { w: w || 60, h: fs * 1.55 });
    });

    function placeLabels() {
      label.attr('transform', (d) => `translate(${scales.radius(d) + 6 / zoomK},0) scale(${1 / zoomK})`);
    }
    placeLabels();

    function relabel() {
      shownLabels.clear();
      const focus = focusRef.current;
      const adjSet = focus ? adjacencyRef.current?.neighbours.get(focus) : null;
      const boxes: Array<[number, number, number, number]> = [];
      const prio = (n: SimNode) => {
        if (n.relation === 'seed') return 1e9;
        if (n.openalex_id === selRef.current) return 9e8;
        if (focus && (n.openalex_id === focus || adjSet?.has(n.openalex_id))) return 8e8;
        if (queryRef.current && matchesQuery(n, queryRef.current)) return 7e8;
        if (n.is_seed) return 6e8;
        return n.cited_by_count || 0;
      };
      // 聚焦时只给「它 + 邻居」发标签名额，别让不相关的节点占位
      const ordered = [...simNodes]
        .filter((n) => visRef.current.has(n.openalex_id) && n.x != null)
        .filter((n) => !focus || n.openalex_id === focus || !!adjSet?.has(n.openalex_id))
        .sort((a, b) => prio(b) - prio(a));

      for (const n of ordered) {
        const px = labelPx.get(n.openalex_id) ?? { w: 60, h: 16 };
        // 屏幕像素 → 图坐标
        const bw = (px.w + 5) / zoomK;
        const bh = px.h / zoomK;
        const bx = (n.x as number) + scales.radius(n) + 6 / zoomK;
        const by = (n.y as number) - bh / 2;
        const hit = boxes.some((b) =>
          !(bx > b[0] + b[2] || bx + bw < b[0] || by > b[1] + b[3] || by + bh < b[1]));
        if (hit) continue;
        boxes.push([bx, by, bw, bh]);
        shownLabels.add(n.openalex_id);
        if (shownLabels.size >= MAX_LABELS) break;
      }
      paintLabels();
    }

    function paintLabels() {
      const focus = focusRef.current;
      const adjSet = focus ? adjacencyRef.current?.neighbours.get(focus) : null;
      label
        .attr('opacity', (d) => {
          if (!visRef.current.has(d.openalex_id)) return 0;
          // 聚焦时也走防重叠结果：邻居有 40 多个时全放出来就是一团糊字
          if (focus) return d.openalex_id === focus || shownLabels.has(d.openalex_id) ? 1 : 0;
          return shownLabels.has(d.openalex_id) ? 1 : 0;
        })
        .attr('fill', (d) => {
          if (d.openalex_id === selRef.current) return '#ffffff';
          if (focus && (d.openalex_id === focus || adjSet?.has(d.openalex_id))) return '#fafafa';
          return '#a1a1aa';
        });
    }

    // ---------- 样式：筛选 / 悬停 / 选中 / 搜索 ----------
    // 必须挂在这里、并在重建结束时立刻跑一次。之前放在独立 effect 里，
    // 切换布局时它先于重建执行（拿到的是已被 remove 的旧 selection），
    // 新画出来的边一个 stroke 都没有 —— 时间轴/引用流向两个视图整片空白。
    function applyStyles() {
      const focusId = focusRef.current;
      const adj = adjacencyRef.current;
      const vis = visRef.current;
      const q = queryRef.current;
      const sel = selRef.current;
      const mk = markedRef.current;
      const near = focusId
        ? new Set<string>([focusId, ...(adj.neighbours.get(focusId) ?? [])])
        : null;

      node
        .attr('opacity', (d) => {
          if (!vis.has(d.openalex_id)) return 0.05;
          if (near && !near.has(d.openalex_id)) return 0.1;
          return 1;
        })
        .style('pointer-events', (d) => (vis.has(d.openalex_id) ? 'all' : 'none'));

      node.select<SVGCircleElement>('circle.cg-core')
        .attr('stroke', (d) => {
          if (d.openalex_id === sel) return '#ffffff';
          if (q && matchesQuery(d, q)) return GC.match;
          return GC.nodeStroke;
        })
        .attr('stroke-width', (d) =>
          d.openalex_id === sel || (q && matchesQuery(d, q)) ? 2.5 : 1);

      node.select<SVGCircleElement>('circle.cg-mark')
        .attr('opacity', (d) => (mk.has(d.openalex_id) ? 1 : 0));

      const idOf = (n: unknown) => (n as SimNode).openalex_id;
      const edgeVisible = (d: SimLink) => vis.has(idOf(d.source)) && vis.has(idOf(d.target));
      const touchesFocus = (d: SimLink) =>
        !!focusId && (idOf(d.source) === focusId || idOf(d.target) === focusId);
      // 聚类视图里所有引用边都指向种子，画出来就是一把扇子，会盖掉真正的主题结构。
      // 压到近乎不可见（留一根细线让孤立点有归属感），悬停种子时整组再亮起来。
      const directBase = layout === 'cluster' ? 0.07 : 0.4;

      link
        .attr('stroke', (d) => (touchesFocus(d) ? GC.edgeHot : d.type === 'similar' ? GC.edgeSimilar : GC.edgeCite))
        .attr('stroke-width', (d) => {
          const base = d.type === 'similar' ? 0.6 + (d.weight ?? 0.3) * 2.6 : 1.1;
          return touchesFocus(d) ? base + 1 : base;
        })
        .attr('stroke-dasharray', (d) => (d.type === 'related' ? '4 4' : null))
        .attr('marker-end', (d) =>
          d.type === 'reference' || d.type === 'citation'
            ? `url(#cg-arrow-${touchesFocus(d) ? 'hot' : 'cite'})`
            : null)
        .attr('opacity', (d) => {
          if (!edgeVisible(d)) return 0;
          if (focusId) return touchesFocus(d) ? 0.95 : 0.03;
          return d.type === 'similar' ? 0.3 + (d.weight ?? 0.3) * 0.42 : directBase;
        });

      relabel();
    }

    // ---------- 坐标轴（时间轴刻度 / 引用流向列标题）----------
    type AxisTick = { x: number; label: string };
    let axisTicks: AxisTick[] = [];
    let axisKind: 'none' | 'timeline' | 'flow' = 'none';

    function drawAxis(t: d3.ZoomTransform) {
      const sel = axisLayer.selectAll<SVGGElement, AxisTick>('g.cg-tick')
        .data(axisTicks)
        .join((enter) => {
          const gg = enter.append('g').attr('class', 'cg-tick');
          gg.append('line');
          gg.append('text');
          return gg;
        });
      sel.select('line')
        .attr('x1', (d) => t.applyX(d.x)).attr('x2', (d) => t.applyX(d.x))
        .attr('y1', 26).attr('y2', h)
        .attr('stroke', axisKind === 'timeline' ? '#1a1a1d' : 'none')
        .attr('stroke-width', 1);
      sel.select('text')
        .attr('x', (d) => t.applyX(d.x)).attr('y', 17)
        .attr('text-anchor', 'middle')
        .attr('font-size', axisKind === 'timeline' ? 11 : 11.5)
        .attr('fill', '#52525b')
        .attr('opacity', (d) => {
          const px = t.applyX(d.x);
          return px > 24 && px < w - 24 ? 1 : 0;
        })
        .text((d) => d.label);
    }

    // ---------- 布局 ----------
    const sim = d3.forceSimulation<SimNode>(simNodes)
      .force('collide', d3.forceCollide<SimNode>().radius((d) => scales.radius(d) + 9).strength(0.9));

    if (layout === 'cluster') {
      // 结构来自「相似度边」；引用边只给极弱约束，否则种子会把所有点拉成一圈星爆
      sim
        .force('link', d3.forceLink<SimNode, SimLink>(simLinks)
          .id((d) => d.openalex_id)
          .distance((l) => (l.type === 'similar' ? 24 + (1 - (l.weight ?? 0.3)) * 95 : 240))
          .strength((l) => (l.type === 'similar' ? 0.7 * (l.weight ?? 0.3) + 0.25 : 0.008)))
        .force('charge', d3.forceManyBody<SimNode>().strength((d) => -145 - scales.radius(d) * 7))
        // 没有相似边的孤点靠强向心力留在画面内，不然被斥力甩到天边、还把 fit 撑爆
        .force('x', d3.forceX<SimNode>(w / 2).strength((d) => (d._simDeg ? 0.045 : 0.19)))
        .force('y', d3.forceY<SimNode>(h / 2).strength((d) => (d._simDeg ? 0.055 : 0.19)));
      // 不再把种子钉死在正中：钉住它 = 所有节点必须绕它排布 = 又变回星爆。
      // 只给一个温和的向心力，让它待在画面中部但能落进自己的主题团里。
      const seed = simNodes.find((n) => n.relation === 'seed');
      if (seed) {
        sim.force('seedHome', d3.forceX<SimNode>(w / 2).strength((d) => (d.relation === 'seed' ? 0.22 : 0)));
        sim.force('seedHomeY', d3.forceY<SimNode>(h / 2).strength((d) => (d.relation === 'seed' ? 0.22 : 0)));
      }
    } else if (layout === 'timeline') {
      const years = simNodes.map((n) => n.year).filter((y): y is number => typeof y === 'number');
      const minY = years.length ? Math.min(...years) : 2000;
      const maxY = years.length ? Math.max(...years) : 2025;
      const x = d3.scaleLinear().domain([minY, maxY]).range([90, w - 70]);
      axisKind = 'timeline';
      axisTicks = x.ticks(Math.min(10, Math.max(3, maxY - minY)))
        .map((y) => ({ x: x(y), label: String(y) }));
      simNodes.forEach((n) => { n._fixedX = typeof n.year === 'number' ? x(n.year) : 60; });
      sim
        .force('link', d3.forceLink<SimNode, SimLink>(simLinks)
          .id((d) => d.openalex_id).distance(55)
          .strength((l) => (l.type === 'similar' ? 0.1 : 0.015)))
        .force('charge', d3.forceManyBody().strength(-35))
        .force('x', d3.forceX<SimNode>((d) => d._fixedX ?? w / 2).strength(1))
        .force('y', d3.forceY<SimNode>(h / 2).strength(0.05));
    } else {
      // flow：左＝本文引用的（更老），中＝种子，右＝引用本文的（更新），下＝OA 推荐
      const colOf = (n: SimNode): number => {
        if (n.is_seed || n.relation === 'seed') return w * 0.5;
        if (n.relation === 'reference') return w * 0.17;
        if (n.relation === 'citation') return w * 0.83;
        return w * 0.5;
      };
      const groups = new Map<string, SimNode[]>();
      simNodes.forEach((n) => {
        const list = groups.get(n.relation) ?? [];
        list.push(n);
        groups.set(n.relation, list);
      });
      const yTarget = new Map<string, number>();
      groups.forEach((list, rel) => {
        const sorted = [...list].sort((a, b) => (b.cited_by_count || 0) - (a.cited_by_count || 0));
        const band = rel === 'related' ? [h * 0.7, h * 0.96] : [h * 0.1, h * 0.9];
        sorted.forEach((n, i) => {
          const t = sorted.length > 1 ? i / (sorted.length - 1) : 0.5;
          yTarget.set(n.openalex_id, band[0] + t * (band[1] - band[0]));
        });
      });
      simNodes.forEach((n) => { n._fixedX = colOf(n); });
      const seed = simNodes.find((n) => n.relation === 'seed');
      if (seed) yTarget.set(seed.openalex_id, h / 2);
      sim
        .force('link', d3.forceLink<SimNode, SimLink>(simLinks)
          .id((d) => d.openalex_id).distance(90).strength(0.015))
        .force('charge', d3.forceManyBody().strength(-55))
        .force('x', d3.forceX<SimNode>((d) => d._fixedX ?? w / 2).strength(0.85))
        .force('y', d3.forceY<SimNode>((d) => yTarget.get(d.openalex_id) ?? h / 2).strength(0.5));
      axisKind = 'flow';
      axisTicks = [
        { x: w * 0.17, label: '本文引用的' },
        { x: w * 0.5, label: '种子' },
        { x: w * 0.83, label: '引用本文的' },
      ];
    }
    drawAxis(d3.zoomIdentity);

    let tick = 0;
    sim.on('tick', () => {
      link
        .attr('x1', (d) => (d.source as SimNode).x ?? 0)
        .attr('y1', (d) => (d.source as SimNode).y ?? 0)
        .attr('x2', (d) => (d.target as SimNode).x ?? 0)
        .attr('y2', (d) => (d.target as SimNode).y ?? 0);
      node.attr('transform', (d) => `translate(${d.x ?? 0},${d.y ?? 0})`);
      if (++tick % 25 === 0) relabel();
    });
    sim.on('end', () => {
      const m = positionsRef.current;
      simNodes.forEach((n) => { if (n.x != null && n.y != null) m.set(n.openalex_id, { x: n.x, y: n.y }); });
      // 收敛后再取一次景：布局切换时节点会跑很远，只在 1.1s 时 fit 一次会框歪
      if (!userMoved) fitToView();
      relabel();
    });

    // 交互
    node
      .on('mouseenter', (_e, d) => cb.current.onHover(d.openalex_id))
      .on('mouseleave', () => cb.current.onHover(null))
      .on('click', (e: MouseEvent, d) => {
        e.stopPropagation();
        if (e.shiftKey) cb.current.onToggleMark(d.openalex_id);
        else cb.current.onSelect(d.openalex_id);
      })
      .on('dblclick', (e: MouseEvent, d) => {
        e.stopPropagation();
        e.preventDefault();
        cb.current.onExpand(d.openalex_id);
      });

    svg.on('click', () => cb.current.onSelect(null));

    node.call(
      d3.drag<SVGGElement, SimNode>()
        .on('start', (event, d) => {
          userMoved = true;
          if (!event.active) sim.alphaTarget(0.25).restart();
          d.fx = d.x; d.fy = d.y;
        })
        .on('drag', (event, d) => { d.fx = event.x; d.fy = event.y; })
        .on('end', (event, d) => {
          if (!event.active) sim.alphaTarget(0);
          if (d.relation !== 'seed' && layout === 'cluster') { d.fx = null; d.fy = null; }
        }),
    );

    const zoom = d3.zoom<SVGSVGElement, unknown>()
      .scaleExtent([0.15, 4])
      .filter((event) => !event.ctrlKey && !(event as MouseEvent).shiftKey)
      .on('zoom', (event) => {
        root.attr('transform', event.transform.toString());
        zoomK = event.transform.k;
        if (event.sourceEvent) userMoved = true;
        placeLabels();
        drawAxis(event.transform);
      })
      .on('end', () => relabel());
    svg.call(zoom).on('dblclick.zoom', null);

    gRef.current = { node, link, sim, zoom, svg, simNodes, size: { w, h }, relabel, applyStyles };
    applyStyles();

    const timer = window.setTimeout(() => { if (!userMoved) fitToView(); relabel(); }, 1100);

    return () => {
      window.clearTimeout(timer);
      // 拆之前先把坐标记下来：展开重拉后节点回到原位，画面不跳
      const m = positionsRef.current;
      simNodes.forEach((n) => {
        if (n.x != null && n.y != null) m.set(n.openalex_id, { x: n.x, y: n.y });
      });
      sim.stop();
      gRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, edges, layout]);

  // ---------- effect B：状态变了就重刷样式（真正的绘制逻辑在 effect A 的 applyStyles）----------
  useEffect(() => {
    adjacencyRef.current = buildAdjacency(edges);
    focusRef.current = hoverId || selectedId;
    gRef.current?.applyStyles();
  }, [edges, visibleIds, hoverId, selectedId, marked, query, layout]);

  return (
    <div ref={wrapRef} style={{ position: 'absolute', inset: 0 }}>
      <svg ref={svgRef} style={{ width: '100%', height: '100%', display: 'block' }} />
    </div>
  );
});
