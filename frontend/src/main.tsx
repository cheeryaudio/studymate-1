// 应用入口：全局样式 reset 与挂载根组件。
import React from 'react';
import ReactDOM from 'react-dom/client';

import App from './App';
import './styles/writing.css';
import { applyThemeCssVars, C } from './theme/colors';

applyThemeCssVars();

const globalCss = `
*, *::before, *::after { box-sizing: border-box; }
html, body, #root {
  height: 100%;
  margin: 0;
  background: ${C.bg};
  color: ${C.text};
}
body {
  margin: 0;
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}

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
  transition: transform 0.12s ease-out, filter 0.12s ease-out;
}
nav a[href]:active {
  transform: scale(0.98);
  filter: brightness(0.92);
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
