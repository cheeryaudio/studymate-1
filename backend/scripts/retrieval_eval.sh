#!/usr/bin/env bash
# RAG 检索质量评测台入口。改检索/embedding/分块/融合后跑，A/B 用数字对比。
# 把宿主机最新 evals/retrieval_eval.py 管道进 backend 容器用 app 内核执行（免 rebuild）。
#
# 用法：
#   ./scripts/retrieval_eval.sh [tag]      # tag 给本次快照命名（默认 run）
# 快照落盘：backend/evals/snapshots/<tag>_<时间留空>.json（取 SNAPSHOT_JSON 行）
# 环境变量：RECALL_BACKEND_CONTAINER（默认 studymate-backend-1）
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$SCRIPT_DIR/../evals/retrieval_eval.py"
CTR="${RECALL_BACKEND_CONTAINER:-studymate-backend-1}"
TAG="${1:-run}"
SNAP_DIR="$SCRIPT_DIR/../evals/snapshots"
mkdir -p "$SNAP_DIR"

if ! docker ps --format '{{.Names}}' | grep -qx "$CTR"; then
  echo "❌ 找不到运行中的 backend 容器：$CTR"
  exit 2
fi

# 转发调用方 shell 里设置的 RAG_* 环境变量（A/B 时用，如 RAG_MIN_SCORE / RAG_MAX_CHUNKS_PER_PAPER）
ENV_ARGS=()
for v in RAG_CONTEXTUAL_CHUNKS RAG_MIN_SCORE RAG_USE_RERANK RAG_RECALL_MULTIPLIER RAG_MAX_CHUNKS_PER_PAPER; do
  if [ -n "${!v:-}" ]; then ENV_ARGS+=(-e "$v=${!v}"); fi
done

OUT="$(docker exec -i "${ENV_ARGS[@]}" "$CTR" python - < "$PY" 2> >(grep -vE "SAWarning|overlaps|sqlalche|Background on this|warnings.warn|DEBUG|httpcore|httpx|asyncio|selector|INFO" >&2))"
echo "$OUT" | grep -v '^SNAPSHOT_JSON:'

SNAP="$(echo "$OUT" | grep '^SNAPSHOT_JSON:' | sed 's/^SNAPSHOT_JSON: //')"
if [ -n "$SNAP" ]; then
  echo "$SNAP" > "$SNAP_DIR/${TAG}.json"
  echo ""
  echo "📸 快照已存：evals/snapshots/${TAG}.json"
fi
