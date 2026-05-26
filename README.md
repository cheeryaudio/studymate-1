# StudyMate

一个面向学术研究者的 AI 协作平台。一个工作区聚合阅读、写作、实验设计、多媒体四类工作，全程 Allen（内置 AI agent）随时可在底部对话框接受指令并直接动手——找引用、改章节、补字段、生成图。

- **后端**：FastAPI + SQLAlchemy / SQLite + Qdrant 向量库
- **前端**：React + Vite + TipTap（写作）+ pdf.js（阅读）
- **Agent**：~80 工具 + 19 个预设技能 playbook
- **Provider**：OpenAI 兼容的 LLM / Embedding / Rerank / 多模态（图像）

---

## 核心理念

> 每个研究任务一个工作区，AI 助手无处不在但不挡路。

四件事在一个空间里完成，Allen 跟着你换 tab 自动切上下文：

| Tab | 做什么 | Allen 能做的事 |
|---|---|---|
| **阅读** | 把库内论文挂进工作区；进 PDF reader 划词标注；多色高亮+笔记 | 取原文 / 找相似论文 / 划词翻译 / 段落分析 |
| **写作** | TipTap 编辑器；按模板/空白新建；导入 md/docx/pdf/html/rtf；划词找引用、润色 | 直接改章节 / 加引用 / 自动维护参考文献编号 / 审稿 |
| **实验设计** | 10 字段结构化计划（研究问题→假设→变量→方法→指标→风险）；一键导出到写作区 | 每字段独立草稿生成（RAG + 已填字段做上下文） |
| **多媒体** | 图像生成 / 上传 / 分析；版本时间轴 + 左右对比 | 协助提示词；多模态未配时自动用 LLM 回退并给出清晰报错 |

**底部 Allen 对话框**贯穿四个 tab：
- 跟随 tab 自动注入当前对象状态（文档/资产/计划/论文列表）
- **拖文件进对话框** → 文档类自动进写作区，图像类自动进多媒体区
- 调用 mutating 工具后自动刷新当前页面，所改即所见

---

## 快速开始（Docker 全栈，推荐）

`docker-compose.yml` 包含 **qdrant + backend + frontend**。

```bash
cp backend/.env.example backend/.env
# 必填 LLM 配置；多模态可留空（用 LLM 回退或后续在设置页填）

docker compose up --build -d
```

- 前端：<http://localhost>
- 后端：<http://localhost:8000>（API 文档 `/docs`）
- Qdrant 控制台：<http://localhost:6333/dashboard>

**首次使用流程**：
1. 打开"设置"，配置 LLM / Embedding（云厂商填 API Key，自托管填 Base URL）
2. （可选）配置多模态 provider；不配时图像生成会尝试用 LLM 回退
3. 进入"研究任务"→ 新建工作区 → 在 4 个 tab 之间工作；随时跟底部 Allen 对话框互动

## 混合开发（本地跑后端 + 容器跑 Qdrant）

```bash
docker compose up -d qdrant

cd backend
cp .env.example .env  # 编辑 .env：LLM API Key、QDRANT_URL=http://localhost:6333
uv venv && uv pip install -e ".[dev]"
uv run uvicorn app.main:app --reload

cd ../frontend
cp .env.example .env
npm install && npm run dev
```

---

## 系统全流程

```
设置 LLM / Embed / 多模态
        │
        ▼
[文献库] PDF 上传 / arXiv / 外网检索 → 下载 → 分析 → 向量化
        │
        ▼
[研究工作区]  ←──── 一个工作区 = 一个研究任务
        │
   ┌────┴───────────────────────────────────┐
   │      阅读 / 写作 / 实验设计 / 多媒体     │ ← 底部 Allen 对话框
   │      Allen 跟随 tab 切上下文            │   拖拽文件直接导入
   │      可调用 ~80 工具直接动手            │   工具调用自动刷新视图
   └──────────────────────────────────────────┘
```

