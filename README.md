# ScholarMind

面向学术研究者的 AI 辅助平台：文献检索与下载、PDF 阅读翻译、向量库 RAG 对话、知识图谱骨架。

- 后端：FastAPI + SQLAlchemy（SQLite）
- 前端：React + Vite
- 向量库：Qdrant
- Agent：检索 / 下载 / 分析 / 预处理 / 向量化

**MVP 验收**：见 [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md)

## 快速开始（混合开发，推荐）

适合本机跑 LLM、容器只跑 Qdrant 的场景。

### 1. Qdrant

```bash
docker compose up -d qdrant
```

### 2. 后端

```bash
cd backend
cp .env.example .env
# 编辑 .env：LLM / Embedding API Key，QDRANT_URL=http://localhost:6333
uv venv && uv pip install -e ".[dev]"
uv run uvicorn app.main:app --reload
```

- 健康检查：<http://127.0.0.1:8000/health>
- API 文档：<http://127.0.0.1:8000/docs>

### 3. 前端

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

浏览器打开 Vite 提示的地址（通常 <http://localhost:5173>）。

### 4. 首次使用

1. 打开 **设置** → **一键系统自检**，确保 LLM、Embedding、Qdrant 通过。
2. 在 **文献库** 导入 PDF，或在 **对话** 中检索外网文献并确认下载。
3. 阅读页查看 PDF；对话中对已向量化文献提问。

## Docker 全栈部署

`docker-compose.yml` 包含 **qdrant + backend + frontend**（前端 nginx 反代 `/api` 到后端）。

```bash
cp backend/.env.example backend/.env
# 必填：LLM_PROVIDER、LLM_API_KEY、EMBED_* 等，见 backend/.env.example

docker compose up --build -d
```

- 访问：<http://localhost>（前端 80 端口）
- 后端直连（调试）：<http://localhost:8000>
- Qdrant 控制台：<http://localhost:6333/dashboard>

**数据卷**

| 路径 | 说明 |
|------|------|
| `./backend/storage` | SQLite、PDF、预处理缓存 |
| `./qdrant_storage` | 向量数据 |
| `./backend/.env` | 挂载进 backend 容器 |

**代理说明**：Compose 中 backend 默认设置 `HTTP_PROXY=http://host.docker.internal:10808`。若宿主机无代理，请删除或注释 `docker-compose.yml` 里 `backend.environment` 的 `HTTP_PROXY` / `HTTPS_PROXY`，否则外网检索/下载可能失败。

**更新前端静态资源**（改 React 代码后）：

```bash
docker compose build frontend && docker compose up -d frontend
```

## 目录说明

- `backend/app` — API、ORM、Agent、RAG
- `frontend/src` — Web UI
- `docs/ACCEPTANCE.md` — 产品验收清单
- `docker-compose.yml` — Qdrant 单独或全栈

## 配置

环境变量见 `backend/.env.example`，与 `app/config.py` 中 `Settings` 对应。

常用项：

| 变量 | 说明 |
|------|------|
| `LLM_PROVIDER` / `LLM_API_KEY` / `LLM_MODEL` | 对话与分析 |
| `EMBED_PROVIDER` / `EMBED_API_KEY` / `EMBED_MODEL` | 向量化 |
| `QDRANT_URL` / `QDRANT_COLLECTION` | 向量库 |
| `RERANK_PROVIDER` | 检索重排（可选 `none`） |

## 故障排查

| 现象 | 处理 |
|------|------|
| 前端无法连后端 | 确认 `uvicorn` 在 8000；开发环境勿把 `VITE_API_URL` 设为 `/api` |
| RAG 无结果 | 设置页看已向量化篇数；自检 Qdrant、Embedding |
| 下载失败 | 任务动态看错误；闭源文献可能无开放 PDF |
| Compose 外网超时 | 检查或移除容器内 HTTP 代理配置 |
