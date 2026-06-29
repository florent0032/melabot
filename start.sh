#!/usr/bin/env bash
# ─────────────────────────────────────────────
#  Mela 一键启动脚本
#  用法: ./start.sh          (默认开发模式)
#        ./start.sh --prod    (生产模式，不安装依赖)
# ─────────────────────────────────────────────
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"

MODE="${1:-dev}"
BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  echo ""
  echo "🛑 正在停止 Mela …"
  [ -n "$BACKEND_PID" ]  && kill "$BACKEND_PID"  2>/dev/null
  [ -n "$FRONTEND_PID" ] && kill "$FRONTEND_PID" 2>/dev/null
  wait 2>/dev/null
  echo "✅ Mela 已停止。"
}
trap cleanup EXIT INT TERM

# ── 1. 激活虚拟环境 ─────────────────────────
if [ -d "$ROOT/venv" ]; then
  echo "🐍 检测到虚拟环境，正在激活…"
  source "$ROOT/venv/bin/activate"
  PY="python"
else
  echo "⚠️  未检测到虚拟环境，使用系统 Python"
  echo "   提示: 运行 python3 -m venv venv 创建虚拟环境"
  PY="python3"
fi

# ── 2. 安装依赖（仅 dev 模式）──────────────────
if [ "$MODE" != "--prod" ]; then
  echo ""
  echo "📦 安装后端依赖…"
  "$PY" -m pip install -q -r "$ROOT/requirements.txt"

  echo "📦 安装前端依赖…"
  cd "$ROOT/dashboard/flagent"
  npm install --silent
  cd "$ROOT"
fi

# ── 3. 启动后端 ────────────────────────────────
echo ""
echo "  __  __      _         __  __       _   "
echo " |  \/  | ___| |_ __ _ |  \/  | ___ | |_ "
echo " | |\/| |/ _ \ __/ _\` || |\/| |/ _ \| __|"
echo " | |  | |  __/ || (_| || |  | | (_) | |_ "
echo " |_|  |_|\___|\__\__,_||_|  |_|\___/ \__|"
echo ""
echo "🚀 启动后端 (http://localhost:8000) …"
"$PY" -m uvicorn flagent.server.app:app \
  --host 0.0.0.0 --port 8000 \
  $([ "$MODE" != "--prod" ] && echo "--reload") &
BACKEND_PID=$!

# ── 4. 启动前端 ────────────────────────────────
echo "🚀 启动前端 (http://localhost:3000) …"
cd "$ROOT/dashboard/flagent"
npm run dev &
FRONTEND_PID=$!
cd "$ROOT"

# ── 5. 等待 ────────────────────────────────────
echo ""
echo "═══════════════════════════════════════════"
echo "  🍈 Mela 已启动！"
echo "  后端  → http://localhost:8000"
echo "  前端  → http://localhost:3000"
echo "  PID   → 后端=$BACKEND_PID  前端=$FRONTEND_PID"
echo "  按 Ctrl+C 停止所有服务"
echo "═══════════════════════════════════════════"
echo ""
wait
