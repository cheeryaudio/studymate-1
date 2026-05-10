# 后端容器镜像：Python 3.11 + uvicorn 启动 FastAPI。
# 可通过 build-arg 覆盖镜像源，避免直连 Docker Hub 超时：
#   docker compose build --build-arg BASE_REGISTRY=docker.m.daocloud.io
ARG BASE_REGISTRY=docker.m.daocloud.io
FROM ${BASE_REGISTRY}/library/python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=5

RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple uv

COPY pyproject.toml ./
COPY app ./app

RUN uv pip install --system --index-url https://pypi.tuna.tsinghua.edu.cn/simple -e .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
