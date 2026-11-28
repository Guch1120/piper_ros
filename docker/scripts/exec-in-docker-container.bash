#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"

cd "$PROJECT_DIR"

# GPU の有無で docker-compose.yml (+ docker-compose.cpu.yml) を選ぶ -> PIPER_COMPOSE_FILES
source "$SCRIPT_DIR/compose-files.bash"

CONTAINER_NAME="${1:-}"

if [ -z "$CONTAINER_NAME" ]; then
    echo "[ERROR] container name is required"
    echo "usage:"
    echo "  bash ./docker/scripts/exec-in-docker-container.bash <container_name> [command...]"
    exit 1
fi

shift

if ! docker compose "${PIPER_COMPOSE_FILES[@]}" ps "$CONTAINER_NAME" --status running | grep -q "$CONTAINER_NAME"; then
    echo "[INFO] starting container: $CONTAINER_NAME ($PIPER_COMPOSE_MODE)"
    docker compose "${PIPER_COMPOSE_FILES[@]}" up -d "$CONTAINER_NAME"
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

echo "[INFO] exec into container: $CONTAINER_NAME"
if [ $# -eq 0 ]; then
    echo "[INFO] command: bash"
    echo "----------------------------------------"
    docker compose "${PIPER_COMPOSE_FILES[@]}" exec "${EXEC_ENV[@]}" "$CONTAINER_NAME" bash
else
    USER_COMMAND="$*"
    echo "[INFO] command: $USER_COMMAND"
    echo "----------------------------------------"
    docker compose "${PIPER_COMPOSE_FILES[@]}" exec "${EXEC_ENV[@]}" "$CONTAINER_NAME" bash -lc "$USER_COMMAND; exec bash"
fi