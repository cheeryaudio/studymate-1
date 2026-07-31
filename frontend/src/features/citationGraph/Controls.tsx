// 工具条：布局切换 + 搜索 + 筛选（同时充当图例）+ 多选批量操作 + 视图控制。
// 图例和筛选合成一个控件：看到的每个色块都能点，点了就是筛选 —— 少一层认知负担。
import { useState } from 'react';
import {
  Check, Crosshair, Filter, Layers, Plus, RotateCcw, Search, Sparkles, X,
} from 'lucide-react';

import { C } from '../../theme/colors';
import {
  GC, LAYOUT_HINT, LAYOUT_LABEL, RELATION_SHORT,
  type GraphFilters, type LayoutMode, type RelationCounts,
} from './model';

interface Props {
  layout: LayoutMode;
  onLayout: (l: LayoutMode) => void;
  filters: GraphFilters;
  onFilters: (f: GraphFilters) => void;
  counts: RelationCounts;
  yearRange: [number, number];
  markedCount: number;
  outsideCount: number;
  busy: boolean;
  onMarkAllOutside: () => void;
  onClearMarks: () => void;
  onAddMarked: () => void;
  onFit: () => void;
  onReheat: () => void;
  expandCount: number;
  onResetSeeds: () => void;
}

export function Controls(p: Props) {
  const [showFilter, setShowFilter] = useState(false);
  const f = p.filters;
  const set = (patch: Partial<GraphFilters>) => p.onFilters({ ...f, ...patch });
  const toggleRel = (k: keyof GraphFilters['relations']) =>
    set({ relations: { ...f.relations, [k]: !f.relations[k] } });

  return (
    <div style={bar}>
      {/* 布局 */}
      <div style={segment} title={LAYOUT_HINT[p.layout]}>
        <Layers size={13} style={{ color: C.muted, marginLeft: 6, flexShrink: 0 }} />
        {(['cluster', 'timeline', 'flow'] as LayoutMode[]).map((l) => (
          <button
            key={l}
            onClick={() => p.onLayout(l)}
            title={LAYOUT_HINT[l]}
            style={{ ...segBtn, ...(p.layout === l ? segBtnOn : null) }}
          >
            {LAYOUT_LABEL[l]}
          </button>
        ))}
      </div>

      {/* 关系筛选 = 图例 */}
      <div style={{ display: 'flex', gap: 6 }}>
        {(['reference', 'citation', 'related'] as const).map((k) => (
          <button
            key={k}
            onClick={() => toggleRel(k)}
            title={f.relations[k] ? '点击隐藏这类节点' : '点击显示这类节点'}
            style={{
              ...chip,
              opacity: f.relations[k] ? 1 : 0.4,
              borderColor: f.relations[k] ? C.borderStrong : C.border,
            }}
          >
            {k === 'related' ? <DashMark /> : <ArrowMark flip={k === 'citation'} />}
            {RELATION_SHORT[k]} {p.counts[k]}
          </button>
        ))}
        <button
          onClick={() => set({ onlyOutside: !f.onlyOutside })}
          title="只看不在文献库里的（可批量加入）"
          style={{ ...chip, opacity: f.onlyOutside ? 1 : 0.75, borderColor: f.onlyOutside ? GC.inLibraryRing : C.border }}
        >
          <span style={{ width: 9, height: 9, borderRadius: 5, border: `2px solid ${GC.inLibraryRing}` }} />
          库内 {p.counts.inLibrary} / 外 {p.counts.outside}
        </button>
        <span style={{ ...chip, borderColor: C.border, cursor: 'default', color: C.muted }} title="节点之间的内容相似度连线（共享参考文献 / 被同批文献一起引用）">
          <Sparkles size={11} /> 相似边 {p.counts.similarEdges}
        </span>
      </div>

      {/* 搜索 */}
      <div style={searchWrap}>
        <Search size={13} style={{ color: C.placeholder, flexShrink: 0 }} />
        <input
          value={f.query}
          onChange={(e) => set({ query: e.target.value })}
          placeholder="搜索标题 / 作者 / 期刊"
          style={searchInput}
        />
        {f.query && (
          <button onClick={() => set({ query: '' })} style={iconBtn} title="清空">
            <X size={12} />
          </button>
        )}
      </div>

      <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
        {p.markedCount > 0 && (
          <>
            <span style={{ fontSize: 12, color: C.text }}>已选 {p.markedCount}</span>
            <button onClick={p.onAddMarked} disabled={p.busy} style={{ ...primaryChip, opacity: p.busy ? 0.6 : 1 }}>
              <Plus size={12} /> 批量入库
            </button>
            <button onClick={p.onClearMarks} style={iconBtn} title="取消选择">
              <X size={13} />
            </button>
          </>
        )}
        {p.markedCount === 0 && p.outsideCount > 0 && (
          <button onClick={p.onMarkAllOutside} style={ghostChip} title="Shift+点击节点也可以逐个选">
            <Check size={12} /> 选中全部库外 {p.outsideCount}
          </button>
        )}
        {p.expandCount > 0 && (
          <button onClick={p.onResetSeeds} style={ghostChip} title="回到单一种子">
            <RotateCcw size={12} /> 收起展开 ({p.expandCount})
          </button>
        )}
        <button onClick={() => setShowFilter((v) => !v)} style={{ ...ghostChip, borderColor: showFilter ? C.borderStrong : C.border }}>
          <Filter size={12} /> 阈值
        </button>
        <button onClick={p.onFit} style={iconBtn} title="缩放到全图">
          <Crosshair size={14} />
        </button>
        <button onClick={p.onReheat} style={iconBtn} title="重新布局">
          <RotateCcw size={14} />
        </button>
      </div>

      {showFilter && (
        <div style={filterPanel}>
          <Row label={`最少被引 ${f.minCitations}`}>
            <input
              type="range" min={0} max={200} step={5}
              value={f.minCitations}
              onChange={(e) => set({ minCitations: Number(e.target.value) })}
              style={{ width: '100%' }}
            />
          </Row>
          <Row label={`年份 ${f.yearFrom ?? p.yearRange[0]} – ${f.yearTo ?? p.yearRange[1]}`}>
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                type="range" min={p.yearRange[0]} max={p.yearRange[1]}
                value={f.yearFrom ?? p.yearRange[0]}
                onChange={(e) => set({ yearFrom: Number(e.target.value) })}
                style={{ flex: 1 }}
              />
              <input
                type="range" min={p.yearRange[0]} max={p.yearRange[1]}
                value={f.yearTo ?? p.yearRange[1]}
                onChange={(e) => set({ yearTo: Number(e.target.value) })}
                style={{ flex: 1 }}
              />
            </div>
          </Row>
          <button
            onClick={() => set({ minCitations: 0, yearFrom: null, yearTo: null, onlyOutside: false })}
            style={{ ...ghostChip, width: '100%', justifyContent: 'center' }}
          >
            重置阈值
          </button>
        </div>
      )}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ fontSize: 11, color: C.muted, marginBottom: 6 }}>{label}</div>
      {children}
    </div>
  );
}

