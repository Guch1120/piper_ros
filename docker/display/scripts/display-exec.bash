#!/usr/bin/env bash
# 起動済みコンテナの GUI を仮想画面に出す。停止中のコンテナは起動しない。
#   display-exec.bash [--seamless] [--service piper-humble-dev|oit-kobuki-ws-ros2] -- rviz2 [引数...]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
source "$ROOT/docker/scripts/compose-files.bash"
COTYAKA_DISPLAY_MODE=virtual
if [ "${1:-}" = --seamless ]; then COTYAKA_DISPLAY_NUM=101; shift; fi
source "$ROOT/docker/scripts/display-env.bash"

SERVICE=piper-humble-dev
if [ "${1:-}" = --service ]; then SERVICE="${2:?--service の値がありません}"; shift 2; fi
[ "${1:-}" = -- ] && shift
[ $# -gt 0 ] || { echo "usage: display-exec.bash [--seamless] [--service NAME] -- command [args...]" >&2; exit 2; }

CONTAINER="$SERVICE"; WS=/home/kobuki/kobuki_ws
if [ "$SERVICE" = piper-humble-dev ]; then CONTAINER="$PIPER_DEV_CONTAINER"; WS=/ros2_ws; fi
if [ "$(docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null)" != true ]; then
    echo "[ERROR] $CONTAINER は起動していません (このコマンドは自動起動しません)" >&2
    exit 1
fi
piper_prepare_container_display "$CONTAINER"
TTY=(-i); [ -t 0 ] && [ -t 1 ] && TTY=(-it)
exec docker exec "${TTY[@]}" "${PIPER_DISPLAY_EXEC_ENV[@]}" "$CONTAINER" bash -c '
    ws=$1; shift
    source /opt/ros/humble/setup.bash
    if [ -f "$ws/install/setup.bash" ]; then source "$ws/install/setup.bash"; fi
    exec "$@"' _ "$WS" "$@"
