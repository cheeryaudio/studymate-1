/** 全局黑白灰主题色板 */
export const C = {
  bg: '#000000',
  panel: '#0a0a0a',
  card: '#171717',
  border: '#262626',
  borderStrong: '#404040',
  text: '#fafafa',
  textSecondary: '#e5e5e5',
  muted: '#a3a3a3',
  placeholder: '#525252',
  /** 链接、选中指示条、焦点高亮 */
  accent: '#ffffff',
  /** 主按钮背景 */
  accentBtn: '#e5e5e5',
  /** 主按钮文字 */
  accentBtnText: '#000000',
  ok: '#d4d4d4',
  warn: '#a3a3a3',
  err: '#525252',
  errText: '#737373',
  slate: '#737373',
  white: '#ffffff',
  black: '#000000',
};

/** 知识图谱节点/类型标签专用色（与页面黑白 UI 无关，用于区分实体类型） */
export const GRAPH_TYPE_COLORS = {
  Method: '#6366f1',
  Dataset: '#10b981',
  Task: '#f59e0b',
  Metric: '#ef4444',
  Institution: '#8b5cf6',
  Concept: '#06b6d4',
};

/** 图谱高亮描边（选中/强调节点） */
export const GRAPH_NODE_HIGHLIGHT_STROKE = '#fbbf24';

export const TOAST_COLORS = {
  success: '#e5e5e5',
  error: '#737373',
  info: '#a3a3a3',
} as const;

/** 供内联 style 与 CSS 变量回退共用 */
export function themeCssVars(): Record<string, string> {
  return {
    '--bg-primary': C.bg,
    '--bg-secondary': C.panel,
    '--border': C.border,
    '--color-accent': C.accent,
    '--text-primary': C.text,
    '--text-muted': C.muted,
    '--text-secondary': C.muted,
    '--radius': '8px',
  };
}

/** 注入 document 根节点，供 var(--*) 回退一致 */
export function applyThemeCssVars(): void {
  const root = document.documentElement;
  for (const [key, value] of Object.entries(themeCssVars())) {
    root.style.setProperty(key, value);
  }
}
