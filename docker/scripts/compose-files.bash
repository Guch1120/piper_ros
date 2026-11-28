#!/usr/bin/env bash
# source して使う。GPU の有無で docker compose の -f 引数を決め、配列 PIPER_COMPOSE_FILES に入れる。
#
#   source docker/scripts/compose-files.bash
#   docker compose "${PIPER_COMPOSE_FILES[@]}" up -d piper-humble-dev
#
# PIPER_GPU=auto (既定) : nvidia-smi で GPU が見えれば GPU 版、見えなければ CPU 版
# PIPER_GPU=1 / 0      : 強制 GPU / 強制 CPU

_PIPER_DOCKER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

piper_use_gpu() {
    case "${PIPER_GPU:-auto}" in
        1|true|yes|gpu) return 0 ;;
        0|false|no|cpu) return 1 ;;
    esac
    command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1
}

PIPER_COMPOSE_FILES=(-f "$_PIPER_DOCKER_DIR/docker-compose.yml")
if piper_use_gpu; then
    PIPER_COMPOSE_MODE=gpu
else
    PIPER_COMPOSE_MODE=cpu
    PIPER_COMPOSE_FILES+=(-f "$_PIPER_DOCKER_DIR/docker-compose.cpu.yml")
fi
export PIPER_COMPOSE_MODE
