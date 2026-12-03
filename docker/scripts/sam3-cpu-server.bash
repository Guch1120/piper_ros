#!/usr/bin/env bash
# ホスト側で実行: SAM3 + YOLOE の CPU 推論 gRPC サーバ (port 50051) を起動する (NUC 用)。
# 実体は sam3/docker/cpu/run_server.bash (HSR/sam3 feature/try_cpu)。イメージ sam3-cpu-server:local を使う。
# ROS 側のブリッジは piper コンテナ内の sam3/grpc_sam3/ros2/sam3_bridge_node.py (cmd_sam3_cpu_bridge ペイン)。
#
# Enter で起動、q + Enter で終了。サーバが落ちたら Enter で再起動できる。
# MODE=sam3 (SAM3 のみ) などの環境変数は run_server.bash にそのまま渡る。
set -u
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUN_SERVER="$PROJECT_DIR/sam3/docker/cpu/run_server.bash"
CONTAINER=sam3-cpu-server

if [ ! -f "$RUN_SERVER" ]; then
    echo "[ERROR] $RUN_SERVER がありません (sam3 を HSR/sam3 の feature/try_cpu で clone してください)"
    exit 1
fi
if ! docker image inspect sam3-cpu-server:local >/dev/null 2>&1; then
    echo "[ERROR] イメージ sam3-cpu-server:local がありません。初回のみ: bash $RUN_SERVER build"
    exit 1
fi

while true; do
    echo "==================================================="
    echo "SAM3 + YOLOE CPU サーバ (gRPC :50051, MODE=${MODE:-hybrid})"
    echo "Enter で起動 / q + Enter で終了"
    echo "==================================================="
    read -r input
    [ "$input" = q ] && exit 0
    # 前回の残り (ペインを閉じてもコンテナは残る) があれば止める
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
    trap 'docker stop "$CONTAINER" >/dev/null 2>&1' INT
    bash "$RUN_SERVER"
    trap - INT
    echo "[INFO] サーバが終了しました"
done
