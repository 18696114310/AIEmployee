#!/bin/sh
# 卷里的文件不一定是 app 的：旧镜像以 root 跑过，或者有人从宿主机拷文件进卷
# （宿主机普通用户往往是 uid 1000）。web / expert 以 uid 10001 运行，读得动、
# 写不动，排班一改就 WRITE_FAILED。
#
# 所以容器以 root 起步，启动时把各个卷的属主交还给 app，再降权执行原命令。
# 只碰挂载点，不碰镜像里的代码；目录都很小（定义层 + 运行数据），耗时可以忽略。
# updater 单独以 root 跑（要碰 docker.sock），在 compose 里覆盖了自己的 entrypoint。
set -eu

APP_UID="${AIEMPLOYEE_UID:-10001}"
APP_GID="${AIEMPLOYEE_GID:-10001}"

if [ "$(id -u)" = "0" ]; then
  for dir in \
    /data \
    /app/06-experts \
    /app/07-assets/registry \
    /app/07-assets/sop \
    /app/07-assets/memory \
    /app/07-assets/policies \
    /app/07-assets/positions \
    /app/07-assets/skills \
    /app/08-staffing \
    /app/10-projects \
    /app/output; do
    if [ -d "$dir" ]; then
      chown -R "$APP_UID:$APP_GID" "$dir"
    fi
  done
  exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --init-groups "$@"
fi

exec "$@"
