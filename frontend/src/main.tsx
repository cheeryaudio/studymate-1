// 应用入口：全局样式 reset 与挂载根组件。
import React from 'react';
import ReactDOM from 'react-dom/client';

import App from './App';
import './styles/writing.css';
import { applyThemeCssVars, C } from './theme/colors';

applyThemeCssVars();

const globalCss = `
/* Russo One 自托管（ATLAS 文字商标用）：Google Fonts 在国内常被墙，
   改为同源加载，避免回退成普通字体。文件见 public/fonts/。 */
@font-face {
  font-family: 'Russo One';
  font-style: normal;
  font-weight: 400;
  font-display: swap;
  src: url('${import.meta.env.BASE_URL}fonts/russo-one-latin.woff2') format('woff2');
}
:root {
  /* 统一缓动函数：iOS / Apple 风格的 emphasized ease-out */
  --ease-out: cubic-bezier(0.22, 1, 0.36, 1);
  --ease-in-out: cubic-bezier(0.65, 0, 0.35, 1);
}

*, *::before, *::after { box-sizing: border-box; }
html, body, #root {
  height: 100%;
  margin: 0;
  color: ${C.text};
}
html, body {
  /* 主背景：在纯黑上叠一层从屏幕中央散开的极轻径向高光，避免大片纯黑显得"死" */
  background:
    radial-gradient(120% 80% at 50% 0%, rgba(255, 255, 255, 0.045) 0%, transparent 55%),
    radial-gradient(80% 60% at 50% 100%, rgba(255, 255, 255, 0.025) 0%, transparent 60%),
    ${C.bg};
  background-attachment: fixed;
}
body {
  margin: 0;
  font-family: 'Inter', ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-feature-settings: 'cv11', 'ss01', 'ss03';
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  letter-spacing: -0.005em;
}

/* 骨架屏脉冲 */
@keyframes sm-skeleton-shimmer {
  0%   { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}

/* TTS 按钮 loader 转 + 麦克风录音脉冲 */
@keyframes spin {
  to { transform: rotate(360deg); }
}

/* 红箭头带领删除：行内向左滑出，箭头领头 */
@keyframes sm-row-slide-out {
  0%   { transform: translateX(0);    opacity: 1; }
  100% { transform: translateX(-110%); opacity: 0; }
}
@keyframes sm-arrow-lead-left {
  0%   { transform: translateY(-50%) translateX(0)   rotate(270deg); opacity: 1; }
  100% { transform: translateY(-50%) translateX(-120px) rotate(270deg); opacity: 0; }
}
.sm-row-deleting {
  animation: sm-row-slide-out 350ms cubic-bezier(0.65, 0, 0.35, 1) forwards;
  pointer-events: none;
}

/* "全部已读"扫描：底部红箭头条向上扫过侧栏（加速→减速） */
@keyframes sm-sweep-up {
  0%   { transform: translateY(0);     opacity: 0; }
  10%  { opacity: 1; }
  90%  { opacity: 1; }
  100% { transform: translateY(calc(-100% - 100vh)); opacity: 0; }
}

/* 单行被扫到时的"已读"闪烁：变淡再回 */
@keyframes sm-row-read-pulse {
  0%   { opacity: 1;    transform: translateX(0); }
  30%  { opacity: 0.25; transform: translateX(2px); background: rgba(200,0,0,0.10); }
  60%  { opacity: 0.7;  background: rgba(200,0,0,0.04); }
  100% { opacity: 1;    transform: translateX(0); }
}
@keyframes mic-pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(248, 113, 113, 0.4); }
  50% { box-shadow: 0 0 0 6px rgba(248, 113, 113, 0); }
}

/* 自定义滚动条 —— 6px 细滑块，hover 略亮 */
::-webkit-scrollbar { width: 8px; height: 8px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb {
  background: ${C.border};
  border-radius: 999px;
  border: 2px solid transparent;
  background-clip: padding-box;
  transition: background 200ms var(--ease-out);
}
::-webkit-scrollbar-thumb:hover {
  background: ${C.borderStrong};
  background-clip: padding-box;
  border: 2px solid transparent;
}
* { scrollbar-color: ${C.border} transparent; scrollbar-width: thin; }

/* 全局按钮点击反馈：按下缩放 + 亮度变化，提示操作已触发 */
button,
input[type="button"],
input[type="submit"],
input[type="reset"] {
  cursor: pointer;
  transition:
    transform 0.12s ease-out,
    filter 0.12s ease-out,
    box-shadow 0.12s ease-out,
    opacity 0.12s ease-out;
}
button:disabled,
input[type="button"]:disabled,
input[type="submit"]:disabled,
input[type="reset"]:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}
button:not(:disabled):hover,
input[type="button"]:not(:disabled):hover,
input[type="submit"]:not(:disabled):hover,
input[type="reset"]:not(:disabled):hover {
  filter: brightness(1.08);
}
button:not(:disabled):active,
input[type="button"]:not(:disabled):active,
input[type="submit"]:not(:disabled):active,
input[type="reset"]:not(:disabled):active {
  transform: scale(0.97);
  filter: brightness(0.9);
  box-shadow: inset 0 2px 6px rgba(0, 0, 0, 0.25);
}
button:focus-visible,
input[type="button"]:focus-visible,
input[type="submit"]:focus-visible,
input[type="reset"]:focus-visible {
  outline: 2px solid ${C.accent};
  outline-offset: 2px;
}

/* 主导航里像按钮的链接，同样给按下反馈 */
nav a[href] {
  transition: transform 0.12s ease-out, filter 0.12s ease-out, background 200ms var(--ease-out);
}
nav a[href]:active {
  transform: scale(0.98);
  filter: brightness(0.92);
}
.sm-nav-link:hover {
  background: rgba(255, 255, 255, 0.035) !important;
  color: ${C.text} !important;
}

@media (prefers-reduced-motion: reduce) {
  button,
  input[type="button"],
  input[type="submit"],
  input[type="reset"],
  nav a[href] {
    transition: none;
  }
  button:not(:disabled):active,
  input[type="button"]:not(:disabled):active,
  input[type="submit"]:not(:disabled):active,
  input[type="reset"]:not(:disabled):active {
    transform: none;
    filter: brightness(0.88);
  }
  nav a[href]:active {
    transform: none;
  }
}
`;

const style = document.createElement('style');
style.textContent = globalCss;
document.head.appendChild(style);

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
