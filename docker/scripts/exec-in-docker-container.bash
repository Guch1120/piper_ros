#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

cd "$PROJECT_DIR"

# GPU の有無で docker-compose.yml (+ docker-compose.cpu.yml) を選ぶ -> PIPER_COMPOSE_FILES
source "$SCRIPT_DIR/compose-files.bash"
# GUI の表示先 (物理画面 / 仮想画面)
source "$SCRIPT_DIR/display-env.bash"

CONTAINER_NAME="${1:-}"

if [ -z "$CONTAINER_NAME" ]; then
    echo "[ERROR] container name is required"
    echo "usage:"
    echo "  bash ./docker/scripts/exec-in-docker-container.bash <container_name> [command...]"
    exit 1
fi

shift

# CPU 版の上書き (別プロジェクト) は piper-humble-dev サービスだけに使う
TARGET_DESC="$CONTAINER_NAME"
REAL_CONTAINER="$CONTAINER_NAME"
if [ "$CONTAINER_NAME" = "piper-humble-dev" ]; then
    TARGET_DESC="$PIPER_DEV_CONTAINER ($PIPER_COMPOSE_MODE)"   # 実際に入るコンテナ名
    REAL_CONTAINER="$PIPER_DEV_CONTAINER"
else
    PIPER_COMPOSE_FILES=("${PIPER_COMPOSE_BASE[@]}")
fi

# GPU 必須のサービスは CPU モード (NUC) では起動しない
if [ "$PIPER_COMPOSE_MODE" = "cpu" ] && [ "$CONTAINER_NAME" = "sam3_noros" ]; then
    echo "[WARN] sam3_noros (GPU 版 SAM3 サーバ) は GPU が必要なため、CPU モードでは起動しません"
    echo "[WARN] CPU では HSR/sam3 の CPU 版 gRPC サーバ (HSR/sam3/docker/cpu/run_server.bash) を使ってください"
    exit 0
fi

# 同名のコンテナが別の compose プロジェクトで既に作られている場合 (例: NUC の oit-kobuki-ws-ros2 は
# ~/guch1/kobuki_ws/docker-compose.yml 製) は、compose up すると名前が衝突するので docker で直接扱う。
USE_PLAIN_DOCKER=0
if [ "$CONTAINER_NAME" != "piper-humble-dev" ] \
    && docker inspect "$CONTAINER_NAME" >/dev/null 2>&1 \
    && [ "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$CONTAINER_NAME")" != "$PROJECT_DIR/docker" ]; then
    USE_PLAIN_DOCKER=1
    TARGET_DESC="$CONTAINER_NAME (既存コンテナ: $(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$CONTAINER_NAME"))"
fi

if [ "$USE_PLAIN_DOCKER" = 1 ]; then
    if [ "$(docker inspect -f '{{.State.Running}}' "$CONTAINER_NAME")" != true ]; then
        echo "[INFO] starting container: $TARGET_DESC"
        docker start "$CONTAINER_NAME" >/dev/null
    fi
elif ! docker compose "${PIPER_COMPOSE_FILES[@]}" ps "$CONTAINER_NAME" --status running | grep -q "$CONTAINER_NAME"; then
    echo "[INFO] starting container: $TARGET_DESC"
    if ! piper_is_virtual; then
        docker compose "${PIPER_COMPOSE_FILES[@]}" up -d "$CONTAINER_NAME"
    elif docker inspect "$REAL_CONTAINER" >/dev/null 2>&1; then
        docker start "$REAL_CONTAINER" >/dev/null   # up だと DISPLAY の違いで作り直される
    else
        piper_with_physical_display docker compose "${PIPER_COMPOSE_FILES[@]}" up -d "$CONTAINER_NAME"
    fi
fi

# iPhone LLM の API キー: ホストのファイルを環境変数で渡す (値は表示しない)。
# compose にマウントを足すと既存コンテナが作り直されるため、exec 時に渡す方式にしている。
EXEC_ENV=()
IPHONE_KEY_FILE="${IPHONE_LLM_API_KEY_FILE:-$HOME/.config/iphone-local-ai/api-key}"
if [ -z "${IPHONE_LLM_API_KEY:-}" ] && [ -r "$IPHONE_KEY_FILE" ]; then
    IPHONE_LLM_API_KEY="$(tr -d '[:space:]' < "$IPHONE_KEY_FILE")"
fi
if [ -n "${IPHONE_LLM_API_KEY:-}" ]; then
    export IPHONE_LLM_API_KEY
    EXEC_ENV=(-e IPHONE_LLM_API_KEY)
fi

# 仮想画面のときだけ、この exec の表示先を切り替える (コンテナの設定は変えない)
if piper_is_virtual; then
    piper_prepare_container_display "$REAL_CONTAINER"
    EXEC_ENV+=("${PIPER_DISPLAY_EXEC_ENV[@]}")
fi

echo "[INFO] exec into container: $TARGET_DESC"
if [ "$USE_PLAIN_DOCKER" = 1 ]; then
    if [ $# -eq 0 ]; then
        docker exec -it "${EXEC_ENV[@]}" "$CONTAINER_NAME" bash
    else
        docker exec -it "${EXEC_ENV[@]}" "$CONTAINER_NAME" bash -lc "$*; exec bash"
    fi
elif [ $# -eq 0 ]; then
    echo "[INFO] command: bash"
    echo "----------------------------------------"
    docker compose "${PIPER_COMPOSE_FILES[@]}" exec "${EXEC_ENV[@]}" "$CONTAINER_NAME" bash
else
    USER_COMMAND="$*"
    echo "[INFO] command: $USER_COMMAND"
    echo "----------------------------------------"
    docker compose "${PIPER_COMPOSE_FILES[@]}" exec "${EXEC_ENV[@]}" "$CONTAINER_NAME" bash -lc "$USER_COMMAND; exec bash"
fi