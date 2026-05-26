#!/usr/bin/env bash
# 在 backend 容器内跑 evals。用法：
#   ./scripts/run_evals.sh                 # 全部 case
#   EVAL_FILTER=basic-,parallel- ./scripts/run_evals.sh
#   EVAL_FAIL_FAST=1 ./scripts/run_evals.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO_DIR"

# 透传 EVAL_* 环境变量
EXEC_ENV=()
for var in EVAL_BACKEND_BASE EVAL_FILTER EVAL_FAIL_FAST; do
  if [[ -n "${!var:-}" ]]; then
    EXEC_ENV+=(-e "$var=${!var}")
  fi
done

docker compose exec "${EXEC_ENV[@]}" -T backend python -m evals "$@"
