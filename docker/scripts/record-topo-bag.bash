#!/usr/bin/env bash
# ホストで実行: vlm_topo_nav の検証用に rosbag を取る (自己位置推定をあとで再生して試すため)。
#
#   bash docker/scripts/record-topo-bag.bash <名前> [--depth] [--no-kobuki] [--note "メモ"]
#   例: bash docker/scripts/record-topo-bag.bash corridor3f_run1 --note "3F 廊下を往復。途中で人が立ち止まる"
#
# 保存先: bags/topo/<日時>_<名前>/
#   main/    piper のコンテナで記録 (標準のメッセージ型: odom, IMU, URG, カメラ, tf, 地図作りの状態など)
#   kobuki/  Kobuki のコンテナで記録 (kobuki_ros_interfaces の型: エンコーダ生値・モータ電流・バンパ等)
#            piper のコンテナには kobuki_ros_interfaces が無く記録できないため、別に取る
#   meta.txt 日時、git のコミット、メモ、記録したトピック
# Ctrl-C で両方を止め、所有者を自分に直す (コンテナは root で書くため)。
#
# 大きさの目安: カラー画像 (JPEG 圧縮、1280x720 30fps) が大半で、1 分あたり 200〜300 MB。
# --depth を付けると位置合わせ済み深度 (PNG 圧縮) も取る (1 分あたりさらに数百 MB)。
set -u
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PIPER_CONTAINER="${PIPER_CONTAINER:-piper-humble-dev-cpu}"
KOBUKI_CONTAINER="${KOBUKI_CONTAINER:-oit-kobuki-ws-ros2}"
KOBUKI_WS="${KOBUKI_WS:-/home/kobuki/kobuki_ws}"           # Kobuki コンテナ内のパス
KOBUKI_WS_HOST="${KOBUKI_WS_HOST:-$HOME/guch1/kobuki_ws}"  # 同じ場所のホスト側のパス

NAME="" DEPTH=0 KOBUKI=1 NOTE=""
while [ $# -gt 0 ]; do
    case "$1" in
        --depth) DEPTH=1 ;;
        --no-kobuki) KOBUKI=0 ;;
        --note) NOTE="${2:-}"; shift ;;
        -h|--help) sed -n 2,16p "$0"; exit 0 ;;
        *) NAME="$1" ;;
    esac
    shift
done
if [ -z "$NAME" ]; then
    echo "usage: bash docker/scripts/record-topo-bag.bash <名前> [--depth] [--no-kobuki] [--note \"メモ\"]"
    exit 1
fi
STAMP="$(date +%Y%m%d_%H%M%S)"
RUN="${STAMP}_${NAME}"
HOST_DIR="$PROJECT_DIR/bags/topo/$RUN"
mkdir -p "$HOST_DIR"            # 親は自分の所有にしておく (kobuki/ をあとで移すため)

MAIN_TOPICS=(
    # Kobuki (標準の型)
    /odom /tf /tf_static /sensors/imu_data /sensors/imu_data_raw /kobuki/joint_states
    /commands/velocity /cmd_vel /diagnostics
    # URG
    /scan
    # RealSense (カラーは JPEG 圧縮版)
    /camera/camera/color/image_raw/compressed /camera/camera/color/camera_info
    # D435i の IMU (加速度+ジャイロ)。RealSense を enable_accel:=true enable_gyro:=true unite_imu_method:=2
    # で起動したときだけ出る。Kobuki のジャイロは角速度だけで加速度が無いので、滑りの検証に使う
    /camera/camera/imu
    # アーム (カメラの tf の元)
    /joint_states /robot_description
    # 地図作りと、その中で使う VLM・SAM3
    /vlm_topo_nav/status /vlm_topo_nav/graph /vlm_topo_nav/capture /vlm_topo_nav/auto
    /vlm_topo_nav/markers
    /iphone_llm/request /iphone_llm/response
    /object_name_list /object_name /sam3/objects /sam3/object_list
)
if [ "$DEPTH" = 1 ]; then
    MAIN_TOPICS+=(/camera/camera/aligned_depth_to_color/image_raw/compressedDepth
                  /camera/camera/aligned_depth_to_color/camera_info)
fi
KOBUKI_TOPICS=(
    /sensors/core /events/bumper /events/wheel_drop /events/cliff /events/button
    /events/power_system /events/robot_state /commands/led1 /commands/sound /commands/motor_power
)

ENV=()
for v in ROS_DOMAIN_ID ROS_LOCALHOST_ONLY; do
    [ -n "${!v:-}" ] && ENV+=(-e "$v")
done

running() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = true ]; }

{
    echo "run: $RUN"
    echo "start: $(date '+%Y-%m-%d %H:%M:%S %z')"
    echo "host: $(hostname)"
    echo "piper_ros: $(git -C "$PROJECT_DIR" rev-parse --short HEAD) ($(git -C "$PROJECT_DIR" rev-parse --abbrev-ref HEAD))"
    echo "ROS_DOMAIN_ID: ${ROS_DOMAIN_ID:-(container default)}"
    echo "note: $NOTE"
    echo "main topics: ${MAIN_TOPICS[*]}"
    [ "$KOBUKI" = 1 ] && echo "kobuki topics: ${KOBUKI_TOPICS[*]}"
} > "$HOST_DIR/meta.txt"