### 1. 配置
设置页填好 LLM / Embed（必填）+ 多模态（可选）。一键自检验通过即可开工。

### 2. 文献入库
- **PDF 上传**：拖拽或选择，自动跑下载→分析→预处理→向量化流水线
- **arXiv id / DOI / URL**：让 Allen 在主对话区说"导入 arxiv 2310.11511"，自动建条目并排队
- **外网检索**：DuckDuckGo + Semantic Scholar；用户在 UI 上确认下载候选

去重：DOI / arXiv id（带 v# 自动剥）/ 标题 fuzzy，三重判定。

### 3. 进入研究工作区
新建 workspace → 选择本研究关心的论文挂进来（按"背景/基线/相关/已引用"角色分类）→ 在 4 个 tab 间工作。

### 4. 阅读
- 工作区论文列表 → "打开阅读器" → PDF reader
- pdf.js 文本层 → 划词浮窗：6 色高亮 / 笔记 / 划词翻译 / 问 Allen
- 高亮持久化（用 page + 文本 + 出现序号定位，重打开都能还原）

### 5. 写作
- 三种新建方式：**按模板新建**（7 节）/ **空白文档** / **导入文档**（支持 .md / .txt / .docx / .pdf / .html / .rtf）
- 服务端按格式转 HTML 后存入，TipTap 自动渲染标题/列表/粗体/代码块等
- 划词浮窗：
  - **找引用**：选段 → RAG 检索 → 候选论文 → 采纳后自动在参考文献节加条目 + 在选段尾插入 `[N]` 标号（鼠标悬停看原文标题）
  - **润色**：选段 → LLM rewrite → diff 预览 → 接受覆盖
- 自动保存（800ms 防抖）

### 6. 实验设计
- 10 字段：研究问题 / 假设 / 自变量 / 因变量 / 控制变量 / 方法 / 数据来源 / 评估指标 / Baseline / 风险与对策
- 每字段右侧"**Allen 协助**"按钮：基于已填字段 + 工作区挂载论文 + RAG 给草稿，替换/追加/忽略三选
- "**导出到写作区**"：转 Markdown，新建文档或合并到指定文档的"方法"节

### 7. 多媒体
- 提示词 → 生成图像 / 上传（按钮 + 拖拽）/ 分析（vision）
- 版本时间轴：左键选主版本，**右键加入对比** → 左右并排两图 + 各自的 prompt / 分析文本
- 复用提示词按钮：把当前版本的提示词回填输入框便于微调
- 多模态未配时显示横幅"使用 LLM 回退"，调用失败时清晰提示去设置页配置专用 provider

### 8. 底部 Allen 对话框（核心）
- 在四个 tab 之间共享，跟随当前 tab 自动注入上下文（doc_id / section_id+字数 / 已有引用 / asset_id+选中版本 / plan 各字段预览 / 工作区论文清单）
- **拖文件进对话框**：自动路由
  - 文档类 → 写作区新建文档（带格式渲染）
  - 图像类 → 多媒体区新建资产
- Allen 调用文档/资产/计划 mutating 工具后**自动刷新当前页**
- 工具调用以小徽章实时显示状态（success / running / failed）

---

## Agent 工具

约 80 个工具，覆盖：

| 类别 | 关键工具 |
|---|---|
| 库管理 | `list_papers` / `search_local_library` / `import_paper_from_url` / `delete_papers` |
| RAG | `query_library_rag`（hybrid/graph/vector 三策略）/ `find_papers_by_entities` |
| 流水线 | `queue_paper_download` / `wait_for_paper_pipeline` / `analyze_paper` / `ingest_paper` |
| 图谱 | `extract_knowledge_graph` / `merge_graph_entities` / `get_graph_data` |
| 记忆 | `remember` / `recall` / `list_memories` / `update_memory` |
| **文档** | `read_document` / `update_document_section` / `append_to_document_section` / `add_document_citation` |
| 配置 | `read_current_config` / `switch_llm_provider` / `update_rag_settings` |
| 其它 | `fetch_url` / `delegate_subtask` / `get_current_time` / 论文翻译 / 任务重试等 |

