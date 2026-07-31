import { useEffect, useMemo, useRef, useState } from 'react';
import * as d3 from 'd3';

import type { GraphLink, GraphNode } from '../types';
import { C, GRAPH_NODE_HIGHLIGHT_STROKE, GRAPH_TYPE_COLORS } from '../theme/colors';

interface KnowledgeGraphProps {
  nodes: GraphNode[];
  links: GraphLink[];
  highlightedNodeIds?: string[];
  onNodeClick: (node: GraphNode) => void;
  onNodeDoubleClick: (node: GraphNode) => void;
}

const TYPE_COLORS: Record<string, string> = { ...GRAPH_TYPE_COLORS };

type SimNode = GraphNode & d3.SimulationNodeDatum;
type SimLink = d3.SimulationLinkDatum<SimNode> & GraphLink;
type Point = { x: number; y: number };

function getNodeId(x: string | GraphNode): string {
  return typeof x === 'string' ? x : x.id;
}

/** 松手后将非固定节点拉回初始布局 */
function createHomeRestoreForce(
  nodes: SimNode[],
  homeById: Map<string, Point>,
  getStrength: () => number,
  isPinned: (node: SimNode) => boolean,
): d3.Force<SimNode, undefined> {
  const force: d3.Force<SimNode, undefined> = (alpha) => {
    const strength = getStrength();
    if (strength <= 0) return;
    for (const node of nodes) {
      if (isPinned(node)) continue;
      const home = homeById.get(node.id);
      if (!home) continue;
      const dx = home.x - (node.x ?? 0);
      const dy = home.y - (node.y ?? 0);
      node.vx = (node.vx ?? 0) + dx * strength * alpha;
      node.vy = (node.vy ?? 0) + dy * strength * alpha;
    }
  };
  return force;
}