if ! running "$PIPER_CONTAINER"; then
    echo "[ERROR] $PIPER_CONTAINER が動いていません (RUN-DOCKER-CONTAINER-NUC.bash で起動してください)"
    exit 1
fi
# 未知の型の警告が 0.1 秒ごとに出るのを避けるため、piper 側には標準の型のトピックだけを渡している
docker exec -d "${ENV[@]}" "$PIPER_CONTAINER" bash -c "source /opt/ros/humble/setup.bash; \
    source /ros2_ws/install/setup.bash; cd /ros2_ws/bags/topo/$RUN && \
    exec ros2 bag record -o main ${MAIN_TOPICS[*]} > main.log 2>&1"
KOBUKI_RUN=""
if [ "$KOBUKI" = 1 ]; then
    if running "$KOBUKI_CONTAINER"; then
        KOBUKI_RUN="$KOBUKI_WS/bags/topo_tmp/$RUN"
        docker exec -d "${ENV[@]}" "$KOBUKI_CONTAINER" bash -c "source /opt/ros/humble/setup.bash; \
            source $KOBUKI_WS/install/setup.bash; mkdir -p $KOBUKI_RUN && cd $KOBUKI_RUN && \
            exec ros2 bag record -o kobuki ${KOBUKI_TOPICS[*]} > kobuki.log 2>&1"
    else
        echo "[WARN] $KOBUKI_CONTAINER が動いていないので kobuki/ は取りません"
        KOBUKI=0
    fi
fi

stop_all() {
    trap - INT TERM
    echo
    echo "[INFO] 記録を止めています..."
    docker exec "$PIPER_CONTAINER" pkill -INT -f "ros2 bag record -o main" >/dev/null 2>&1
    [ "$KOBUKI" = 1 ] && docker exec "$KOBUKI_CONTAINER" pkill -INT -f "ros2 bag record -o kobuki" >/dev/null 2>&1
    for _ in $(seq 1 60); do
        a=$(docker exec "$PIPER_CONTAINER" pgrep -f "ros2 bag record -o main" 2>/dev/null)
        b=""
        [ "$KOBUKI" = 1 ] && b=$(docker exec "$KOBUKI_CONTAINER" pgrep -f "ros2 bag record -o kobuki" 2>/dev/null)
        [ -z "$a$b" ] && break
        sleep 0.5
    done
    # コンテナは root で書くので、自分の所有に直す
    docker exec "$PIPER_CONTAINER" chown -R "$(id -u):$(id -g)" "/ros2_ws/bags/topo/$RUN" 2>/dev/null
    if [ "$KOBUKI" = 1 ]; then
        docker exec "$KOBUKI_CONTAINER" chown -R "$(id -u):$(id -g)" "$KOBUKI_RUN" 2>/dev/null
        src="$KOBUKI_WS_HOST/${KOBUKI_RUN#"$KOBUKI_WS"/}"
        if [ -d "$src/kobuki" ]; then
            mv "$src/kobuki" "$HOST_DIR/kobuki" && mv "$src/kobuki.log" "$HOST_DIR/" 2>/dev/null
            # 一時フォルダの親は root 所有なので、コンテナ内で消す (空のときだけ消える)
            docker exec "$KOBUKI_CONTAINER" rmdir "$KOBUKI_RUN" "$(dirname "$KOBUKI_RUN")" \
                "$KOBUKI_WS/bags" >/dev/null 2>&1
        else
            echo "[WARN] kobuki/ が見つかりません: $src"
        fi
    fi
    echo "end: $(date '+%Y-%m-%d %H:%M:%S %z')" >> "$HOST_DIR/meta.txt"
    echo "=================================================="
    echo "保存先: $HOST_DIR ($(du -sh "$HOST_DIR" | cut -f1))"
    docker exec "$PIPER_CONTAINER" bash -c "source /opt/ros/humble/setup.bash; \
        ros2 bag info /ros2_ws/bags/topo/$RUN/main 2>/dev/null" | grep -E "Duration|Messages|Topic:" \
        | sed -E 's/ *\| *Serialization Format: cdr//' | tee -a "$HOST_DIR/meta.txt"
    echo "=================================================="
    exit 0
}
trap stop_all INT TERM

echo "=================================================="
echo "rosbag 記録中: $HOST_DIR"
echo "  main/   ${#MAIN_TOPICS[@]} トピック$([ "$DEPTH" = 1 ] && echo " (深度あり)")"
[ "$KOBUKI" = 1 ] && echo "  kobuki/ ${#KOBUKI_TOPICS[@]} トピック"
echo "Ctrl-C で終了"
echo "=================================================="
T0=$(date +%s)
while true; do
    sleep 5
    if ! docker exec "$PIPER_CONTAINER" pgrep -f "ros2 bag record -o main" >/dev/null 2>&1; then
        echo "[ERROR] main の記録が止まりました。ログ: $HOST_DIR/main.log"
        tail -n 5 "$HOST_DIR/main.log" 2>/dev/null
        stop_all
    fi
    printf '\r記録中 %4ds  %s   ' $(( $(date +%s) - T0 )) "$(du -sh "$HOST_DIR" 2>/dev/null | cut -f1)"
done
