#!/usr/bin/env bash
# 在 WSL(Ubuntu-22.04)里把 AIEmployee 跑进容器。重复执行安全。
#
# 前提：Windows 侧已开启 WSL 镜像网络（.wslconfig: networkingMode=mirrored），
#      否则 NAT 模式下到不了绑在 127.0.0.1 的代理，直连也出不去。
#
# 用法（PowerShell）：
#   wsl -d Ubuntu-22.04 -u root bash "/mnt/d/my poject/github/AIEmployee/scripts/wsl-bootstrap.sh"
# 换端口 / 换代理端口：
#   wsl -d Ubuntu-22.04 -u root env PORT=18000 PROXY=http://127.0.0.1:7897 bash "/mnt/d/.../wsl-bootstrap.sh"

set -euo pipefail

PROJECT_WIN="/mnt/d/my poject/github/AIEmployee"
TARGET="/opt/aiemployee"
IMAGE="${IMAGE:-aiemployee:local}"
PORT="${PORT:-8080}"
PROXY="${PROXY:-http://127.0.0.1:7897}"

log() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
ok()  { printf '\033[1;32m   %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m!! %s\033[0m\n' "$*" >&2; exit 1; }

probe() { curl -s -m 12 -o /dev/null -w '%{http_code}' "$@" || true; }

# ---------- 0. 前置条件 ----------
[ "$(id -u)" = "0" ] || die "要用 root：wsl -u root bash $0"
[ -d "$PROJECT_WIN" ] || die "找不到项目目录：$PROJECT_WIN"
ok "项目目录存在"

# ---------- 1. 出网：先直连，不行就走代理 ----------
log "1/6 检查出网"
code=$(probe https://registry-1.docker.io/v2/)
if [ "$code" = "000" ]; then
  code=$(probe -x "$PROXY" https://registry-1.docker.io/v2/)
  [ "$code" != "000" ] || die "直连和代理 $PROXY 都不通。
   检查：1) Windows 是否已 wsl --shutdown 让 .wslconfig 生效
        2) 代理软件监听端口是不是 7897
        3) 代理是否开了 TUN/允许局域网"
  export http_proxy="$PROXY" https_proxy="$PROXY"
  export HTTP_PROXY="$PROXY" HTTPS_PROXY="$PROXY"
  export no_proxy="localhost,127.0.0.1" NO_PROXY="localhost,127.0.0.1"
  ok "直连不通，已切代理 $PROXY（HTTP $code）"
else
  ok "直连可用（HTTP $code，401 是未鉴权的正常响应）"
