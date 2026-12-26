#!/usr/bin/env bash

set -e

# ============================================================
# RUN-DOCKER-CONTAINER.bash
#
# ホスト側で実行する。
# 1. プロジェクトルートへ移動
# 2. xhost 設定
# 3. Dockerコンテナ起動
# 4. プロジェクト専用Terminator設定で layout を起動
# 5. Terminator終了時にコンテナ内のROS関連プロセスを確認・停止
#
# 表示先の選択:
#   --physical : 物理画面 (既定。従来どおり)
#   --virtual  : 仮想画面 :100 (デスクトップ表示)
#   --seamless : 仮想画面 :101 (アプリごとのウィンドウ)
#   指定なしで仮想画面の端末から実行した場合は、その仮想画面
#
# 注意:
# - コンテナ自体は停止しない
# - docker compose down はしない
# - ROS関連プロセスに Ctrl+C 相当の SIGINT を送る
# - SIGINTで残る場合は SIGTERM を送る
# ============================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$SCRIPT_DIR"
cd "$PROJECT_DIR"

# GPU の有無で docker-compose.yml (+ docker-compose.cpu.yml) を選ぶ -> PIPER_COMPOSE_FILES
# PIPER_GPU=0 で強制 CPU、PIPER_GPU=1 で強制 GPU
source "$PROJECT_DIR/docker/scripts/compose-files.bash"

for arg in "$@"; do
    case "$arg" in
        --physical) export COTYAKA_DISPLAY_MODE=physical ;;
        --virtual)  export COTYAKA_DISPLAY_MODE=virtual COTYAKA_DISPLAY_NUM=100 ;;
        --seamless) export COTYAKA_DISPLAY_MODE=virtual COTYAKA_DISPLAY_NUM=101 ;;
        *) echo "[ERROR] 不明な引数です: $arg (--physical / --virtual / --seamless)" >&2; exit 2 ;;
    esac
done
source "$PROJECT_DIR/docker/scripts/display-env.bash"
if piper_is_virtual; then
    piper_check_virtual_display
fi

DOCKER_CONTAINER_NAME="$PIPER_DEV_CONTAINER"   # GPU: piper-humble-dev / CPU: piper-humble-dev-cpu
DOCKER_SERVICE_NAME="piper-humble-dev"
TERMINATOR_CONFIG="$PROJECT_DIR/.config/terminator/config"
TERMINATOR_LAYOUT="${TERMINATOR_LAYOUT:-piper-arm}"   # NUC 用ラッパーは piper-arm-nuc を指定

export PIPER_PROJECT_DIR="$PROJECT_DIR"

# Ctrl+C と EXIT の両方で cleanup が二重実行されるのを防ぐ
# FLEXBE_WATCHER_PID： FLEXBE_WATCHER によって起動されるbashファイルのPIDを保持する
# FLEXBE_WATCHER： 起動するFlexbe の "view source" ボタンの押下でホスト側のVSCodeで開くためのwatcherスクリプトのパス
CLEANED_UP=0
FLEXBE_WATCHER_PID=""
FLEXBE_WATCHER="$PROJECT_DIR/docker/scripts/watch-flexbe-vscode.bash"

stop_flexbe_watcher() {
    if [[ -n "$FLEXBE_WATCHER_PID" ]]; then
        echo "[INFO] FlexBE VS Code watcher を停止します: PID=$FLEXBE_WATCHER_PID"
        kill "$FLEXBE_WATCHER_PID" 2>/dev/null || true
        wait "$FLEXBE_WATCHER_PID" 2>/dev/null || true
        FLEXBE_WATCHER_PID=""
    fi
}

