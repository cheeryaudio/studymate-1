// 引文图谱的状态与数据编排。页面只负责摆放，取数/展开/筛选/多选都在这里。
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { citationGraphApi, papersApi } from '../../api/client';
import { toast } from '../../stores/toastStore';
import type { CitationGraph, CitationNode } from '../../types';
import {
  DEFAULT_FILTERS,
  allNodes,
  buildScales,
  countRelations,
  visibleNodeIds,
  type GraphFilters,
  type LayoutMode,
} from './model';

export function useCitationGraph(paperId: string) {
  const [graph, setGraph] = useState<CitationGraph | null>(null);
  const [seedTitle, setSeedTitle] = useState('');
  const [loading, setLoading] = useState(true);       // 首次加载：占满画布
  const [refetching, setRefetching] = useState(false); // 展开/换种子：保留旧图
  const [error, setError] = useState<string | null>(null);

  const [expandIds, setExpandIds] = useState<string[]>([]);
  const [seedOverride, setSeedOverride] = useState<string | null>(null);

  const [layout, setLayout] = useState<LayoutMode>('cluster');
  const [filters, setFilters] = useState<GraphFilters>(DEFAULT_FILTERS);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoverId, setHoverId] = useState<string | null>(null);
  const [marked, setMarked] = useState<Set<string>>(new Set());
  const [addedIds, setAddedIds] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);

  const positionsRef = useRef<Map<string, { x: number; y: number }>>(new Map());
  const reqSeq = useRef(0);

  const load = useCallback(
    async (opts: { expand: string[]; seed: string | null; silent: boolean }) => {
      if (!paperId) return;
      const seq = ++reqSeq.current;
      if (opts.silent) setRefetching(true);
      else setLoading(true);
      setError(null);
      try {
        const g = await citationGraphApi.get(paperId, {
          expand: opts.expand.length ? opts.expand : undefined,
          seed_openalex_id: opts.seed || undefined,
        });
        if (seq !== reqSeq.current) return;
        setGraph(g);
      } catch (e) {
        if (seq !== reqSeq.current) return;
        const msg = (e as { message?: string })?.message || '加载引文图谱失败';
        if (opts.silent) toast.error(msg);
        else setError(msg);
      } finally {
        if (seq === reqSeq.current) {
          setLoading(false);
          setRefetching(false);
        }
      }
    },
    [paperId],
  );

  useEffect(() => {
    if (!paperId) return;
    void papersApi.getPaper(paperId).then((p) => setSeedTitle(p.title || '')).catch(() => {});
  }, [paperId]);

  useEffect(() => {
    void load({ expand: expandIds, seed: seedOverride, silent: graph !== null });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paperId, expandIds, seedOverride]);

  // ---- 派生 ----
  const nodes = useMemo(() => (graph ? allNodes(graph) : []), [graph]);
  const nodeById = useMemo(
    () => new Map(nodes.map((n) => [n.openalex_id, n])),
    [nodes],
  );
  const scales = useMemo(() => buildScales(nodes), [nodes]);
  const counts = useMemo(
    () => countRelations(nodes, graph?.edges || []),
    [nodes, graph],
  );
  const visibleIds = useMemo(() => visibleNodeIds(nodes, filters), [nodes, filters]);
  const selected = selectedId ? nodeById.get(selectedId) ?? null : null;

  const seedSet = useMemo(
    () => new Set(graph?.seed_ids || (graph ? [graph.seed_id] : [])),
    [graph],
  );

  /** 当前筛选下、且不在库里的节点 —— 批量入库的候选 */
  const outsideVisible = useMemo(
    () =>
      nodes.filter(
        (n) => visibleIds.has(n.openalex_id) && !n.in_library && !addedIds.has(n.openalex_id) && n.relation !== 'seed',
      ),
    [nodes, visibleIds, addedIds],
  );

  // ---- 动作 ----
  const expand = useCallback(
    (oaId: string) => {
      if (seedSet.has(oaId)) {
        toast.info('这篇已经是种子了');
        return;
      }
      const node = nodeById.get(oaId);
      setExpandIds((prev) => (prev.includes(oaId) ? prev : [...prev, oaId]));
      toast.info(`正在展开《${(node?.title || '').slice(0, 28)}…》的引文网络`);
    },
    [seedSet, nodeById],
  );

  const collapse = useCallback((oaId: string) => {
    setExpandIds((prev) => prev.filter((x) => x !== oaId));
  }, []);

  const resetSeeds = useCallback(() => {
    setExpandIds([]);
    positionsRef.current.clear();
  }, []);

  const pickSeed = useCallback((oaId: string) => {
    positionsRef.current.clear();
    setExpandIds([]);
    setSeedOverride(oaId);
  }, []);

  const toggleMark = useCallback((oaId: string) => {
    setMarked((prev) => {
      const next = new Set(prev);
      if (next.has(oaId)) next.delete(oaId);
      else next.add(oaId);
      return next;
    });
  }, []);

  const markAllOutside = useCallback(() => {
    setMarked(new Set(outsideVisible.map((n) => n.openalex_id)));
  }, [outsideVisible]);

  const clearMarks = useCallback(() => setMarked(new Set()), []);

  const payloadOf = (n: CitationNode) => ({
    title: n.title,
    doi: n.doi,
    openalex_id: n.openalex_id,
    year: n.year,
    authors: n.authors,
  });

  const addOne = useCallback(async (n: CitationNode) => {
    setBusy(true);
    try {
      await citationGraphApi.add(payloadOf(n));
      setAddedIds((prev) => new Set(prev).add(n.openalex_id));
      toast.success('已加入文献库并开始下载');
    } catch (e) {
      toast.error((e as { message?: string })?.message || '加入失败');
    } finally {
      setBusy(false);
    }
  }, []);

  const addMarked = useCallback(async () => {
    const items = [...marked]
      .map((id) => nodeById.get(id))
      .filter((n): n is CitationNode => !!n && !n.in_library && !addedIds.has(n.openalex_id));
    if (!items.length) {
      toast.info('选中的文献都已在库里了');
      return;
    }
    setBusy(true);
    try {
      const res = await citationGraphApi.addBatch(items.map(payloadOf));
      setAddedIds((prev) => {
        const next = new Set(prev);
        res.results.filter((r) => r.ok && r.openalex_id).forEach((r) => next.add(r.openalex_id!));
        return next;
      });
      setMarked(new Set());
      if (res.failed) toast.info(`加入 ${res.added} 篇，${res.failed} 篇跳过（多为已在库中）`);
      else toast.success(`已加入 ${res.added} 篇并开始下载`);
    } catch (e) {
      toast.error((e as { message?: string })?.message || '批量加入失败');
    } finally {
      setBusy(false);
    }
  }, [marked, nodeById, addedIds]);

  return {
    // 数据
    graph, nodes, nodeById, scales, counts, seedTitle, seedSet,
    loading, refetching, error,
    // 视图状态
    layout, setLayout,
    filters, setFilters,
    visibleIds,
    selectedId, setSelectedId, selected,
    hoverId, setHoverId,
    marked, toggleMark, markAllOutside, clearMarks,
    addedIds, busy, outsideVisible,
    expandIds, positionsRef,
    // 动作
    reload: () => load({ expand: expandIds, seed: seedOverride, silent: false }),
    expand, collapse, resetSeeds, pickSeed, addOne, addMarked,
  };
}

export type CitationGraphState = ReturnType<typeof useCitationGraph>;