fi
code=$(probe https://pypi.org/simple/)
[ "$code" != "000" ] || die "连不上 PyPI（$code），docker build 装不上依赖"
ok "PyPI 可达（HTTP $code）"

# ---------- 2. Docker ----------
log "2/6 Docker Engine"
if command -v docker >/dev/null 2>&1; then
  ok "已安装：$(docker --version)"
else
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ca-certificates curl gnupg rsync >/dev/null
  curl -fsSL https://get.docker.com | sh
  ok "安装完成：$(docker --version)"
fi
docker compose version >/dev/null 2>&1 || {
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker-compose-plugin >/dev/null
}
ok "compose：$(docker compose version --short 2>/dev/null || echo 已装)"

# ---------- 3. dockerd：daemon 自己也要走代理，否则拉不到基础镜像 ----------
log "3/6 启动 dockerd 并配代理"
if [ -n "${http_proxy:-}" ]; then
  DAEMON_JSON="/etc/docker/daemon.json"
  mkdir -p /etc/docker
  if [ -f "$DAEMON_JSON" ] && grep -q '"proxies"' "$DAEMON_JSON"; then
    ok "daemon.json 已有 proxies，跳过"
  else
    python3 - "$DAEMON_JSON" "$PROXY" <<'PY'
import json, os, sys
path, proxy = sys.argv[1], sys.argv[2]
data = {}
if os.path.exists(path) and os.path.getsize(path) > 0:
    try:
        data = json.load(open(path))
    except Exception:
        data = {}
data.setdefault("proxies", {
    "http-proxy": proxy,
    "https-proxy": proxy,
    "no-proxy": "localhost,127.0.0.1",
})
json.dump(data, open(path, "w"), indent=2)
PY
    ok "写入 /etc/docker/daemon.json proxies"
  fi
fi

if [ -d /run/systemd/system ] && systemctl list-unit-files docker.service >/dev/null 2>&1; then
  systemctl enable docker >/dev/null 2>&1 || true
  systemctl restart docker >/dev/null 2>&1 || systemctl start docker >/dev/null 2>&1 || true
else
  service docker restart >/dev/null 2>&1 || service docker start >/dev/null 2>&1 || true
fi
for i in $(seq 1 20); do docker info >/dev/null 2>&1 && break; sleep 1; done
docker info >/dev/null 2>&1 || die "dockerd 没起来：service docker status / /var/log/docker.log"
ok "dockerd 在跑：$(docker info --format '{{.ServerVersion}}')"

# ---------- 4. 代码进 ext4 ----------
log "4/6 复制代码到 $TARGET（/mnt/d 上构建慢十倍）"
command -v rsync >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq rsync >/dev/null
mkdir -p "$TARGET"
rsync -a --delete \
  --exclude '.git' --exclude 'output' --exclude '__pycache__' \
  --exclude '*.sqlite3' --exclude '*.sqlite3-*' --exclude '*.log' \
  --exclude '.pytest_cache' --exclude '.pt-*' --exclude '.idea' --exclude '.env' \
  "$PROJECT_WIN"/ "$TARGET"/
[ -f "$TARGET/.env" ] || cp "$TARGET/.env.example" "$TARGET/.env"
ok "已同步"

# ---------- 5. 构建 ----------
log "5/6 构建镜像 $IMAGE"
COMMIT="$(git -C "$PROJECT_WIN" rev-parse --short HEAD 2>/dev/null || echo local)"
cd "$TARGET"
BUILD_ARGS=(
  --build-arg APP_VERSION="$(date +%Y.%m.%d)"
  --build-arg APP_COMMIT="$COMMIT"
  --build-arg APP_BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  --build-arg APP_IMAGE_REF="$IMAGE"
)
if [ -n "${http_proxy:-}" ]; then
  BUILD_ARGS+=(
    --build-arg "HTTP_PROXY=$http_proxy" --build-arg "http_proxy=$http_proxy"
    --build-arg "HTTPS_PROXY=$https_proxy" --build-arg "https_proxy=$https_proxy"
    --build-arg "NO_PROXY=localhost,127.0.0.1" --build-arg "no_proxy=localhost,127.0.0.1"
  )
fi
docker build "${BUILD_ARGS[@]}" -t "$IMAGE" . || die "构建失败，看上面 pip 那几行（多半是代理没传进 build）"
ok "构建完成：$(docker image inspect -f '{{.Id}}' "$IMAGE" | cut -c1-19)"

# ---------- 6. 起容器 ----------
log "6/6 启动容器（宿主机 $PORT → 容器 8000）"
export AIEMPLOYEE_IMAGE="$IMAGE" AIEMPLOYEE_PORT="$PORT"
docker compose up -d
sleep 4
docker compose ps
for i in $(seq 1 20); do
  code=$(probe "http://127.0.0.1:$PORT/api/projects")
  [ "$code" = "200" ] && break
  sleep 2
done
[ "$code" = "200" ] || die "容器起来了但接口不通（HTTP $code）：docker compose logs web"
ok "接口通了：http://127.0.0.1:$PORT/api/projects → 200"

log "完成"
printf '  Windows 浏览器： http://localhost:%s\n' "$PORT"
printf '  日志： docker compose -f %s/docker-compose.yml logs -f web\n' "$TARGET"
printf '  停止： docker compose -f %s/docker-compose.yml down\n' "$TARGET"
printf '  说明：容器没有代理，所以「设置 → 版本」的检查更新会显示无法检查；本地 tag 也不会「有新镜像」。\n'
