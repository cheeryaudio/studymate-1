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

### Qdrant（Docker，推荐混合模式）

若 **Docker 内无外网**（LLM 在容器里连不上公网），推荐：**只把 Qdrant 放 Docker**，后端与前端在宿主机跑。

根目录 `scholarmind/`：

```bash
docker compose down
docker compose up -d qdrant
```

`backend/.env` 中：

```env
QDRANT_URL=http://localhost:6333
```

终端一（后端）：

```bash
cd backend
uv run uvicorn app.main:app --reload
```

终端二（前端）：

```bash
cd frontend
npm run dev
```

Qdrant 控制台：<http://localhost:6333/dashboard>

### 全栈 Compose（可选）

若环境允许容器访问外网，仍可用旧方式把前后端一并放进 Compose；当前仓库默认 `docker-compose.yml` **仅含 Qdrant**，全栈需自行恢复或另写 override。

## 目录说明

- `backend/app`：FastAPI 应用、ORM、Agent 与 RAG 骨架
- `frontend/src`：Web 界面与 API 客户端
- `docker-compose.yml`：仅 Qdrant（混合开发时后端/前端本机运行）

## 配置

所有环境变量见 `backend/.env.example`，与 `app/config.py` 中 `Settings` 字段一一对应。