cleanup() {
    if [ "$CLEANED_UP" -eq 1 ]; then
        return 0
    fi
    CLEANED_UP=1
    stop_flexbe_watcher

    echo
    echo "[INFO] cleanup: Terminator 終了後の処理を開始します"

    # SAM3 CPU サーバ (NUC, cmd_sam3_cpu_server ペイン) は docker run の別コンテナなので、ここで止める
    if docker ps --format '{{.Names}}' | grep -qx sam3-cpu-server; then
        echo "[INFO] sam3-cpu-server を停止します"
        docker stop sam3-cpu-server >/dev/null 2>&1 || true
    fi
    echo "[INFO] コンテナは停止しません: $DOCKER_CONTAINER_NAME"

    if ! docker ps --format '{{.Names}}' | grep -qx "$DOCKER_CONTAINER_NAME"; then
        echo "[WARN] $DOCKER_CONTAINER_NAME コンテナは起動していません"
        return 0
    fi

    docker exec "$DOCKER_CONTAINER_NAME" bash -lc '
        set +e

        # pkill -f が cleanup 実行中の bash 自身を巻き込まないようにする
        PATTERN="[r]os2|[r]os1|[r]oscore|[r]osmaster|[r]oslaunch|[l]aunch.py|[r]viz|[r]viz2|[g]azebo|[g]zserver|[g]zclient"

        echo "[INFO] cleanup before:"
        ps aux | grep -E "$PATTERN" | grep -v grep || true

        if ps aux | grep -E "$PATTERN" | grep -v grep >/dev/null; then
            echo
            echo "[INFO] ROS関連プロセスへ SIGINT を送信します"
            pkill -INT -f "$PATTERN" || true

            sleep 2
        else
            echo "[INFO] ROS関連プロセスは見つかりませんでした"
        fi

        echo
        echo "[INFO] cleanup after SIGINT:"
        ps aux | grep -E "$PATTERN" | grep -v grep || true

        if ps aux | grep -E "$PATTERN" | grep -v grep >/dev/null; then
            echo
            echo "[WARN] SIGINT後も残っているROS関連プロセスがあります"
            echo "[WARN] SIGTERM を送信します"

            pkill -TERM -f "$PATTERN" || true

            sleep 2

            echo
            echo "[INFO] cleanup after SIGTERM:"
            ps aux | grep -E "$PATTERN" | grep -v grep || true
        fi

        echo
        echo "[INFO] cleanup finished"
    ' || true
}

on_signal() {
    cleanup
    exit 130
}

trap cleanup EXIT
trap on_signal INT TERM

echo "[INFO] project dir: $PROJECT_DIR"
echo "[INFO] PIPER_PROJECT_DIR: $PIPER_PROJECT_DIR"
echo "[INFO] terminator config: $TERMINATOR_CONFIG"

echo "[INFO] display: $COTYAKA_DISPLAY_MODE (DISPLAY=${DISPLAY:-})"
# 仮想画面では cookie で認証するので xhost で開放しない
if ! piper_is_virtual; then
    xhost +local:docker
fi

echo "[INFO] docker mode: $PIPER_COMPOSE_MODE (PIPER_GPU=${PIPER_GPU:-auto})"
if docker compose "${PIPER_COMPOSE_FILES[@]}" ps "$DOCKER_SERVICE_NAME" --status running | grep -q "$DOCKER_CONTAINER_NAME"; then
    echo "[INFO] $DOCKER_CONTAINER_NAME コンテナは既に起動中"
else
    echo "[INFO] $DOCKER_CONTAINER_NAME コンテナを起動"
    if ! piper_is_virtual; then
        docker compose "${PIPER_COMPOSE_FILES[@]}" up -d "$DOCKER_SERVICE_NAME"
    elif docker inspect "$DOCKER_CONTAINER_NAME" >/dev/null 2>&1; then
        docker start "$DOCKER_CONTAINER_NAME" >/dev/null   # up だと DISPLAY の違いで作り直される
    else
        piper_with_physical_display docker compose "${PIPER_COMPOSE_FILES[@]}" up -d "$DOCKER_SERVICE_NAME"
    fi
fi

if [ ! -f "$TERMINATOR_CONFIG" ]; then
    echo "[ERROR] Terminator config が見つかりません: $TERMINATOR_CONFIG"
    exit 1
fi

if [ ! -f "$PIPER_PROJECT_DIR/docker/scripts/exec-in-docker-container.bash" ]; then
    echo "[ERROR] exec-in-docker-container.bash が見つかりません"
    echo "[ERROR] expected: $PIPER_PROJECT_DIR/docker/scripts/exec-in-docker-container.bash"
    exit 1
fi

if [ -f "$FLEXBE_WATCHER" ]; then
    if command -v code >/dev/null 2>&1; then
        echo "[INFO] FlexBE VS Code watcher をホスト側で起動します"
        bash "$FLEXBE_WATCHER" "$PROJECT_DIR" &
        FLEXBE_WATCHER_PID=$!
    else
        echo "[WARN] ホスト側の code コマンドが見つかりません。FlexBE VIEW SOURCE 連携は無効です"
    fi
else
    echo "[WARN] FlexBE watcher が見つかりません: $FLEXBE_WATCHER"
fi

echo "[INFO] ホスト側で Terminator を起動します..."
echo "[INFO] layout: $TERMINATOR_LAYOUT"

# -u: DBus を使わない。既に Terminator が開いている (この RUN スクリプトを Terminator の中から実行した等) と、
#     DBus 経由で既存インスタンスに渡されてすぐ終了し、-g の設定 (レイアウト) が読まれないため。
terminator -u -m -g "$TERMINATOR_CONFIG" -l "$TERMINATOR_LAYOUT"

echo "[INFO] Terminator が終了しました"