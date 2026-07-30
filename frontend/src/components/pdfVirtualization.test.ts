import { describe, expect, it } from 'vitest';

import { buildPageLayout, computeVisibleRange, type PageSize } from './pdfVirtualization';

const A4: PageSize = { width: 600, height: 800 };
const GAP = 16;

describe('buildPageLayout', () => {
  it('uses the fallback size for pages that have not rendered yet', () => {
    const layout = buildPageLayout(3, { 2: { width: 600, height: 400 } }, 1, GAP, A4);

    expect(layout.sizes.map((s) => s.height)).toEqual([800, 400, 800]);
    expect(layout.offsets).toEqual([0, 816, 1232]);
    expect(layout.totalHeight).toBe(2048);
  });

  it('scales offsets so scroll length stays correct when zooming', () => {
    const single = buildPageLayout(2, {}, 1, GAP, A4);
    const zoomed = buildPageLayout(2, {}, 2, GAP, A4);

    expect(single.offsets[1]).toBe(816);
    expect(zoomed.offsets[1]).toBe(1616);
  });
});

describe('computeVisibleRange', () => {
  const layout = buildPageLayout(100, {}, 1, GAP, A4);

  it('renders only the viewport pages plus overscan instead of the whole document', () => {
    expect(computeVisibleRange(layout, 1, 0, 900, 100, 2)).toEqual({ start: 1, end: 4 });
  });

  it('follows the scroll position into the middle of the document', () => {
    // 第 50 页顶部偏移 = 49 * 816
    const range = computeVisibleRange(layout, 1, 49 * 816, 900, 100, 2);
    expect(range.start).toBe(48);
    expect(range.end).toBe(53);
  });

  it('clamps overscan at both document edges', () => {
    expect(computeVisibleRange(layout, 1, 0, 500, 100, 2).start).toBe(1);
    expect(computeVisibleRange(layout, 1, 99 * 816, 500, 100, 2).end).toBe(100);
  });

  it('falls back to the nearest page when the scroll position is past the content', () => {
    // 缩放缩短内容时 scrollTop 会瞬时越界；此时不能弹回文首。
    const range = computeVisibleRange(layout, 1, layout.totalHeight + 5_000, 500, 100, 2);
    expect(range.end).toBe(100);
    expect(range.start).toBe(98);
  });

  it('keeps a valid range for an empty document', () => {
    const empty = buildPageLayout(0, {}, 1, GAP, A4);
    expect(computeVisibleRange(empty, 1, 0, 900, 0, 2)).toEqual({ start: 1, end: 1 });
  });
});
