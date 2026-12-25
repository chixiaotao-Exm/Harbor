#!/usr/bin/env bash
set -Eeuo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
MAIN_ADDR="127.0.0.1:1321"
OAUTH_ADDR="127.0.0.1:1324"
PROXY_ADDR="${HARBOR_LOCAL_PROXY_ADDR:-127.0.0.1:18080}"
DATA_DIR="${HARBOR_LOCAL_DATA:-${ROOT}/data-local}"
OPEN_BROWSER=0
NO_DEMO_DATA=0
RESET_DEMO_DATA=0

usage() {
  cat <<'EOF'
用法：bash scripts/start-local.sh [选项]

选项：
  --proxy-addr HOST:PORT  本地反向代理地址，默认 127.0.0.1:18080
  --data DIR              临时运行数据目录，默认 ./data-local
  --open-browser          启动后打开浏览器
  --no-demo-data          不注入本地脱敏演示数据
  --reset-demo-data       清理并重新注入本地脱敏演示数据
  -h, --help              显示帮助

也可以使用环境变量：
  HARBOR_LOCAL_PROXY_ADDR
  HARBOR_LOCAL_DATA
EOF
}

while (($# > 0)); do
  case "$1" in
    --proxy-addr)
      [[ $# -ge 2 ]] || { echo "缺少 --proxy-addr 的值" >&2; exit 2; }
      PROXY_ADDR="$2"
      shift 2
      ;;
    --data)
      [[ $# -ge 2 ]] || { echo "缺少 --data 的值" >&2; exit 2; }
      DATA_DIR="$2"
      shift 2
      ;;
    --open-browser)
      OPEN_BROWSER=1
      shift
      ;;
    --no-demo-data)
      NO_DEMO_DATA=1
      shift
      ;;
    --reset-demo-data)
      RESET_DEMO_DATA=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "未知选项：$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "$PROXY_ADDR" != 127.0.0.1:* && "$PROXY_ADDR" != \[::1\]:* ]]; then
  echo "本地代理必须绑定回环地址（例如 127.0.0.1:18080），当前值：$PROXY_ADDR" >&2
  exit 2
fi

if [[ "$DATA_DIR" != /* ]]; then
  DATA_DIR="$ROOT/$DATA_DIR"
fi
LOG_DIR="$DATA_DIR/logs"
mkdir -p "$LOG_DIR"

frontend_assets_ready() {
  local index="$ROOT/web/dist/index.html"
  [[ -f "$index" ]] || return 1
  local found=0
  local asset
  while IFS= read -r asset; do
    found=1
    [[ -f "$ROOT/web/dist$asset" ]] || return 1
  done < <(grep -oE '/assets/[^" ]+\.(js|css)' "$index" | sort -u)
  ((found == 1))
}

if ! frontend_assets_ready; then
  command -v pnpm >/dev/null 2>&1 || { echo "缺少 pnpm，无法构建 web/dist" >&2; exit 1; }
  echo "内嵌前端产物不完整，使用 pnpm 构建 web/dist..."
  (cd "$ROOT/web" && pnpm run build)
fi

command -v go >/dev/null 2>&1 || { echo "缺少 go" >&2; exit 1; }
command -v uv >/dev/null 2>&1 || { echo "缺少 uv" >&2; exit 1; }

main_pid=""
oauth_pid=""
proxy_pid=""

kill_tree() {
  local pid="$1"
  [[ -n "$pid" ]] || return 0
  if command -v pgrep >/dev/null 2>&1; then
    local child
    while IFS= read -r child; do
      [[ -n "$child" ]] && kill_tree "$child"
    done < <(pgrep -P "$pid" 2>/dev/null || true)
  fi
  kill -TERM "$pid" 2>/dev/null || true
}

cleanup() {
  trap - EXIT INT TERM
  kill_tree "$proxy_pid"
  kill_tree "$oauth_pid"
  kill_tree "$main_pid"
}
handle_signal() {
  exit 130
}
trap cleanup EXIT
trap handle_signal INT TERM

wait_endpoint() {
  local url="$1"
  local name="$2"
  local deadline=$((SECONDS + 120))
  while ((SECONDS < deadline)); do
    for pid in "$main_pid" "$oauth_pid" "$proxy_pid"; do
      if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then
        echo "$name 启动失败，进程 $pid 已退出，请查看 $LOG_DIR" >&2
        exit 1
      fi
    done
    if curl -fsS --max-time 3 "$url" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.5
done
  echo "$name 启动超时：$url，请查看 $LOG_DIR" >&2
  exit 1
}

cd "$ROOT"
HARBOR_AUTH_DISABLED=1 go run ./cmd/harbor -addr "$MAIN_ADDR" -data "$DATA_DIR" \
  >"$LOG_DIR/harbor.log" 2>"$LOG_DIR/harbor.err.log" &
main_pid=$!

HARBOR_AUTH_DISABLED=1 HARBOR_DB="$DATA_DIR/harbor.db" \
  uv run --with curl-cffi python sidecar/oauth_api.py \
  >"$LOG_DIR/oauth.log" 2>"$LOG_DIR/oauth.err.log" &
oauth_pid=$!

uv run python scripts/harbor-local-proxy.py \
  --listen "$PROXY_ADDR" --go "$MAIN_ADDR" --oauth "$OAUTH_ADDR" \
  >"$LOG_DIR/proxy.log" 2>"$LOG_DIR/proxy.err.log" &
proxy_pid=$!

wait_endpoint "http://${MAIN_ADDR}/api/health" "Go 主服务"
wait_endpoint "http://${OAUTH_ADDR}/api/oauth/health" "OAuth 边车"
wait_endpoint "http://${PROXY_ADDR}/api/oauth/health" "本地反向代理"

if (( ! NO_DEMO_DATA )); then
  seed_args=(run scripts/seed-demo-data.py --db "$DATA_DIR/harbor.db")
  if (( RESET_DEMO_DATA )); then
    seed_args+=(--reset)
  fi
  uv "${seed_args[@]}"
  echo "已加载脱敏演示数据。关闭演示数据请使用 --no-demo-data。"
fi

url="http://${PROXY_ADDR}/"
echo
echo "Harbor 本地环境已启动"
echo "访问地址：$url"
echo "OAuth 页面：${url}oauth"
echo "按 Ctrl+C 停止三个本地服务。"
echo "日志目录：$LOG_DIR"

if ((OPEN_BROWSER)); then
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 &
  elif command -v open >/dev/null 2>&1; then
    open "$url" >/dev/null 2>&1 &
  else
    echo "未找到可用的浏览器打开命令，请手动访问 $url"
  fi
fi

while :; do
  for pid in "$main_pid" "$oauth_pid" "$proxy_pid"; do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "本地服务进程 $pid 已退出，请查看 $LOG_DIR" >&2
      exit 1
    fi
  done
  sleep 1
done
