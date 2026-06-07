#!/usr/bin/env bash
# StudyMate 召回回归套件入口。改检索/embedding/去重/阈值后跑一遍。
# 把宿主机最新 recall_test.py 管道进 backend 容器用 app 内核执行（免 rebuild）。
#
# 用法：
#   ./scripts/recall_test.sh
# 环境变量：
#   RECALL_BACKEND_CONTAINER  backend 容器名（默认 studymate-backend-1）
#
# 退出码：有 FAIL 非 0；纯 SKIP（网络源抖动）仍算通过。
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CTR="${RECALL_BACKEND_CONTAINER:-studymate-backend-1}"

if ! docker ps --format '{{.Names}}' | grep -qx "$CTR"; then
  echo "❌ 找不到运行中的 backend 容器：$CTR（设 RECALL_BACKEND_CONTAINER 覆盖）"
  exit 2
fi

# 过滤容器内 SQLAlchemy/asyncio 的噪声日志，只留测试输出。
docker exec -i "$CTR" python - < "$SCRIPT_DIR/recall_test.py" 2> >(grep -vE "SAWarning|overlaps|sqlalche|Background on this|warnings.warn" >&2)
