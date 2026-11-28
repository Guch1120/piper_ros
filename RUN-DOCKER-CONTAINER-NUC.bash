#!/usr/bin/env bash
# ============================================================
# RUN-DOCKER-CONTAINER-NUC.bash
#
# GPU (NVIDIA) の無い PC (NUC) 用。ホスト側で実行する。
# RUN-DOCKER-CONTAINER.bash を CPU 版で起動するだけのラッパー:
#   - コンテナ: piper-humble-dev-cpu (イメージ piper-ros-humble-dev:cpu、
#               docker/docker-compose.cpu.yml、compose プロジェクト piper-ros-cpu)
#   - Terminator のレイアウトは piper-arm-nuc (piper-arm と同じ配置で、GPU 版 SAM3 の 2 ペインを
#     CPU 版 SAM3+YOLOE の gRPC サーバ (ホスト) とその ROS ブリッジ (piper コンテナ) に置き換えたもの)
#   - cotyaka-* (robot-core) のコンテナは使わない・触らない
#
# 初回だけ:
#   docker compose -f docker/docker-compose.yml -f docker/docker-compose.cpu.yml build piper-humble-dev
#   (起動後、piper の shell ペインで) source /opt/ros/humble/setup.bash && bash setup_all.bash
#   SAM3 CPU サーバのイメージ: bash sam3/docker/cpu/run_server.bash build
#
# GPU 機で実行しても GPU 版のコンテナ (piper-humble-dev) には触らない (別コンテナとして共存する)。
# ============================================================
export PIPER_GPU=0
export TERMINATOR_LAYOUT="${TERMINATOR_LAYOUT:-piper-arm-nuc}"
exec bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/RUN-DOCKER-CONTAINER.bash" "$@"
