// 根路由：三栏 Layout 下挂载对话 / 文献 / 设置。
// 页面全部走 React.lazy 分包：导航壳（Layout/登录）保持 eager，重依赖（pdf.js、d3、
// Tiptap、KaTeX）随对应路由按需加载，不再进入首屏包。
import { lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';

import { ToastContainer } from './components/ToastContainer';
import { DialogHost } from './components/ui/DialogHost';
import { Layout } from './components/Layout';
import { LazyBoundary } from './components/LazyBoundary';
import { LoginPage } from './pages/LoginPage';
import { useAuthStore } from './stores/authStore';

// 页面均为具名导出，统一转成 lazy 需要的 default。
const ChatPage = lazy(() => import('./pages/ChatPage').then((m) => ({ default: m.ChatPage })));
const GraphPage = lazy(() => import('./pages/GraphPage').then((m) => ({ default: m.GraphPage })));
const MemoryPage = lazy(() => import('./pages/MemoryPage').then((m) => ({ default: m.MemoryPage })));
const PapersPage = lazy(() => import('./pages/PapersPage').then((m) => ({ default: m.PapersPage })));
const PaperReaderPage = lazy(() =>
  import('./pages/PaperReaderPage').then((m) => ({ default: m.PaperReaderPage })),
);
const ExtractionsPage = lazy(() =>
  import('./pages/ExtractionsPage').then((m) => ({ default: m.ExtractionsPage })),
);
const CitationGraphPage = lazy(() =>
  import('./pages/CitationGraphPage').then((m) => ({ default: m.CitationGraphPage })),
);
const AnalysisPage = lazy(() =>
  import('./pages/AnalysisPage').then((m) => ({ default: m.AnalysisPage })),
);
const ResearchPage = lazy(() =>
  import('./pages/ResearchPage').then((m) => ({ default: m.ResearchPage })),
);
const SettingsPage = lazy(() =>
  import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })),
);
const WorkspaceDetailPage = lazy(() =>
  import('./pages/WorkspaceDetailPage').then((m) => ({ default: m.WorkspaceDetailPage })),
);
const SkillsPage = lazy(() => import('./pages/SkillsPage').then((m) => ({ default: m.SkillsPage })));
const TopicsPage = lazy(() => import('./pages/TopicsPage').then((m) => ({ default: m.TopicsPage })));

export default function App() {
  const token = useAuthStore((s) => s.token);
  return (
    <BrowserRouter>
      <ToastContainer />
      <DialogHost />
      <Routes>
        <Route path="/login" element={token ? <Navigate to="/chat" replace /> : <LoginPage />} />
        <Route path="/" element={token ? <Layout /> : <Navigate to="/login" replace />}>
          <Route index element={<Navigate to="/chat" replace />} />
          <Route
            path="chat"
            element={
              <LazyBoundary label="对话">
                <ChatPage />
              </LazyBoundary>
            }
          />
          <Route
            path="research"
            element={
              <LazyBoundary label="研究工作区">
                <ResearchPage />
              </LazyBoundary>
            }
          />
          <Route
            path="research/:workspaceId"
            element={
              <LazyBoundary label="研究工作区">
                <WorkspaceDetailPage />
              </LazyBoundary>
            }
          />
          <Route
            path="papers"
            element={
              <LazyBoundary label="文献库">
                <PapersPage />
              </LazyBoundary>
            }
          />
          <Route
            path="papers/:paperId/read"
            element={
              <LazyBoundary label="阅读器">
                <PaperReaderPage />
              </LazyBoundary>
            }
          />
          <Route
            path="papers/:paperId/citations"
            element={
              <LazyBoundary label="引文网络">
                <CitationGraphPage />
              </LazyBoundary>
            }
          />
          <Route
            path="extractions"
            element={
              <LazyBoundary label="结构化抽取">
                <ExtractionsPage />
              </LazyBoundary>
            }
          />
          <Route
            path="analysis"
            element={
              <LazyBoundary label="研究分析">
                <AnalysisPage />
              </LazyBoundary>
            }
          />
          <Route
            path="graph"
            element={
              <LazyBoundary label="知识图谱">
                <GraphPage />
              </LazyBoundary>
            }
          />
          <Route
            path="memory"
            element={
              <LazyBoundary label="长期记忆">
                <MemoryPage />
              </LazyBoundary>
            }
          />
          <Route
            path="skills"
            element={
              <LazyBoundary label="技能">
                <SkillsPage />
              </LazyBoundary>
            }
          />
          <Route
            path="topics"
            element={
              <LazyBoundary label="主题">
                <TopicsPage />
              </LazyBoundary>
            }
          />
          <Route
            path="settings"
            element={
              <LazyBoundary label="设置">
                <SettingsPage />
              </LazyBoundary>
            }
          />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
