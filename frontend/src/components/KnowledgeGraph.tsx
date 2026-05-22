import { useEffect, useMemo, useRef, useState } from 'react';
import * as d3 from 'd3';

import type { GraphLink, GraphNode } from '../types';

interface KnowledgeGraphProps {
  nodes: GraphNode[];
  links: GraphLink[];
  highlightedNodeIds?: string[];
  onNodeClick: (node: GraphNode) => void;
  onNodeDoubleClick: (node: GraphNode) => void;
}

const TYPE_COLORS: Record<string, string> = {
  Method: '#6366f1',
  Dataset: '#10b981',
  Task: '#f59e0b',
  Metric: '#ef4444',
  Institution: '#8b5cf6',
  Concept: '#06b6d4',
};

type SimNode = GraphNode & d3.SimulationNodeDatum;
type SimLink = d3.SimulationLinkDatum<SimNode> & GraphLink;
type Point = { x: number; y: number };
type SpringState = {
  node: SimNode;
  vx: number;
  vy: number;
  targetX: number;
  targetY: number;
  settleAsBase: boolean;
  driver?: SimNode;
  restDx?: number;
  restDy?: number;
};

function getNodeId(x: string | GraphNode): string {
  return typeof x === 'string' ? x : x.id;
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
    const basePositions = new Map<string, Point>();
    const springStates = new Map<string, SpringState>();
    let springAnimationFrame: number | null = null;
    let draggingNode: SimNode | null = null;
    let dragNeighborIds = new Set<string>();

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
      .force('clusterX', d3.forceX<SimNode>((d) => componentCenters[componentByNode.get(d.id) ?? 0]?.x ?? width / 2).strength(0.08))
      .force('clusterY', d3.forceY<SimNode>((d) => componentCenters[componentByNode.get(d.id) ?? 0]?.y ?? height / 2).strength(0.08))
      .force('collide', d3.forceCollide<SimNode>().radius((d) => (radiusMap.get(d.id) || 6) + 14).strength(0.75));

    simulation.tick(260);
    simulation.stop();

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
      .attr('fill', (d) => TYPE_COLORS[d.type] || '#64748b')
      .attr('stroke', (d) => (highlightedSet.has(d.id) ? '#fbbf24' : '#ffffff'))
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

    function captureBasePositions() {
      simNodes.forEach((n) => {
        basePositions.set(n.id, {
          x: n.x ?? width / 2,
          y: n.y ?? height / 2,
        });
      });
    }

    function stopSpringAnimation() {
      if (springAnimationFrame != null) {
        window.cancelAnimationFrame(springAnimationFrame);
        springAnimationFrame = null;
      }
    }

    function setSpringTarget(
      node: SimNode,
      targetX: number,
      targetY: number,
      settleAsBase: boolean,
      driver?: SimNode,
      restDx?: number,
      restDy?: number,
    ) {
      const prev = springStates.get(node.id);
      if (prev) {
        prev.targetX = targetX;
        prev.targetY = targetY;
        prev.settleAsBase = settleAsBase;
        prev.driver = driver;
        prev.restDx = restDx;
        prev.restDy = restDy;
        return;
      }
      springStates.set(node.id, {
        node,
        vx: 0,
        vy: 0,
        targetX,
        targetY,
        settleAsBase,
        driver,
        restDx,
        restDy,
      });
    }

    function runSpringAnimation() {
      if (springAnimationFrame != null) return;
      const step = () => {
        let moving = false;
        springStates.forEach((state) => {
          if (state.driver && state.restDx != null && state.restDy != null) {
            state.targetX = (state.driver.x ?? state.targetX) - state.restDx;
            state.targetY = (state.driver.y ?? state.targetY) - state.restDy;
          }
          const x = state.node.x ?? state.targetX;
          const y = state.node.y ?? state.targetY;
          const ax = (state.targetX - x) * 0.16;
          const ay = (state.targetY - y) * 0.16;
          state.vx = (state.vx + ax) * 0.84;
          state.vy = (state.vy + ay) * 0.84;
          state.node.x = x + state.vx;
          state.node.y = y + state.vy;

          if (
            Math.abs(state.targetX - (state.node.x ?? 0)) > 0.25 ||
            Math.abs(state.targetY - (state.node.y ?? 0)) > 0.25 ||
            Math.abs(state.vx) > 0.25 ||
            Math.abs(state.vy) > 0.25
          ) {
            moving = true;
          }
        });
        renderPositions();

        if (moving || draggingNode) {
          springAnimationFrame = window.requestAnimationFrame(step);
        } else {
          springStates.forEach((state) => {
            state.node.x = state.targetX;
            state.node.y = state.targetY;
            if (state.settleAsBase) {
              basePositions.set(state.node.id, { x: state.targetX, y: state.targetY });
            }
          });
          springStates.clear();
          springAnimationFrame = null;
          renderPositions();
        }
      };

      springAnimationFrame = window.requestAnimationFrame(step);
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

    renderPositions();
    captureBasePositions();

    nodeSel.call(
      d3
        .drag<SVGCircleElement, SimNode>()
        .on('start', (_, d) => {
          simulation.stop();
          captureBasePositions();
          stopSpringAnimation();
          springStates.clear();
          draggingNode = d;
          dragNeighborIds = new Set((neighborMap.get(d.id) || []).map(({ node }) => node.id));
          svg.style('cursor', 'grabbing');
          selectedNodeIdRef.current = d.id;
          setSelectedNodeId(d.id);
          highlightSelection(d.id);
        })
        .on('drag', (event, d) => {
          const start = basePositions.get(d.id) || { x: d.x ?? event.x, y: d.y ?? event.y };
          const dx = event.x - start.x;
          const dy = event.y - start.y;
          const neighbors = neighborMap.get(d.id) || [];
          d.x = event.x;
          d.y = event.y;
          neighbors.forEach(({ node }) => {
            const base = basePositions.get(node.id);
            if (!base) return;
            setSpringTarget(
              node,
              base.x + dx,
              base.y + dy,
              true,
              d,
              start.x - base.x,
              start.y - base.y,
            );
          });
          simNodes.forEach((node) => {
            if (node.id === d.id || dragNeighborIds.has(node.id)) return;
            const base = basePositions.get(node.id);
            if (!base) return;
            setSpringTarget(node, base.x + dx * 0.025, base.y + dy * 0.025, false);
          });
          runSpringAnimation();
          renderPositions();
        })
        .on('end', (_, d) => {
          draggingNode = null;
          basePositions.set(d.id, { x: d.x ?? 0, y: d.y ?? 0 });
          const neighbors = neighborMap.get(d.id) || [];
          neighbors.forEach(({ node }) => {
            const state = springStates.get(node.id);
            if (state) {
              state.settleAsBase = true;
              state.driver = undefined;
              state.restDx = undefined;
              state.restDy = undefined;
            }
          });
          simNodes.forEach((node) => {
            if (node.id === d.id || dragNeighborIds.has(node.id)) return;
            const base = basePositions.get(node.id);
            if (!base) return;
            setSpringTarget(node, base.x, base.y, false);
          });
          runSpringAnimation();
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

    simulation.on('tick', renderPositions);
    simulation.on('end', captureBasePositions);

    return () => {
      stopSpringAnimation();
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
            color: '#cbd5e1',
            fontSize: 12,
            background: 'rgba(15,23,42,0.8)',
            padding: '4px 8px',
            borderRadius: 6,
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
            background: 'rgba(15,23,42,0.92)',
            border: '1px solid rgba(148,163,184,0.4)',
            borderRadius: 6,
            color: '#e2e8f0',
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
