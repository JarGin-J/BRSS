#!/usr/bin/env bash
# ============================================================
# BiliRSS 服务器端一键部署脚本（Python 环境 / 生产级）
# 用法（在已上传代码的服务器上执行）：
#   cd /opt/bili-rss
#   # 方式 A：直接用 export 注入密钥后运行
#   export BILI_RSS_BASE_URL="http://your-server-ip-or-domain:5000"
#   export BRSS_DELETE_SECRET_KEY="你的删除密钥"
#   export BRSS_MYSQL_PASSWORD="你的MySQL密码"
#   export BRSS_MYSQL_HOST="mysql.example.com"
#   export BRSS_MYSQL_PORT="23946"
#   export BRSS_MYSQL_USER="root"
#   export BRSS_MYSQL_DB="brss"
#   sudo -E bash setup_server.sh
#
#   # 方式 B：把上面的 export 写进 /opt/bili-rss/.env.server，脚本会自动 source
#   # （注意 .env.server 切勿提交到仓库）
#
# 前置：代码已在 /opt/bili-rss（含 bili_rss/ 包与 requirements.txt），系统已装 python3
# ============================================================
set -euo pipefail

RB="${RB:-/opt/bili-rss}"
SVC="${SVC:-bilisrs}"
APP_PORT="${APP_PORT:-5000}"
WORKERS="${BRSS_GUNICORN_WORKERS:-2}"

# 若提供了 .env.server，则加载（不 echo 密钥）
if [[ -f "$RB/.env.server" ]]; then
  set -a; source "$RB/.env.server"; set +a
fi

# ══ 部署前校验：密钥必须已注入（脱敏副本不含真实值，必须本机填入）══
_missing=0
if [[ -z "${BRSS_MYSQL_PASSWORD:-}" || "${BRSS_MYSQL_PASSWORD}" == *"请替换"* || "${BRSS_MYSQL_PASSWORD}" == "CHANGE_ME"* ]]; then
  echo "❌ 未设置 BRSS_MYSQL_PASSWORD（真实 MySQL 密码，必填）" >&2
  _missing=1
fi
if [[ -z "${BRSS_DELETE_SECRET_KEY:-}" || "${BRSS_DELETE_SECRET_KEY}" == *"请替换"* || "${BRSS_DELETE_SECRET_KEY}" == "CHANGE_ME"* ]]; then
  echo "❌ 未设置 BRSS_DELETE_SECRET_KEY（删除密钥，必填）" >&2
  _missing=1
fi
if [[ "$_missing" -eq 1 ]]; then
  echo "💡 部署前请先注入密钥，再运行本脚本：" >&2
  echo "   方式 A：export BRSS_MYSQL_PASSWORD=... BRSS_DELETE_SECRET_KEY=... \\" >&2
  echo "            BILI_RSS_BASE_URL=http://服务器IP:5000 sudo -E bash setup_server.sh" >&2
  echo "   方式 B：把上面的 export 写入 $RB/.env.server 后运行 sudo bash setup_server.sh" >&2
  exit 1
fi

echo "==> 运行时目录"
mkdir -p "$RB"/{audio,meta,rss,cookies,covers,bilicast_covers,logs}

echo "==> 创建虚拟环境"
if [[ ! -x "$RB/venv/bin/python" ]]; then
  if ! python3 -m venv "$RB/venv" 2>/dev/null; then
    echo "  venv 创建失败，安装 python3-venv ..."
    apt-get update -y >/dev/null 2>&1
    apt-get install -y python3-venv python3-pip
    python3 -m venv "$RB/venv"
  fi
fi

echo "==> 安装依赖"
"$RB/venv/bin/pip" install --upgrade pip -q
"$RB/venv/bin/pip" install -r "$RB/requirements.txt" -q
"$RB/venv/bin/pip" install gunicorn -q

echo "==> 写 systemd 单元"
BASE_URL="${BILI_RSS_BASE_URL:-http://$(hostname -I | awk '{print $1}'):$APP_PORT}"
ENV_BLOCK="Environment=\"BILI_RSS_BASE_URL=$BASE_URL\""
[[ -n "${BRSS_DELETE_SECRET_KEY:-}" ]] && ENV_BLOCK+=$'\n'"Environment=\"BRSS_DELETE_SECRET_KEY=${BRSS_DELETE_SECRET_KEY}\""
[[ -n "${BRSS_MYSQL_PASSWORD:-}" ]]  && ENV_BLOCK+=$'\n'"Environment=\"BRSS_MYSQL_PASSWORD=${BRSS_MYSQL_PASSWORD}\""
ENV_BLOCK+=$'\n'"Environment=\"BRSS_MYSQL_HOST=${BRSS_MYSQL_HOST:mysql.example.com}\""
ENV_BLOCK+=$'\n'"Environment=\"BRSS_MYSQL_PORT=${BRSS_MYSQL_PORT:-23946}\""
ENV_BLOCK+=$'\n'"Environment=\"BRSS_MYSQL_USER=${BRSS_MYSQL_USER:-root}\""
ENV_BLOCK+=$'\n'"Environment=\"BRSS_MYSQL_DB=${BRSS_MYSQL_DB:-brss}\""

cat > "/etc/systemd/system/${SVC}.service" <<EOF
[Unit]
Description=BiliRSS Audio RSS Server
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=${RB}
${ENV_BLOCK}
ExecStart=${RB}/venv/bin/gunicorn -w ${WORKERS} -b 0.0.0.0:${APP_PORT} bili_rss.app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

echo "==> 启用并启动"
systemctl daemon-reload
systemctl enable "$SVC"
systemctl restart "$SVC"
sleep 3
systemctl is-active "$SVC" && echo "✅ $SVC 已启动" || { echo "❌ 启动失败，查看日志："; journalctl -u "$SVC" -n 30 --no-pager; exit 1; }
echo "==> 本地探测 / -> HTTP $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:${APP_PORT}/)"
