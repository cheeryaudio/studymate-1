/**
 * 布局与排版 token。颜色仍在 theme/colors.ts。
 *
 * 存在理由：此前每个页面自己写 padding: 24 / maxWidth: 880 / borderRadius: 8|10|12|14，
 * 导致同一层级的模块在不同页面宽度和留白都不一样（研究分析挤在 880 窄柱、文献库通栏）。
 * 新代码一律从这里取值，不要再手写魔法数字。
 */

/** 4px 基准间距梯度 */
export const S = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
  xxl: 32,
} as const;

/** 圆角：控件 → 卡片 → 面板 */
export const R = {
  sm: 6,
  md: 8,
  lg: 10,
  xl: 14,
  pill: 999,
} as const;

/** 字号梯度（页面标题 / 区块标题 / 正文 / 辅助 / 元信息） */
export const F = {
  title: 20,
  section: 15,
  body: 13,
  small: 12,
  micro: 11,
} as const;

/**
 * 页面内容宽度档位。三档而非任意值——同一档的页面视觉重心必须对齐。
 * - form:   单列表单 / 单列结果流（研究分析、研究任务）
 * - normal: 卡片列表 + 侧栏（设置、抽取表）
 * - wide:   表格 / 网格 / 主从两栏（文献库、研究主题、技能、长期记忆、图谱）
 */
export const WIDTH = {
  form: 880,
  normal: 1200,
  wide: null, // 通栏，仅由 PageShell 的水平 padding 收边
} as const;

export type PageWidth = keyof typeof WIDTH;

/** 统一过渡曲线 */
export const EASE = 'cubic-bezier(0.32, 0.72, 0, 1)';
export const T = {
  fast: `140ms ${EASE}`,
  base: `200ms ${EASE}`,
  slow: `320ms ${EASE}`,
} as const;
