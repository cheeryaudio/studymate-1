// 根路由：三栏 Layout 下挂载对话 / 文献 / 设置。
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';

import { ToastContainer } from './components/ToastContainer';
import { Layout } from './components/Layout';
import { LoginPage } from './pages/LoginPage';
import { useAuthStore } from './stores/authStore';
import { ChatPage } from './pages/ChatPage';
import { GraphPage } from './pages/GraphPage';
import { MemoryPage } from './pages/MemoryPage';
import { PapersPage } from './pages/PapersPage';
import { PaperReaderPage } from './pages/PaperReaderPage';
import { ExtractionsPage } from './pages/ExtractionsPage';
import { CitationGraphPage } from './pages/CitationGraphPage';
import { AnalysisPage } from './pages/AnalysisPage';
import { ResearchPage } from './pages/ResearchPage';
import { SettingsPage } from './pages/SettingsPage';
import { WorkspaceDetailPage } from './pages/WorkspaceDetailPage';
import { SkillsPage } from './pages/SkillsPage';
import { TopicsPage } from './pages/TopicsPage';

export default function App() {
  const token = useAuthStore((s) => s.token);
  return (
    <BrowserRouter>
      <ToastContainer />
      <Routes>
        <Route path="/login" element={token ? <Navigate to="/chat" replace /> : <LoginPage />} />
        <Route path="/" element={token ? <Layout /> : <Navigate to="/login" replace />}>
          <Route index element={<Navigate to="/chat" replace />} />
          <Route path="chat" element={<ChatPage />} />
          <Route path="research" element={<ResearchPage />} />
          <Route path="research/:workspaceId" element={<WorkspaceDetailPage />} />
          <Route path="papers" element={<PapersPage />} />
          <Route path="papers/:paperId/read" element={<PaperReaderPage />} />
          <Route path="papers/:paperId/citations" element={<CitationGraphPage />} />
          <Route path="extractions" element={<ExtractionsPage />} />
          <Route path="analysis" element={<AnalysisPage />} />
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