**SKILL playbook**（19 个）：常见复合操作的确定性脚本，比如 `full-search-pipeline`（检索 → 下载 → 分析 → 向量化全链）、`confirm-downloads`、`knowledge-graph` 等。

---

## 配置

环境变量见 `backend/.env.example`，与 `app/config.py` 中的 `Settings` 一一对应。

| 变量 | 说明 |
|---|---|
| `LLM_PROVIDER` / `LLM_API_KEY` / `LLM_MODEL` / `LLM_BASE_URL` | 对话与分析 |
| `EMBED_PROVIDER` / `EMBED_API_KEY` / `EMBED_MODEL` / `EMBED_BASE_URL` | 向量化 |
| `RERANK_PROVIDER` / `RERANK_API_KEY` / `RERANK_MODEL` | 重排（可选 `none`） |
| `MULTIMODAL_PROVIDER` / `MULTIMODAL_API_KEY` / `MULTIMODAL_IMAGE_MODEL` / `MULTIMODAL_VISION_MODEL` | 图像生成与分析；未配时回退到 LLM |
| `QDRANT_URL` / `QDRANT_COLLECTION` / `QDRANT_MEMORY_COLLECTION` | 向量库 |
| `RAG_USE_RERANK` / `RAG_TOP_K` | 检索行为 |
| `FREE_TRANSLATE_PROVIDER` | 划词免费翻译（google/bing/baidu/libretranslate） |
| `AGENT_DISPLAY_NAME` | Allen 的显示名（默认 Allen） |
| `CHAT_AGENT_MAX_STEPS_DEEP` | agent 深度模式最大工具调用轮数 |

---

## 目录结构

```
backend/app/
  api/              15 个路由（含 workspaces / documents / annotations / media / experiments）
  agents/           agent_executor.py（~80 工具） + agent_loop.py + skills/（19 个 SKILL.md）
  models/           15 个 ORM 表
  providers/        LLM / Embed / Rerank / 多模态 抽象
  rag/              Retriever + Graph 投票 + 文献检索
  tasks/            调度器 + 后台任务
frontend/src/
  pages/            10 个页面（chat / papers / research / workspace 详情 / graph / memory / settings / ...）
  components/       WorkspaceChatDock / WritingWorkspace / ExperimentDesignWorkspace / MultimediaWorkspace / PdfJsViewer / 高亮叠加 / TipTap 自定义 Citation Mark
  api/client.ts     全部 API 封装 + SSE 流式 chat
  stores/           Zustand：chat / toast
docker-compose.yml  qdrant + backend + frontend 三件套
```

---

## 故障排查

| 现象 | 处理 |
|---|---|
| 前端连不上后端 | 确认 `uvicorn` 在 8000；开发环境别把 `VITE_API_URL` 设成 `/api` |
| RAG 无结果 | 设置页查看已向量化篇数；自检 Qdrant / Embedding |
| 下载失败 | 任务侧栏看错误；闭源文献可能没有开放 PDF |
| Docker 外网超时 | 检查或移除 `docker-compose.yml` 中 backend 的 `HTTP_PROXY` |
| 图像生成 502 | 多模态未配且 LLM 不支持图像；到设置→多模态填 gpt-image-1 等专用模型 |
| 上传 .docx 失败 | 检查文件未损坏；非常大的 docx（>10MB）会被拒 |
| 阅读器高亮丢失 | 文本层渲染前的瞬间会重画；缩放/翻页后会还原。如果文本层抽取不出选段，说明 PDF 是扫描件（暂不支持 OCR） |

---

## 验收清单

详见 [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)。
