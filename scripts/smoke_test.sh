#!/usr/bin/env bash
# 对运行中的网页做关键操作冒烟测试。
# 用法：先启动服务（docker compose up --build 或 python3 run.py），再执行 scripts/smoke_test.sh
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"

echo "== 健康检查 =="
curl -fsS "${BASE_URL}/api/health" && echo

echo "== 关键操作冒烟（样例全流程 + 冲突退回） =="
python3 "${DIR}/smoke_test.py" "${BASE_URL}"
