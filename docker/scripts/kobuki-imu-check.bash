#!/usr/bin/env bash
# ホストで実行: Kobuki のジャイロ (IMU) の確認。静止のずれ (5 分) と回転の合い方を、ブザーと色付きの表示で案内する。
# kobuki_ros_interfaces は Kobuki のコンテナ (oit-kobuki-ws-ros2) にしか無いので、そこで動かす (対話なので -it)。
#
#   bash docker/scripts/kobuki-imu-check.bash
#   imu> s          # 静止 5 分 (s 60 なら 60 秒)
#   imu> r 1        # 手で 1 回転 (Enter で開始、元の向きに戻したら Enter)
#   imu> q
set -eu
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$PROJECT_DIR/src/vlm_topo_nav/tools/imu_check.py"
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
docker cp "$SCRIPT" "$CONTAINER:/tmp/imu_check.py"
exec docker exec -it "${ENV[@]}" "$CONTAINER" bash -c "source /opt/ros/humble/setup.bash; \
    source $KOBUKI_WS/install/setup.bash; exec python3 -u /tmp/imu_check.py"
