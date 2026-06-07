#!/usr/bin/env bash
# StudyMate 端到端冒烟自检。改完代码 + 重启后跑一遍，快速确认核心链路没坏。
# 用法：
#   ./scripts/smoke_test.sh           # 快检（~30s）：健康/鉴权/provider/检索源白名单/chat ask/任务字段
#   ./scripts/smoke_test.sh --full    # 追加：跑完整检索流水线并等到 success（~1-2min）
#
# 依赖：backend 容器在跑（用 docker exec 造 JWT，避免依赖明文密码）。
# 退出码：全过 0，有失败非 0。

set -uo pipefail

BASE="${SMOKE_BASE:-http://127.0.0.1:8000}"
BACKEND_CTR="${SMOKE_BACKEND_CONTAINER:-studymate-backend-1}"
PG_CTR="${SMOKE_PG_CONTAINER:-studymate-postgres-1}"
USER_NAME="${SMOKE_USER:-nik}"
FULL=0
[ "${1:-}" = "--full" ] && FULL=1

PASS=0; FAIL=0
ok()   { echo "  ✅ $1"; PASS=$((PASS+1)); }
bad()  { echo "  ❌ $1"; FAIL=$((FAIL+1)); }
hdr()  { echo; echo "▶ $1"; }

# ---- 造测试用 JWT（走 app.auth.create_token，不碰真实密码）----
TOK=$(docker exec -i "$BACKEND_CTR" python3 -c "from app.auth import create_token;print(create_token('$USER_NAME'))" 2>/dev/null | tail -1)
if [ -z "$TOK" ]; then echo "❌ 无法生成 JWT（backend 容器没起？）"; exit 2; fi
H="X-Auth-Token: $TOK"   # 注意：鉴权头是 X-Auth-Token，不是 Authorization: Bearer

# 小工具：curl 取 HTTP 码 / body
code() { curl -s -o /dev/null -w "%{http_code}" "$@"; }
body() { curl -s "$@"; }

hdr "服务健康"
[ "$(code "$BASE/docs")" = "200" ] && ok "GET /docs 200" || bad "/docs 非 200"

hdr "鉴权（X-Auth-Token）"
ME=$(body "$BASE/api/auth/me" -H "$H")
echo "$ME" | grep -q "\"username\":\"$USER_NAME\"" && ok "/api/auth/me = $USER_NAME" || bad "/me 鉴权失败: $ME"

hdr "Provider 就绪"
PROV=$(body "$BASE/api/config/providers" -H "$H")
echo "$PROV" | grep -q '"llm"'   && ok "LLM provider 配置在册"   || bad "LLM provider 缺失"
echo "$PROV" | grep -q '"embed"' && ok "Embed provider 配置在册" || bad "Embed provider 缺失"

hdr "检索源白名单（回归点：openalex/google_scholar 曾被拒）"
# 搜索任务 API 必须接受 openalex（曾经 400）
SR=$(body -X POST "$BASE/api/tasks/search" -H "$H" -H 'Content-Type: application/json' \
  -d '{"query":"smoke test graph neural network","sources":["openalex","arxiv"],"max_results":2}')
SID=$(echo "$SR" | python3 -c "import sys,json;print(json.load(sys.stdin).get('task_id',''))" 2>/dev/null)
if [ -n "$SID" ]; then ok "POST /api/tasks/search 接受 openalex (task=$SID)"; else bad "搜索任务拒绝 openalex: $SR"; fi
# 聊天 body 也必须接受 openalex（曾被静默剥离 / 这里看是否 422）
CID=$(body -X POST "$BASE/api/chat/conversations" -H "$H" -H 'Content-Type: application/json' -d '{}' \
  | python3 -c "import sys,json;print(json.load(sys.stdin).get('conversation_id',''))" 2>/dev/null)
CC=$(code --max-time 8 -X POST "$BASE/api/chat/stream" -H "$H" -H 'Content-Type: application/json' \
  -d "{\"conversation_id\":\"$CID\",\"message\":\"smoke\",\"mode\":\"search\",\"sources\":[\"openalex\",\"arxiv\"]}")
[ "$CC" = "200" ] && ok "ChatStream 接受 sources=[openalex,...] (200)" || bad "ChatStream 拒绝 openalex (HTTP $CC)"

hdr "Chat ask（真 LLM 出字）"
CID2=$(body -X POST "$BASE/api/chat/conversations" -H "$H" -H 'Content-Type: application/json' -d '{}' \
  | python3 -c "import sys,json;print(json.load(sys.stdin).get('conversation_id',''))" 2>/dev/null)
ANS=$(curl -s -N --max-time 90 -X POST "$BASE/api/chat/stream" -H "$H" -H 'Content-Type: application/json' \
  -d "{\"conversation_id\":\"$CID2\",\"message\":\"用一句话解释过拟合\",\"mode\":\"ask\"}" \
  | grep -E '"type": "token"' | head -50 | python3 -c "
import sys,json
t=''
for line in sys.stdin:
    line=line.strip()
    if line.startswith('data: '):
        try: t+=str(json.loads(line[6:]).get('content') or '')
        except: pass
print(t[:120])")
[ -n "$ANS" ] && ok "chat ask 有回答：${ANS:0:50}…" || bad "chat ask 无 token 输出（LLM 没出字）"

hdr "任务重试字段（Phase 2 可观测性）"
TL=$(body "$BASE/api/tasks?limit=1" -H "$H")
echo "$TL" | grep -q '"retry_count"' && ok "任务返回含 retry_count 字段" || bad "任务缺 retry_count 字段"

if [ "$FULL" = "1" ] && [ -n "$SID" ]; then
  hdr "完整检索流水线（--full，等到 success/failed）"
  for i in $(seq 1 30); do
    ST=$(body "$BASE/api/tasks/$SID" -H "$H" | python3 -c "import sys,json;print(json.load(sys.stdin).get('status',''))" 2>/dev/null)
    [ "$ST" = "success" -o "$ST" = "failed" ] && break
    sleep 5
  done
  [ "$ST" = "success" ] && ok "检索流水线 success" || bad "检索流水线终态=$ST"
fi

echo; echo "════════ 结果：通过 $PASS / 失败 $FAIL ════════"
[ "$FAIL" -eq 0 ] || exit 1
