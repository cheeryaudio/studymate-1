// 根路由：三栏 Layout 下挂载对话 / 文献 / 设置。
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';

import { ToastContainer } from './components/ToastContainer';
import { Layout } from './components/Layout';
import { ChatPage } from './pages/ChatPage';
import { GraphPage } from './pages/GraphPage';
import { MemoryPage } from './pages/MemoryPage';
import { PapersPage } from './pages/PapersPage';
import { PaperReaderPage } from './pages/PaperReaderPage';
import { ResearchPage } from './pages/ResearchPage';
import { SettingsPage } from './pages/SettingsPage';
import { WorkspaceDetailPage } from './pages/WorkspaceDetailPage';
import { SkillsPage } from './pages/SkillsPage';
import { TopicsPage } from './pages/TopicsPage';

export default function App() {
  return (
    <BrowserRouter>
      <ToastContainer />
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route index element={<Navigate to="/chat" replace />} />
          <Route path="chat" element={<ChatPage />} />
          <Route path="research" element={<ResearchPage />} />
          <Route path="research/:workspaceId" element={<WorkspaceDetailPage />} />
          <Route path="papers" element={<PapersPage />} />
          <Route path="papers/:paperId/read" element={<PaperReaderPage />} />
          <Route path="graph" element={<GraphPage />} />
          <Route path="memory" element={<MemoryPage />} />
          <Route path="skills" element={<SkillsPage />} />
          <Route path="topics" element={<TopicsPage />} />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