export function KnowledgeGraph({
  nodes,
  links,
  highlightedNodeIds = [],
  onNodeClick,
  onNodeDoubleClick,
}: KnowledgeGraphProps) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const selectedNodeIdRef = useRef<string | null>(null);
  const onNodeClickRef = useRef(onNodeClick);
  const onNodeDoubleClickRef = useRef(onNodeDoubleClick);
  const [hoverNodeId, setHoverNodeId] = useState<string | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [tooltip, setTooltip] = useState<{ x: number; y: number; text: string } | null>(null);

  const showDenseHint = nodes.length > 200;
  const chargeStrength = showDenseHint ? -70 : -160;

  useEffect(() => {
    selectedNodeIdRef.current = selectedNodeId;
  }, [selectedNodeId]);

  useEffect(() => {
    onNodeClickRef.current = onNodeClick;
    onNodeDoubleClickRef.current = onNodeDoubleClick;
  }, [onNodeClick, onNodeDoubleClick]);

  const adjacency = useMemo(() => {
    const m = new Map<string, Set<string>>();
    links.forEach((l) => {
      const a = getNodeId(l.source);
      const b = getNodeId(l.target);
      if (!m.has(a)) m.set(a, new Set());
      if (!m.has(b)) m.set(b, new Set());
      m.get(a)!.add(b);
      m.get(b)!.add(a);
    });
    return m;
  }, [links]);

  useEffect(() => {
    const wrapper = wrapRef.current;
    const svgEl = svgRef.current;
    if (!wrapper || !svgEl) return;

    const svg = d3.select(svgEl);
    svg.selectAll('*').remove();

    const width = wrapper.clientWidth || 800;
    const height = wrapper.clientHeight || 600;
    svg.attr('width', width).attr('height', height).style('cursor', 'grab');

    const g = svg.append('g');
    const linkLabelLayer = g.append('g');
    const linkLayer = g.append('g');
    const nodeLayer = g.append('g');
    const labelLayer = g.append('g');

    const simNodes: SimNode[] = nodes.map((n) => ({ ...n }));
    const highlightedSet = new Set(highlightedNodeIds);
    const nodeById = new Map(simNodes.map((n) => [n.id, n]));
    const radiusMap = new Map<string, number>();
    simNodes.forEach((n) => {
      const radius = 6 + n.importance_score * 14 + (n.paper_count > 1 ? 2 : 0);
      radiusMap.set(n.id, radius);
    });
    const simLinks: SimLink[] = links.map((l) => ({ ...l })) as SimLink[];
    const neighborMap = new Map<string, { node: SimNode; weight: number }[]>();
    links.forEach((l) => {
      const sourceId = getNodeId(l.source);
      const targetId = getNodeId(l.target);
      const source = nodeById.get(sourceId);
      const target = nodeById.get(targetId);
      if (!source || !target) return;
      if (!neighborMap.has(sourceId)) neighborMap.set(sourceId, []);
      if (!neighborMap.has(targetId)) neighborMap.set(targetId, []);
      neighborMap.get(sourceId)!.push({ node: target, weight: l.weight || 1 });
      neighborMap.get(targetId)!.push({ node: source, weight: l.weight || 1 });
    });
    const componentByNode = new Map<string, number>();
    const components: SimNode[][] = [];
    simNodes.forEach((node) => {
      if (componentByNode.has(node.id)) return;
      const component: SimNode[] = [];
      const queue = [node];
      componentByNode.set(node.id, components.length);
      while (queue.length > 0) {
        const current = queue.shift()!;
        component.push(current);
        (neighborMap.get(current.id) || []).forEach(({ node: next }) => {
          if (componentByNode.has(next.id)) return;
          componentByNode.set(next.id, components.length);
          queue.push(next);
        });
      }
      components.push(component);
    });
    components.sort((a, b) => b.length - a.length);
    components.forEach((component, idx) => {
      component.forEach((node) => componentByNode.set(node.id, idx));
    });
    const componentCenters = components.map((_, idx) => {
      if (components.length === 1) {
        return { x: width / 2, y: height / 2 };
      }
      const columns = Math.ceil(Math.sqrt(components.length));
      const rows = Math.ceil(components.length / columns);
      const col = idx % columns;
      const row = Math.floor(idx / columns);
      return {
        x: ((col + 1) * width) / (columns + 1),
        y: ((row + 1) * height) / (rows + 1),
      };
    });
    simNodes.forEach((node) => {
      const center = componentCenters[componentByNode.get(node.id) ?? 0] || {
        x: width / 2,
        y: height / 2,
      };
      node.x = center.x + (Math.random() - 0.5) * 80;
      node.y = center.y + (Math.random() - 0.5) * 80;
    });

    const homeById = new Map<string, Point>();
    let homesCaptured = false;
    let restoreStrength = 0;
    let isRestoring = false;
    let dragActiveCount = 0;

    const simulation = d3
      .forceSimulation<SimNode>(simNodes)
      .alphaDecay(0.05)
      .velocityDecay(0.5)
      .force(
        'link',
        d3
          .forceLink<SimNode, SimLink>(simLinks)
          .id((d) => d.id)
          .distance((d) => 90 + Math.max(0, 2 - Math.min(d.weight || 1, 2)) * 18)
          .strength(0.42),
      )
      .force('charge', d3.forceManyBody().strength(chargeStrength))
      .force(
        'clusterX',
        d3
          .forceX<SimNode>((d) => componentCenters[componentByNode.get(d.id) ?? 0]?.x ?? width / 2)
          .strength(0.08),
      )
      .force(
        'clusterY',
        d3
          .forceY<SimNode>((d) => componentCenters[componentByNode.get(d.id) ?? 0]?.y ?? height / 2)
          .strength(0.08),
      )
      .force('collide', d3.forceCollide<SimNode>().radius((d) => (radiusMap.get(d.id) || 6) + 14).strength(0.75))
      .force(
        'restore',
        createHomeRestoreForce(
          simNodes,
          homeById,
          () => restoreStrength,
          (node) => node.fx != null || node.fy != null,
        ),
      );

    function captureHomes() {
      simNodes.forEach((n) => {
        homeById.set(n.id, {
          x: n.x ?? width / 2,
          y: n.y ?? height / 2,
        });
      });
    }

    const linkSel = linkLayer
      .selectAll<SVGLineElement, SimLink>('line')
      .data(simLinks)
      .join('line')
      .attr('stroke', 'rgba(255,255,255,0.3)')
      .attr('stroke-width', (d) => Math.min(4, 0.5 + d.weight * 0.5));

    const linkLabelSel = linkLabelLayer
      .selectAll<SVGTextElement, SimLink>('text')
      .data(simLinks)
      .join('text')
      .text((d) => d.relation_type)
      .attr('fill', '#ffffff')
      .attr('font-size', 10)
      .attr('text-anchor', 'middle')
      .style('opacity', 0);

    const nodeSel = nodeLayer
      .selectAll<SVGCircleElement, SimNode>('circle')
      .data(simNodes)
      .join('circle')
      .attr('r', (d) => radiusMap.get(d.id) || 6)
      .attr('fill', (d) => TYPE_COLORS[d.type] || C.slate)
      .attr('stroke', (d) => (highlightedSet.has(d.id) ? GRAPH_NODE_HIGHLIGHT_STROKE : '#ffffff'))
      .attr('stroke-width', (d) => (highlightedSet.has(d.id) ? 2.6 : 0.6))
      .style('cursor', 'pointer');

    const labelsVisibleByDefault = !showDenseHint;
    const labelSel = labelLayer
      .selectAll<SVGTextElement, SimNode>('text')
      .data(simNodes)
      .join('text')
      .text((d) => d.name)
      .attr('fill', '#ffffff')
      .attr('font-size', 11)
      .style('paint-order', 'stroke')
      .style('stroke', '#000')
      .style('stroke-width', 2)
      .style('pointer-events', 'none')
      .style('opacity', (d) => (labelsVisibleByDefault && d.importance_score >= 0.75 ? 1 : 0));

    const zoom = d3
      .zoom<SVGSVGElement, unknown>()
      .scaleExtent([0.1, 4])
      .on('zoom', (event) => {
        g.attr('transform', event.transform.toString());
      });
    svg.call(zoom);

    function renderPositions() {
      linkSel
        .attr('x1', (d) => (d.source as SimNode).x ?? 0)
        .attr('y1', (d) => (d.source as SimNode).y ?? 0)
        .attr('x2', (d) => (d.target as SimNode).x ?? 0)
        .attr('y2', (d) => (d.target as SimNode).y ?? 0);
      linkLabelSel
        .attr('x', (d) => (((d.source as SimNode).x ?? 0) + ((d.target as SimNode).x ?? 0)) / 2)
        .attr('y', (d) => (((d.source as SimNode).y ?? 0) + ((d.target as SimNode).y ?? 0)) / 2 - 4);
      nodeSel.attr('cx', (d) => d.x ?? 0).attr('cy', (d) => d.y ?? 0);
      labelSel.attr('x', (d) => (d.x ?? 0) + 8).attr('y', (d) => (d.y ?? 0) - 8);
    }

    function highlightSelection(activeId: string | null) {
      if (!activeId) {
        nodeSel.style('opacity', 1);
        linkSel.style('opacity', 1).attr('stroke', 'rgba(255,255,255,0.3)');
        linkLabelSel.style('opacity', 0);
        labelSel.style('opacity', (d) => (labelsVisibleByDefault && d.importance_score >= 0.75 ? 1 : 0));
        return;
      }
      const related = adjacency.get(activeId) || new Set<string>();
      nodeSel.style('opacity', (d) => (d.id === activeId || related.has(d.id) ? 1 : 0.2));
      linkSel
        .style('opacity', (d) => {
          const a = getNodeId(d.source as string | GraphNode);
          const b = getNodeId(d.target as string | GraphNode);
          return a === activeId || b === activeId ? 1 : 0.2;
        })
        .attr('stroke', (d) => {
          const a = getNodeId(d.source as string | GraphNode);
          const b = getNodeId(d.target as string | GraphNode);
          return a === activeId || b === activeId ? '#ffffff' : 'rgba(255,255,255,0.3)';
        });
      linkLabelSel.style('opacity', (d) => {
        const a = getNodeId(d.source as string | GraphNode);
        const b = getNodeId(d.target as string | GraphNode);
        return a === activeId || b === activeId ? 1 : 0;
      });
      labelSel.style('opacity', (d) => (d.id === activeId || related.has(d.id) ? 1 : 0));
    }

    simulation.on('tick', renderPositions);
    simulation.on('end', () => {
      if (!homesCaptured) {
        captureHomes();
        homesCaptured = true;
        simulation.stop();
        return;
      }
      if (isRestoring) {
        restoreStrength = 0;
        isRestoring = false;
        if (dragActiveCount === 0) {
          simulation.stop();
        }
      }
    });

    simulation.alpha(1).restart();

    nodeSel.call(
      d3
        .drag<SVGCircleElement, SimNode>()
        .on('start', (event, d) => {
          dragActiveCount += 1;
          restoreStrength = 0;
          isRestoring = false;
          if (!event.active) simulation.alphaTarget(0.28).restart();
          d.fx = d.x;
          d.fy = d.y;
          svg.style('cursor', 'grabbing');
          selectedNodeIdRef.current = d.id;
          setSelectedNodeId(d.id);
          highlightSelection(d.id);
        })
        .on('drag', (event, d) => {
          d.fx = event.x;
          d.fy = event.y;
        })
        .on('end', (event, d) => {
          dragActiveCount = Math.max(0, dragActiveCount - 1);
          if (!event.active) simulation.alphaTarget(0);

          if (d.x != null && d.y != null) {
            homeById.set(d.id, { x: d.x, y: d.y });
          }
          d.fx = null;
          d.fy = null;

          isRestoring = true;
          restoreStrength = 0.1;
          simulation.alpha(0.55).restart();

          svg.style('cursor', 'grab');
        }),
    );

    nodeSel
      .on('mouseover', (event, d) => {
        setHoverNodeId(d.id);
        setTooltip({
          x: event.offsetX + 8,
          y: event.offsetY + 8,
          text: `${d.name} | ${d.type} | ${d.importance_score.toFixed(2)}`,
        });
        if (!labelsVisibleByDefault) {
          labelSel.style('opacity', (x) => (x.id === d.id ? 1 : 0));
        } else if (d.importance_score < 0.75) {
          labelSel.style('opacity', (x) => (x.id === d.id || x.importance_score >= 0.75 ? 1 : 0));
        }
      })
      .on('mouseout', () => {
        setHoverNodeId(null);
        setTooltip(null);
        highlightSelection(selectedNodeIdRef.current);
      })
      .on('click', (_, d) => {
        selectedNodeIdRef.current = d.id;
        setSelectedNodeId(d.id);
        onNodeClickRef.current(d);
        highlightSelection(d.id);
      })
      .on('dblclick', (_, d) => {
        onNodeDoubleClickRef.current(d);
      });

    svg.on('click', (event) => {
      if ((event.target as Element).tagName.toLowerCase() === 'circle') return;
      selectedNodeIdRef.current = null;
      setSelectedNodeId(null);
      highlightSelection(null);
    });

    return () => {
      simulation.stop();
    };
  }, [adjacency, chargeStrength, highlightedNodeIds, links, nodes, showDenseHint]);

  return (
    <div ref={wrapRef} style={{ width: '100%', height: '100%', position: 'relative' }}>
      {showDenseHint && (
        <div
          style={{
            position: 'absolute',
            top: 10,
            left: 12,
            zIndex: 3,
            color: C.textSecondary,
            fontSize: 12,
            background: 'rgba(0,0,0,0.75)',
            border: `1px solid ${C.border}`,
            padding: '4px 9px',
            borderRadius: 999,
            backdropFilter: 'blur(6px)',
          }}
        >
          节点较多，建议提高重要性阈值
        </div>
      )}
      {tooltip && hoverNodeId && (
        <div
          style={{
            position: 'absolute',
            left: tooltip.x,
            top: tooltip.y,
            zIndex: 4,
            pointerEvents: 'none',
            background: 'rgba(0,0,0,0.9)',
            border: `1px solid ${C.border}`,
            borderRadius: 6,
            color: C.text,
            padding: '4px 8px',
            fontSize: 12,
          }}
        >
          {tooltip.text}
        </div>
      )}
      <svg ref={svgRef} style={{ width: '100%', height: '100%', display: 'block' }} />
    </div>
  );
}
