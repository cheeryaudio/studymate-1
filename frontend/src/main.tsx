// 应用入口：全局样式 reset 与挂载根组件。
import React from 'react';
import ReactDOM from 'react-dom/client';

import App from './App';

const globalCss = `
*, *::before, *::after { box-sizing: border-box; }
html, body, #root {
  height: 100%;
  margin: 0;
  background: #0f1117;
  color: #e2e8f0;
}
body {
  margin: 0;
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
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
