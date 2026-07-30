// PDF 虚拟化的纯计算：页高累计偏移与视口可见页范围。抽出便于单测。

export interface PageSize {
  width: number;
  height: number;
}

export interface PageLayoutMetrics {
  sizes: PageSize[];
  offsets: number[];
  totalHeight: number;
}

/**
 * 按每页缩放后高度累计出布局：未知尺寸页用 fallback 占位，
 * 使滚动条长度与跳页定位在未渲染时也保持正确。
 */
export function buildPageLayout(
  numPages: number,
  pageSizes: Record<number, PageSize>,
  scale: number,
  gap: number,
  fallback: PageSize,
): PageLayoutMetrics {
  const sizes: PageSize[] = [];
  const offsets: number[] = [];
  let cursor = 0;
  for (let page = 1; page <= numPages; page++) {
    const size = pageSizes[page] ?? fallback;
    sizes.push(size);
    offsets.push(cursor);
    cursor += size.height * scale + gap;
  }
  return { sizes, offsets, totalHeight: cursor };
}

/** 与视口相交的页范围，并向两侧扩展 overscan 页做滚动缓冲。 */
export function computeVisibleRange(
  layout: PageLayoutMetrics,
  scale: number,
  scrollTop: number,
  clientHeight: number,
  numPages: number,
  overscan: number,
): { start: number; end: number } {
  if (numPages <= 0) return { start: 1, end: 1 };
  const bottom = scrollTop + clientHeight;
  let start = numPages;
  let end = 1;
  for (let page = 1; page <= numPages; page++) {
    const pageTop = layout.offsets[page - 1];
    const pageBottom = pageTop + layout.sizes[page - 1].height * scale;
    if (pageBottom >= scrollTop && pageTop <= bottom) {
      start = Math.min(start, page);
      end = Math.max(end, page);
    }
  }
  if (start > end) {
    // 没有页与视口相交：缩放缩短内容时 scrollTop 会瞬时越界。此时取最近的一页，
    // 不能回落到第 1 页，否则会把用户正在看的页卸载、并把视图弹回文首。
    const nearest = scrollTop <= layout.offsets[0] ? 1 : numPages;
    return {
      start: Math.max(1, nearest - overscan),
      end: Math.min(numPages, nearest + overscan),
    };
  }
  return {
    start: Math.max(1, start - overscan),
    end: Math.min(numPages, end + overscan),
  };
}
