#!/bin/bash
# Astra agent 凭证引导：在本地 gateway 注册新 consumer，凭证写入 ~/.astra/agent.env
# 设计：凭证按实例生成，不提取/不迁移/不共享 —— 你的 key 永不出你的机器。
#   领取凭证需要运维授权（.env 的 ADMIN_TOKEN），安装文件（install.sh）不需要。
# 用法: bootstrap.sh [--name consumer名]   （默认 agent_<hostname>）
set -e
AGENT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$AGENT_DIR/.." && pwd)"
ENV_FILE="$PROJECT_DIR/.env"
OUT="$HOME/.astra/agent.env"

NAME="agent_$(hostname -s)"
[ "${1:-}" = "--name" ] && [ -n "${2:-}" ] && NAME="$2"

# 运维授权 token 从 gateway 的 .env 读取（单一事实来源）
[ -f "$ENV_FILE" ] || { echo "❌ 缺少 $ENV_FILE"; exit 1; }
ADMIN_TOKEN="$(grep '^ADMIN_TOKEN=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '\"')"
[ -n "$ADMIN_TOKEN" ] || { echo "❌ $ENV_FILE 缺少 ADMIN_TOKEN"; exit 1; }
BASE="${ASTRA_GATEWAY_BASE:-http://localhost:8000}"

# 已有凭证时拒绝覆盖（防误操作清掉在用凭证）
if [ -f "$OUT" ]; then
    echo "⚠️  $OUT 已存在。如需更换凭证请先: mv $OUT $OUT.bak"
    exit 1
fi

echo "→ 注册 consumer 「$NAME」 @ $BASE ..."
RESP="$(curl -sS -X POST "$BASE/api/v1/consumers/register" \
    -H "Content-Type: application/json" \
    -H "X-Admin-Token: $ADMIN_TOKEN" \
    -d "{\"name\": \"$NAME\", \"type\": \"claude_code\", \"owner_name\": \"agent\", \"owner_email\": \"agent@localhost\", \"description\": \"bootstrapped by agent/bootstrap.sh\", \"permissions\": [\"send_message\", \"get_status\"]}" || true)"

KEY="$(echo "$RESP" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("api_key",""))' 2>/dev/null || true)"
SECRET="$(echo "$RESP" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d.get("api_secret",""))' 2>/dev/null || true)"
if [ -z "$KEY" ] || [ -z "$SECRET" ]; then
    echo "❌ 注册失败: ${RESP:-无响应}"
    echo "   排查: gateway 是否运行（scripts/start_all.sh status）/ ADMIN_TOKEN 是否正确"
    exit 1
fi

mkdir -p "$HOME/.astra"
umask 177
cat > "$OUT" << EOF
# Astra agent 凭证（本机实例，bootstrap 生成，勿提交勿同步）
ASTRA_API_KEY=$KEY
ASTRA_API_SECRET=$SECRET
ASTRA_GATEWAY_BASE=$BASE
EOF
chmod 600 "$OUT"
echo "✓ 凭证已写入 $OUT（600，仅本机）"
echo "下一步: $AGENT_DIR/install.sh 安装 hooks，然后重启 Claude Code 会话"
