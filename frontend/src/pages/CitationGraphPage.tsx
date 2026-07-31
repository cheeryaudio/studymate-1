// 引文网络图谱页（重构版）。这里只负责布局与串接，逻辑都在 features/citationGraph/。
//
// 与旧版的关键差别：图的结构来自**节点间**的相似度边（文献耦合 + 共被引），
// 不再是所有节点都只连种子的星爆；视觉编码统一为 明度=年份 / 大小=被引 / 绿环=在库；
// 交互补齐了展开、悬停聚焦、搜索、阈值筛选、多选批量入库和三种布局。
import { useRef } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Loader2, RefreshCw } from 'lucide-react';

import { C } from '../theme/colors';
import {
  Controls,
  GraphCanvas,
  NodeDetail,
  SeedBanner,
  useCitationGraph,
  type GraphCanvasHandle,
} from '../features/citationGraph';

export function CitationGraphPage() {
  const { paperId = '' } = useParams();
  const navigate = useNavigate();
  const canvasRef = useRef<GraphCanvasHandle>(null);
  const s = useCitationGraph(paperId);

  const showCanvas = !!s.graph && !s.loading && !s.error;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {/* 头部。右侧 44px 给收起态的侧栏把手让位 */}
      <header style={header}>
        <button onClick={() => navigate(-1)} style={backBtn}>
          <ArrowLeft size={14} /> 返回
        </button>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 15, fontWeight: 700, color: C.text }}>引文网络图谱</div>
          <div style={subtitle} title={s.seedTitle}>{s.seedTitle || paperId}</div>
        </div>
        {s.refetching && (
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, color: C.muted }}>
            <Loader2 size={13} style={spin} /> 正在合并新的引文网络…
          </span>
        )}
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 12 }}>
          <ScaleLegend yearRange={s.scales.yearRange} />
          <button onClick={s.reload} style={iconBtn} title="重新拉取">
            <RefreshCw size={14} />
          </button>
        </div>
      </header>

      {s.graph && (
        <SeedBanner
          confidence={s.graph.seed_confidence ?? 1}
          resolvedBy={s.graph.seed_resolved_by ?? 'doi'}
          candidates={s.graph.seed_candidates ?? []}
          onPick={s.pickSeed}
        />
      )}

      {showCanvas && (
        <Controls
          layout={s.layout}
          onLayout={s.setLayout}
          filters={s.filters}
          onFilters={s.setFilters}
          counts={s.counts}
          yearRange={s.scales.yearRange}
          markedCount={s.marked.size}
          outsideCount={s.outsideVisible.length}
          busy={s.busy}
          onMarkAllOutside={s.markAllOutside}
          onClearMarks={s.clearMarks}
          onAddMarked={s.addMarked}
          onFit={() => canvasRef.current?.fit()}
          onReheat={() => canvasRef.current?.reheat()}
          expandCount={s.expandIds.length}
          onResetSeeds={s.resetSeeds}
        />
      )}

      <div style={{ flex: 1, display: 'flex', minHeight: 0 }}>
        <div style={{ flex: 1, position: 'relative', background: C.bg, minWidth: 0 }}>
          {s.loading && (
            <Centered>
              <Loader2 size={18} style={spin} />
              &nbsp;正在从 OpenAlex 拉取引文网络并计算相似度…
            </Centered>
          )}

          {s.error && !s.loading && (
            <Centered>
              <div style={{ textAlign: 'center', color: C.muted, maxWidth: 440 }}>
                <div style={{ marginBottom: 8, color: C.text }}>{s.error}</div>
                <div style={{ fontSize: 12, marginBottom: 14 }}>
                  该文献可能缺少 DOI 或未被 OpenAlex 收录。
                </div>
                <button onClick={s.reload} style={retryBtn}>
                  <RefreshCw size={13} /> 重试
                </button>
              </div>
            </Centered>
          )}

          {showCanvas && s.graph && (
            <>
              <GraphCanvas
                ref={canvasRef}
                nodes={s.nodes}
                edges={s.graph.edges}
                layout={s.layout}
                visibleIds={s.visibleIds}
                query={s.filters.query}
                hoverId={s.hoverId}
                selectedId={s.selectedId}
                marked={s.marked}
                positionsRef={s.positionsRef}
                onHover={s.setHoverId}
                onSelect={s.setSelectedId}
                onExpand={s.expand}
                onToggleMark={s.toggleMark}
              />
              {s.nodes.length <= 1 && (
                <Centered>
                  <div style={{ textAlign: 'center', color: C.muted, maxWidth: 380 }}>
                    OpenAlex 上这篇没有可用的参考文献 / 被引记录。
                    <div style={{ fontSize: 12, marginTop: 6 }}>
                      会议摘要、报告类文献常见此情况。
                    </div>
                  </div>
                </Centered>
              )}
              <div style={hint}>
                双击节点 = 展开它的引文网络 · Shift+点击 = 多选 · 悬停 = 只看它的关联 · 滚轮缩放
              </div>
              {s.refetching && <div style={veil} />}
            </>
          )}
        </div>

        {s.selected && s.graph && (
          <NodeDetail
            node={s.selected}
            edges={s.graph.edges}
            nodeById={s.nodeById}
            isSeed={s.seedSet.has(s.selected.openalex_id)}
            added={s.addedIds.has(s.selected.openalex_id)}
            busy={s.busy}
            marked={s.marked.has(s.selected.openalex_id)}
            onClose={() => s.setSelectedId(null)}
            onOpenReader={(pid) => navigate(`/papers/${pid}/read`)}
            onAdd={s.addOne}
            onExpand={s.expand}
            onCollapse={s.collapse}
            onToggleMark={s.toggleMark}
            onFocus={(id) => {
              s.setSelectedId(id);
              canvasRef.current?.focus(id);
            }}
          />
        )}
      </div>
    </div>
  );
}

