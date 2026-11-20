#!/usr/bin/env bash
# ============================================================
# 后端接口冒烟测试（契约 v1.1，可作为「后端接口测试结果」截图材料）
# 接口：POST /api/chat（SSE / 非流式调试）+ GET /health
#
# 用法：
#   1) 先在仓库根目录启动服务：python -m uvicorn backend.app.main:app --port 8000
#   2) 另开终端执行：bash backend/scripts/smoke_test.sh
#   可选：BASE_URL=http://127.0.0.1:9000 bash backend/scripts/smoke_test.sh
#
# 注意：Windows 上用 Git Bash 执行；请求体通过 stdin（--data-binary @-）发送，
#      避免 Windows curl.exe 把命令行参数里的中文转成 ANSI 导致服务端 JSON 解析失败。
# ============================================================
set -u

BASE_URL="${BASE_URL:-http://localhost:8000}"
JSON_HEADER="Content-Type: application/json"

line() { printf '%s\n' "------------------------------------------------------------"; }

# post_json <body> [额外 curl 参数...]
post_json() {
  local body="$1"; shift
  printf '%s' "$body" | curl -s -X POST "$BASE_URL/api/chat" \
    -H "$JSON_HEADER" --data-binary @- "$@"
}

line
echo "[0/4] 健康检查  GET $BASE_URL/health （应返回 200 + contract_version=1.1）"
line
printf '%s' "HTTP status: " ; curl -s -o /dev/null -w "%{http_code}\n" "$BASE_URL/health"
curl -s "$BASE_URL/health"
echo

line
echo "[1/4] 流式问答  POST $BASE_URL/api/chat （应逐帧输出：start → token* → citation? → done）"
line
post_json '{"question": "员工年假有多少天？", "session_id": "s-smoke-001", "stream": true}' -N
echo

line
echo "[2/4] 非流式问答（调试接口）  POST $BASE_URL/api/chat （应一次返回 JSON，含 answer/refs）"
line
post_json '{"question": "员工年假有多少天？", "stream": false}'
echo

line
echo "[3/4] 参数错误-空问题  （应返回 400 + EMPTY_QUESTION，且不是 SSE）"
line
printf '%s' "HTTP status: " ; printf '%s' '{"question": ""}' | curl -s -o /dev/null -w "%{http_code}\n" \
  -X POST "$BASE_URL/api/chat" -H "$JSON_HEADER" --data-binary @-
post_json '{"question": ""}'
echo

line
echo "[4/4] 参数错误-超长问题  （应返回 400 + QUESTION_TOO_LONG）"
line
LONG_QUESTION=$(printf 'x%.0s' $(seq 1 2001))
printf '%s' "HTTP status: " ; printf '{"question": "%s"}' "$LONG_QUESTION" | curl -s -o /dev/null -w "%{http_code}\n" \
  -X POST "$BASE_URL/api/chat" -H "$JSON_HEADER" --data-binary @-
printf '{"question": "%s"}' "$LONG_QUESTION" | curl -s -X POST "$BASE_URL/api/chat" \
  -H "$JSON_HEADER" --data-binary @-
echo

line
echo "冒烟测试结束。预期摘要："
echo "  - /health          200 + status=ok + contract_version=1.1"
echo "  - 流式             事件 start/token/citation/done，且逐帧到达"
echo "  - 非流式           200 + {answer, refs, message_id, session_id}"
echo "  - 空问题           400 + {\"error\":{\"code\":\"EMPTY_QUESTION\",...}}"
echo "  - 超长问题         400 + {\"error\":{\"code\":\"QUESTION_TOO_LONG\",...}}"
echo "若四段全部符合预期，即可作为「后端接口测试结果」留存。"
line
