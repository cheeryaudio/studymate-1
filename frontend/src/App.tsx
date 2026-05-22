// 根路由：三栏 Layout 下挂载对话 / 文献 / 设置。
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';

import { ToastContainer } from './components/ToastContainer';
import { Layout } from './components/Layout';
import { ChatPage } from './pages/ChatPage';
import { GraphPage } from './pages/GraphPage';
import { PapersPage } from './pages/PapersPage';
import { PaperReaderPage } from './pages/PaperReaderPage';
import { ResearchPage } from './pages/ResearchPage';
import { SettingsPage } from './pages/SettingsPage';

export default function App() {
  return (
    <BrowserRouter>
      <ToastContainer />
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route index element={<Navigate to="/chat" replace />} />
          <Route path="chat" element={<ChatPage />} />
          <Route path="research" element={<ResearchPage />} />
          <Route path="papers" element={<PapersPage />} />
          <Route path="papers/:paperId/read" element={<PaperReaderPage />} />
          <Route path="graph" element={<GraphPage />} />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
