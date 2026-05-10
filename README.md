# ScholarMind

面向学术研究者的 AI 辅助平台骨架：FastAPI 后端、React + Vite 前端、Qdrant 向量库与可插拔 AI 供应商层。

## 快速开始

### 后端（推荐 uv）

```bash
cd backend
cp .env.example .env
uv venv && uv pip install -e ".[dev]"
uv run uvicorn app.main:app --reload
```

- 健康检查：<http://127.0.0.1:8000/health>
- 文献列表：<http://127.0.0.1:8000/api/papers>

### 前端

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

### Qdrant（Docker）

在项目根目录 `scholarmind/`：

```bash
docker compose up qdrant
```

控制台：<http://localhost:6333/dashboard>

### 全栈 Compose

根目录复制环境变量（可将 `backend/.env.example` 合并为根目录 `.env`），然后：

```bash
docker compose up --build
```

## 目录说明

- `backend/app`：FastAPI 应用、ORM、Agent 与 RAG 骨架
- `frontend/src`：Web 界面与 API 客户端
- `docker-compose.yml`：Qdrant + 后端

## 配置

所有环境变量见 `backend/.env.example`，与 `app/config.py` 中 `Settings` 字段一一对应。