function ArrowMark({ flip }: { flip?: boolean }) {
  return (
    <svg width="16" height="8" style={{ flexShrink: 0 }}>
      <line x1={flip ? 15 : 1} y1="4" x2={flip ? 4 : 12} y2="4" stroke={GC.edgeCite} strokeWidth="1.4" />
      <path d={flip ? 'M1,4 L6,1.5 L6,6.5 Z' : 'M15,4 L10,1.5 L10,6.5 Z'} fill={GC.edgeCite} />
    </svg>
  );
}

function DashMark() {
  return (
    <svg width="16" height="8" style={{ flexShrink: 0 }}>
      <line x1="1" y1="4" x2="15" y2="4" stroke={GC.edgeSimilar} strokeWidth="1.4" strokeDasharray="3 3" />
    </svg>
  );
}

const bar: React.CSSProperties = {
  position: 'relative',
  display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap',
  padding: '9px 14px',
  borderBottom: `1px solid ${C.border}`,
  background: C.panel,
};
const segment: React.CSSProperties = {
  display: 'flex', alignItems: 'center', gap: 2,
  border: `1px solid ${C.border}`, borderRadius: 8, padding: 2, background: C.bg,
};
const segBtn: React.CSSProperties = {
  padding: '4px 9px', borderRadius: 6, border: 'none', background: 'transparent',
  color: C.muted, fontSize: 12, cursor: 'pointer', whiteSpace: 'nowrap',
};
const segBtnOn: React.CSSProperties = { background: C.card, color: C.text, fontWeight: 600 };
const chip: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 5,
  padding: '4px 9px', borderRadius: 999, border: `1px solid ${C.border}`,
  background: C.bg, color: C.textSecondary, fontSize: 12, cursor: 'pointer', whiteSpace: 'nowrap',
};
const ghostChip: React.CSSProperties = { ...chip };
const primaryChip: React.CSSProperties = {
  ...chip, background: C.accentBtn, color: C.accentBtnText, fontWeight: 600, border: 'none',
};
const iconBtn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
  width: 28, height: 28, borderRadius: 7, border: `1px solid ${C.border}`,
  background: 'transparent', color: C.muted, cursor: 'pointer',
};
const searchWrap: React.CSSProperties = {
  display: 'flex', alignItems: 'center', gap: 6,
  padding: '4px 8px', borderRadius: 8, border: `1px solid ${C.border}`, background: C.bg,
  minWidth: 200,
};
const searchInput: React.CSSProperties = {
  border: 'none', outline: 'none', background: 'transparent', color: C.text,
  fontSize: 12.5, width: 150,
};
const filterPanel: React.CSSProperties = {
  position: 'absolute', top: '100%', right: 14, zIndex: 20, width: 260,
  padding: 14, background: C.card, border: `1px solid ${C.border}`,
  borderRadius: 10, boxShadow: '0 12px 32px rgba(0,0,0,0.55)',
};