/** 头部的视觉编码说明：大小＝被引，明度＝年份 */
function ScaleLegend({ yearRange }: { yearRange: [number, number] }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 14, fontSize: 11, color: C.placeholder }}>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
        <svg width="34" height="14">
          <circle cx="5" cy="7" r="3" fill="#a1a1aa" />
          <circle cx="15" cy="7" r="5" fill="#a1a1aa" />
          <circle cx="27" cy="7" r="7" fill="#a1a1aa" />
        </svg>
        被引量
      </span>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
        <span style={{
          width: 44, height: 9, borderRadius: 5,
          background: 'linear-gradient(90deg,#4b4b52,#ffffff)',
        }} />
        {yearRange[0]}–{yearRange[1]}
      </span>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
        <span style={{ width: 10, height: 10, borderRadius: 5, border: '2px solid #10b981' }} />
        在库
      </span>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
        <span style={{ width: 10, height: 10, borderRadius: 5, background: '#fbbf24' }} />
        种子
      </span>
    </div>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div style={{
      position: 'absolute', inset: 0, display: 'flex', alignItems: 'center',
      justifyContent: 'center', color: C.muted, fontSize: 13, pointerEvents: 'none',
    }}>
      <div style={{ pointerEvents: 'auto' }}>{children}</div>
    </div>
  );
}

const spin: React.CSSProperties = { animation: 'spin 1s linear infinite' };

const header: React.CSSProperties = {
  padding: '12px 44px 12px 20px', borderBottom: `1px solid ${C.border}`,
  display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap',
};
const subtitle: React.CSSProperties = {
  fontSize: 12, color: C.muted, overflow: 'hidden', textOverflow: 'ellipsis',
  whiteSpace: 'nowrap', maxWidth: 460,
};
const backBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 11px',
  borderRadius: 8, border: `1px solid ${C.border}`, background: 'transparent',
  color: C.text, fontSize: 13, cursor: 'pointer',
};
const iconBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
  width: 28, height: 28, borderRadius: 7, border: `1px solid ${C.border}`,
  background: 'transparent', color: C.muted, cursor: 'pointer',
};
const retryBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 6, padding: '7px 14px',
  borderRadius: 8, border: 'none', background: C.accentBtn, color: C.accentBtnText,
  fontSize: 13, fontWeight: 600, cursor: 'pointer',
};
const hint: React.CSSProperties = {
  position: 'absolute', left: 14, bottom: 12, fontSize: 11, color: C.placeholder,
  pointerEvents: 'none', background: 'rgba(0,0,0,0.55)', padding: '4px 9px', borderRadius: 6,
};
const veil: React.CSSProperties = {
  position: 'absolute', inset: 0, background: 'rgba(0,0,0,0.35)', pointerEvents: 'none',
};
