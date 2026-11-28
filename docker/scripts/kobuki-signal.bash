#!/usr/bin/env bash
# ホストで実行: vlm_topo_nav の状態 (停止してほしい / 動かしてよい) を Kobuki の LED1 とブザーで知らせる。
# kobuki_ros_interfaces は Kobuki のコンテナ (oit-kobuki-ws-ros2) にしか無いので、そこで動かす。
# piper_ros はそのコンテナにマウントされていないため、スクリプトを標準入力で渡す。
#
#   bash docker/scripts/kobuki-signal.bash             # LED + ブザー
#   bash docker/scripts/kobuki-signal.bash --no-sound  # LED だけ
# Ctrl-C で終了 (LED を消す)。
set -eu
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$PROJECT_DIR/src/vlm_topo_nav/tools/kobuki_signal.py"
CONTAINER="${KOBUKI_CONTAINER:-oit-kobuki-ws-ros2}"
KOBUKI_WS="${KOBUKI_WS:-/home/kobuki/kobuki_ws}"

if [ "$(docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null)" != true ]; then
    echo "[INFO] starting container: $CONTAINER"
    docker start "$CONTAINER" >/dev/null
fi
ENV=()
for v in ROS_DOMAIN_ID ROS_LOCALHOST_ONLY; do
    [ -n "${!v:-}" ] && ENV+=(-e "$v")
done
# -t を付けると標準入力でスクリプトを渡せないので -i だけ。docker exec は Ctrl-C をコンテナ内へ転送しないので、
# 終了時に pkill で止める (LED の消灯は python 側の終了処理)。bash は前面のコマンドの実行中は trap を
# 遅らせるため、docker exec は裏で動かして wait で待つ (wait はシグナルで抜ける)。
stop() {
    trap - INT TERM
    docker exec "$CONTAINER" pkill -INT -f "vlm_topo_kobuki_signal_main" >/dev/null 2>&1 || true
    wait "$PID" 2>/dev/null
    exit 0
}
docker exec -i "${ENV[@]}" "$CONTAINER" bash -c "source /opt/ros/humble/setup.bash; \
    source $KOBUKI_WS/install/setup.bash; exec -a vlm_topo_kobuki_signal_main python3 -u - $*" < "$SCRIPT" &
PID=$!
trap stop INT TERM
wait "$PID"
