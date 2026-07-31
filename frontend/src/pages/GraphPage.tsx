import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { papersApi } from '../api/client';
import { graphApi } from '../api/graphApi';
import { KnowledgeGraph } from '../components/KnowledgeGraph';
import { useChatStore } from '../stores/chatStore';
import { toast } from '../stores/toastStore';
import type { EntityDetail, GraphData, GraphEntityType, GraphNode, Paper } from '../types';
import { C, GRAPH_NODE_HIGHLIGHT_STROKE, GRAPH_TYPE_COLORS } from '../theme/colors';

const ENTITY_TYPES: GraphEntityType[] = [
  'Method',
  'Dataset',
  'Task',
  'Metric',
  'Institution',
  'Concept',
];

const TYPE_COLORS: Record<GraphEntityType, string> = { ...GRAPH_TYPE_COLORS };

export function GraphPage() {
  const navigate = useNavigate();
  const setChatIntent = useChatStore((s) => s.setChatIntent);
  const [mode, setMode] = useState<'global' | 'paper'>('global');
  const [papers, setPapers] = useState<Paper[]>([]);
  const [selectedPaperId, setSelectedPaperId] = useState<string>('');
  const [threshold, setThreshold] = useState(0.6);
  const [selectedTypes, setSelectedTypes] = useState<Set<GraphEntityType>>(new Set(ENTITY_TYPES));
  const [data, setData] = useState<GraphData | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null);
  const [detail, setDetail] = useState<EntityDetail | null>(null);
  const [highlightedIds, setHighlightedIds] = useState<Set<string>>(new Set());
  const [editName, setEditName] = useState('');
  const [editAliases, setEditAliases] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [relationTargetId, setRelationTargetId] = useState('');
  const [relationType, setRelationType] = useState('related_to');
  const [relationWeight, setRelationWeight] = useState(1);
  const [savingEntity, setSavingEntity] = useState(false);
  const [savingRelation, setSavingRelation] = useState(false);

  useEffect(() => {
    void (async () => {
      try {
        const res = await papersApi.getPapers({ status: 'vectorized', page: 1, page_size: 100 });
        setPapers(res.items);
        if (res.items.length > 0) setSelectedPaperId((prev) => prev || res.items[0].id);
      } catch {
        setPapers([]);
      }
    })();
  }, []);

  useEffect(() => {
    void loadGraphData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, selectedPaperId]);

  const filteredData = useMemo(() => {
    if (!data) return null;
    const nodes = data.nodes.filter(
      (n) => n.importance_score >= threshold && selectedTypes.has(n.type as GraphEntityType),
    );
    const idSet = new Set(nodes.map((n) => n.id));
    const links = data.links.filter((l) => {
      const source = typeof l.source === 'string' ? l.source : l.source.id;
      const target = typeof l.target === 'string' ? l.target : l.target.id;
      return idSet.has(source) && idSet.has(target);
    });
    return {
      nodes,
      links,
      stats: {
        ...data.stats,
        filtered_nodes: nodes.length,
        filtered_links: links.length,
      },
    };
  }, [data, selectedTypes, threshold]);

  const highlightedNodeIds = useMemo(() => Array.from(highlightedIds), [highlightedIds]);
  const relationTargets = useMemo(
    () => (filteredData?.nodes || []).filter((n) => n.id !== selectedNode?.id),
    [filteredData?.nodes, selectedNode?.id],
  );

  useEffect(() => {
    if (!selectedNode) {
      setEditName('');
      setEditAliases('');
      setEditDescription('');
      setRelationTargetId('');
      return;
    }
    const entity = detail?.entity || selectedNode;
    setEditName(entity.name || '');
    setEditAliases((entity.aliases || []).join(', '));
    setEditDescription(entity.description || '');
    setRelationTargetId((prev) =>
      prev && prev !== selectedNode.id && relationTargets.some((n) => n.id === prev)
        ? prev
        : relationTargets[0]?.id || '',
    );
  }, [detail?.entity, relationTargets, selectedNode]);

  async function loadGraphData() {
    setIsLoading(true);
    try {
      const res = await graphApi.getData({
        paper_id: mode === 'paper' && selectedPaperId ? selectedPaperId : undefined,
      });
      setData(res);
      setSelectedNode(null);
      setDetail(null);
    } catch {
      toast.error('加载图谱失败');
      setData(null);
    } finally {
      setIsLoading(false);
    }
  }

  async function handleExtract() {
    setExtracting(true);
    try {
      if (mode === 'paper') {
        if (!selectedPaperId) {
          toast.error('请先选择文献');
          return;
        }
        await graphApi.extractPaper(selectedPaperId);
      } else {
        await graphApi.extractAll();
      }
      toast.success('图谱提取任务已提交');
    } catch {
      toast.error('提取任务提交失败');
    } finally {
      setExtracting(false);
    }
  }

  function toggleType(tp: GraphEntityType) {
    setSelectedTypes((prev) => {
      const next = new Set(prev);
      if (next.has(tp)) {
        next.delete(tp);
      } else {
        next.add(tp);
      }
      return next;
    });
  }

  async function handleNodeClick(node: GraphNode) {
    setSelectedNode(node);
    try {
      const res = await graphApi.getEntityDetail(node.id);
      setDetail(res);
    } catch {
      setDetail(null);
    }
  }

  function toggleHighlight(nodeId: string) {
    setHighlightedIds((prev) => {
      const next = new Set(prev);
      if (next.has(nodeId)) {
        next.delete(nodeId);
      } else {
        next.add(nodeId);
      }
      return next;
    });
  }

  async function saveSelectedEntity() {
    if (!selectedNode) return;
    const name = editName.trim();
    if (!name) {
      toast.error('名称不能为空');
      return;
    }
    setSavingEntity(true);
    try {
      const updated = await graphApi.updateEntity(selectedNode.id, {
        name,
        aliases: editAliases
          .split(/[,，]/)
          .map((x) => x.trim())
          .filter(Boolean),
        description: editDescription.trim(),
      });
      setSelectedNode(updated);
      setDetail((prev) => (prev ? { ...prev, entity: updated } : prev));
      setData((prev) =>
        prev
          ? {
              ...prev,
              nodes: prev.nodes.map((n) => (n.id === updated.id ? { ...n, ...updated } : n)),
            }
          : prev,
      );
      toast.success('节点已保存');
    } catch {
      toast.error('保存节点失败');
    } finally {
      setSavingEntity(false);
    }
  }

  async function createRelationFromSelected() {
    if (!selectedNode || !relationTargetId) return;
    setSavingRelation(true);
    try {
      const rel = await graphApi.createRelation({
        source_id: selectedNode.id,
        target_id: relationTargetId,
        relation_type: relationType.trim() || 'related_to',
        weight: relationWeight,
      });
      setData((prev) => {
        if (!prev) return prev;
        const rest = prev.links.filter((x) => x.id !== rel.id);
        return {
          ...prev,
          links: [...rest, rel],
          stats: {
            ...prev.stats,
            total_links: rest.length === prev.links.length ? prev.stats.total_links + 1 : prev.stats.total_links,
            filtered_links: rest.length === prev.links.length ? prev.stats.filtered_links + 1 : prev.stats.filtered_links,
          },
        };
      });
      const refreshed = await graphApi.getEntityDetail(selectedNode.id);
      setDetail(refreshed);
      toast.success('关系已建立');
    } catch {
      toast.error('建立关系失败');
    } finally {
      setSavingRelation(false);
    }
  }

  const nodesCount = filteredData?.nodes.length || 0;
  const linksCount = filteredData?.links.length || 0;

  const selectedTitle =
    papers.find((p) => p.id === selectedPaperId)?.title?.trim() || '当前文献';

  return (
    <div style={{ height: '100%', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      {/* 单条工具栏：原本「对话快捷入口」和「筛选」各占一行，
          两条 56px 横条把画布往下压掉一百多像素，且两行按钮视觉权重分不出主次。 */}
      <div
        style={{
          flexShrink: 0,
          minHeight: 52,
          background: `var(--bg-secondary, ${C.panel})`,
          borderBottom: `1px solid var(--border, ${C.border})`,
          padding: '8px 44px 8px 20px',
          display: 'flex',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 14,
        }}
      >
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" onClick={() => setMode('global')} style={toggleBtn(mode === 'global')}>
            全库图谱
          </button>
          <button type="button" onClick={() => setMode('paper')} style={toggleBtn(mode === 'paper')}>
            文献子图
          </button>
        </div>

        {mode === 'paper' && (
          <select
            value={selectedPaperId}
            onChange={(e) => setSelectedPaperId(e.target.value)}
            style={controlStyle}
          >
            {papers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.title}
              </option>
            ))}
          </select>
        )}

        <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
          重要性 ≥ {threshold.toFixed(2)}
          <input
            type="range"
            min={0.3}
            max={1}
            step={0.05}
            value={threshold}
            onChange={(e) => setThreshold(Number(e.target.value))}
          />
        </label>

        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          {/* 类型开关兼作图例：此前画布上只有彩色节点、没有任何颜色对照 */}
          {ENTITY_TYPES.map((tp) => (
            <label key={tp} style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 12 }}>
              <input
                type="checkbox"
                checked={selectedTypes.has(tp)}
                onChange={() => toggleType(tp)}
              />
              <span
                aria-hidden
                style={{
                  width: 8,
                  height: 8,
                  borderRadius: 999,
                  flexShrink: 0,
                  background: TYPE_COLORS[tp] || C.slate,
                  opacity: selectedTypes.has(tp) ? 1 : 0.35,
                }}
              />
              {tp}
            </label>
          ))}
        </div>

        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 12, color: C.muted, whiteSpace: 'nowrap' }}>
            节点 {nodesCount} / 边 {linksCount}
          </span>
          <button
            type="button"
            style={chatShortcutBtn()}
            title="在对话中为全库抽取图谱"
            onClick={() => {
              setChatIntent('为全部已向量化文献抽取知识图谱', 'agent');
              navigate('/chat');
            }}
          >
            抽取全库
          </button>
          {selectedPaperId ? (
            <button
              type="button"
              style={chatShortcutBtn()}
              title="在对话中为当前文献抽取图谱"
              onClick={() => {
                setChatIntent(`为文献《${selectedTitle}》抽取知识图谱`, 'agent');
                navigate('/chat');
              }}
            >
              抽取本篇
            </button>
          ) : null}
          <button
            type="button"
            title="强制重建图谱"
            onClick={() => void handleExtract()}
            style={extractBtnSecondary}
            disabled={extracting}
          >
            {extracting ? '提交中...' : '重建图谱'}
          </button>
        </div>
      </div>

      <div style={{ flex: 1, display: 'flex', overflow: 'hidden' }}>
        <div style={{ flex: 1, background: C.bg }}>
          {isLoading ? (
            <div style={emptyStyle}>图谱加载中...</div>
          ) : !filteredData || filteredData.nodes.length === 0 ? (
            <div style={emptyStyle}>暂无图谱数据</div>
          ) : (
            <KnowledgeGraph
              nodes={filteredData.nodes}
              links={filteredData.links}
              highlightedNodeIds={highlightedNodeIds}
              onNodeClick={(n) => void handleNodeClick(n)}
              onNodeDoubleClick={(n) => void handleNodeClick(n)}
            />
          )}
        </div>

        <aside
          style={{
            width: 280,
            flexShrink: 0,
            background: `var(--bg-secondary, ${C.panel})`,
            borderLeft: `1px solid var(--border, ${C.border})`,
            padding: 14,
            overflowY: 'auto',
          }}
        >
          {!selectedNode ? (
            <div style={{ color: C.muted }}>点击节点查看详情</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'flex-start' }}>
                <div style={{ fontSize: 20, fontWeight: 700, minWidth: 0 }}>{selectedNode.name}</div>
                <button
                  type="button"
                  onClick={() => toggleHighlight(selectedNode.id)}
                  style={smallBtn(highlightedIds.has(selectedNode.id))}
                >
                  {highlightedIds.has(selectedNode.id) ? '取消高亮' : '高亮'}
                </button>
              </div>
              <span
                style={{
                  alignSelf: 'flex-start',
                  fontSize: 12,
                  background: TYPE_COLORS[selectedNode.type as GraphEntityType] || C.slate,
                  color: C.white,
                  borderRadius: 8,
                  padding: '2px 8px',
                }}
              >
                {selectedNode.type}
              </span>
              <div>
                <div style={{ fontSize: 12, marginBottom: 4 }}>
                  重要性 {selectedNode.importance_score.toFixed(2)}
                </div>
                <div style={{ height: 8, background: C.border, borderRadius: 8, overflow: 'hidden' }}>
                  <div
                    style={{
                      width: `${Math.round(selectedNode.importance_score * 100)}%`,
                      background:
                        TYPE_COLORS[selectedNode.type as GraphEntityType] || C.slate,
                      height: '100%',
                    }}
                  />
                </div>
              </div>
              <div style={{ fontSize: 13, color: C.textSecondary, lineHeight: 1.5 }}>
                {detail?.entity.description || selectedNode.description || '暂无描述'}
              </div>
              <div style={panelBlock}>
                <div style={{ fontSize: 13, marginBottom: 8 }}>编辑节点</div>
                <label style={fieldLabel}>名称</label>
                <input value={editName} onChange={(e) => setEditName(e.target.value)} style={fieldInput} />
                <label style={fieldLabel}>昵称 / 别名（逗号分隔）</label>
                <input value={editAliases} onChange={(e) => setEditAliases(e.target.value)} style={fieldInput} />
                <label style={fieldLabel}>描述</label>
                <textarea
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                  rows={3}
                  style={{ ...fieldInput, resize: 'vertical', height: 'auto' }}
                />
                <button
                  type="button"
                  onClick={() => void saveSelectedEntity()}
                  disabled={savingEntity}
                  style={primarySmallBtn(savingEntity)}
                >
                  {savingEntity ? '保存中...' : '保存节点'}
                </button>
              </div>
              <div style={panelBlock}>
                <div style={{ fontSize: 13, marginBottom: 8 }}>手动建立连接</div>
                <label style={fieldLabel}>目标节点</label>
                <select
                  value={relationTargetId}
                  onChange={(e) => setRelationTargetId(e.target.value)}
                  style={fieldInput}
                >
                  {relationTargets.map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.name}
                    </option>
                  ))}
                </select>
                <label style={fieldLabel}>关系类型</label>
                <input value={relationType} onChange={(e) => setRelationType(e.target.value)} style={fieldInput} />
                <label style={fieldLabel}>强度 {relationWeight.toFixed(1)}</label>
                <input
                  type="range"
                  min={0.1}
                  max={10}
                  step={0.1}
                  value={relationWeight}
                  onChange={(e) => setRelationWeight(Number(e.target.value))}
                  style={{ width: '100%', marginBottom: 10 }}
                />
                <button
                  type="button"
                  onClick={() => void createRelationFromSelected()}
                  disabled={savingRelation || !relationTargetId}
                  style={primarySmallBtn(savingRelation || !relationTargetId)}
                >
                  {savingRelation ? '建立中...' : '建立连接'}
                </button>
              </div>
              <div>
                <div style={{ fontSize: 13, marginBottom: 6 }}>出现文献</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(detail?.papers || []).map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => navigate('/papers')}
                      style={{
                        textAlign: 'left',
                        border: `1px solid ${C.border}`,
                        background: C.card,
                        color: C.text,
                        borderRadius: 8,
                        padding: '6px 8px',
                        cursor: 'pointer',
                        fontSize: 12,
                      }}
                    >
                      {p.title}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <div style={{ fontSize: 13, marginBottom: 6 }}>相关关系</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(detail?.relations || []).map((rel) => {
                    const targetName =
                      rel.target_name || (typeof rel.target === 'string' ? rel.target : rel.target.name);
                    return (
                      <div
                        key={rel.id}
                        style={{
                          border: `1px solid ${C.border}`,
                          background: C.card,
                          borderRadius: 8,
                          padding: '6px 8px',
                          fontSize: 12,
                        }}
                      >
                        {rel.relation_type} 到 {targetName}
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}

const controlStyle: React.CSSProperties = {
  border: `1px solid ${C.border}`,
  background: C.card,
  color: C.text,
  borderRadius: 8,
  height: 34,
  padding: '0 10px',
  minWidth: 220,
};

function toggleBtn(active: boolean): React.CSSProperties {
  return {
    border: `1px solid ${active ? C.accent : C.border}`,
    background: active ? C.card : 'transparent',
    color: active ? C.text : C.muted,
    borderRadius: 8,
    height: 34,
    padding: '0 10px',
    cursor: 'pointer',
  };
}

const extractBtnSecondary: React.CSSProperties = {
  border: `1px solid ${C.borderStrong}`,
  background: 'transparent',
  color: C.muted,
  borderRadius: 8,
  height: 34,
  padding: '0 12px',
  cursor: 'pointer',
  fontSize: 12,
};

const panelBlock: React.CSSProperties = {
  border: `1px solid ${C.border}`,
  background: C.card,
  borderRadius: 10,
  padding: 10,
};

const fieldLabel: React.CSSProperties = {
  display: 'block',
  fontSize: 11,
  color: C.muted,
  marginBottom: 4,
};

const fieldInput: React.CSSProperties = {
  width: '100%',
  boxSizing: 'border-box',
  border: `1px solid ${C.border}`,
  background: C.bg,
  color: C.text,
  borderRadius: 8,
  padding: '7px 8px',
  fontSize: 12,
  marginBottom: 10,
  outline: 'none',
};

function primarySmallBtn(disabled: boolean): React.CSSProperties {
  return {
    width: '100%',
    border: 'none',
    background: disabled ? C.borderStrong : C.accentBtn,
    color: disabled ? C.muted : C.accentBtnText,
    borderRadius: 8,
    padding: '8px 10px',
    cursor: disabled ? 'not-allowed' : 'pointer',
    fontSize: 12,
    fontWeight: 600,
  };
}

function smallBtn(active: boolean): React.CSSProperties {
  return {
    flexShrink: 0,
    border: `1px solid ${active ? GRAPH_NODE_HIGHLIGHT_STROKE : C.border}`,
    background: active ? 'rgba(251, 191, 36, 0.12)' : C.card,
    color: active ? GRAPH_NODE_HIGHLIGHT_STROKE : C.textSecondary,
    borderRadius: 8,
    padding: '5px 8px',
    cursor: 'pointer',
    fontSize: 12,
  };
}

const emptyStyle: React.CSSProperties = {
  width: '100%',
  height: '100%',
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'center',
  color: C.muted,
};

function chatShortcutBtn(): React.CSSProperties {
  return {
    border: `1px solid ${C.border}`,
    background: 'transparent',
    color: C.text,
    borderRadius: 8,
    padding: '5px 10px',
    cursor: 'pointer',
    fontSize: 12,
    fontWeight: 600,
  };
}
