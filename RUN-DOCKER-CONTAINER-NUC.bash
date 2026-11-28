#!/usr/bin/env bash
# ============================================================
# RUN-DOCKER-CONTAINER-NUC.bash
#
# GPU (NVIDIA) の無い PC (NUC) 用。ホスト側で実行する。
# RUN-DOCKER-CONTAINER.bash を CPU 版で起動するだけのラッパー:
#   - コンテナ: piper-humble-dev-cpu (イメージ piper-ros-humble-dev:cpu、
#               docker/docker-compose.cpu.yml、compose プロジェクト piper-ros-cpu)
#   - Terminator のレイアウト・各ペインのコマンドは GPU 版と同じ (piper-arm)
#
# 初回だけ:
#   docker compose -f docker/docker-compose.yml -f docker/docker-compose.cpu.yml build piper-humble-dev
#   (起動後、piper の shell ペインで) bash setup_all.bash
#
# GPU 機で実行しても GPU 版のコンテナ (piper-humble-dev) には触らない (別コンテナとして共存する)。
# ============================================================
export PIPER_GPU=0
exec bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/RUN-DOCKER-CONTAINER.bash" "$@"
