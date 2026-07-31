# 后端容器镜像：Python 3.11 + uvicorn 启动 FastAPI。
# 可通过 build-arg 覆盖镜像源，避免直连 Docker Hub 超时：
#   docker compose build --build-arg BASE_REGISTRY=docker.m.daocloud.io
ARG BASE_REGISTRY=docker.m.daocloud.io
FROM ${BASE_REGISTRY}/library/python:3.11-slim

# 默认走清华镜像；境外构建时用 --build-arg PIP_INDEX_URL=https://pypi.org/simple 覆盖。
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=5

RUN pip install --no-cache-dir -i ${PIP_INDEX_URL} uv

COPY pyproject.toml ./
COPY app ./app
COPY evals ./evals
# 测试随镜像一起进去：此前镜像不含 tests 也不含 pytest，
# `docker exec ... pytest` 必然失败，等于后端测试在部署环境里跑不了。
COPY tests ./tests
COPY mcp.example.json ./
# Alembic 迁移（启动时 init_db 会 alembic upgrade/stamp head）+ 一次性脚本
COPY alembic.ini ./
COPY alembic ./alembic
COPY scripts ./scripts

RUN uv pip install --system --index-url ${PIP_INDEX_URL} -e ".[dev]"

# Playwright Chromium：用作 PDF 下载兜底，绕过 Akamai JS Interstitial / Cookie Wall。
# 一次性装好二进制 + 它要的系统依赖（libnss / libatk / fonts 等）。
RUN playwright install --with-deps chromium

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
