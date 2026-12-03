#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
image=piper-moka-gateway:nuc
container=piper-moka-gateway
volume=piper-moka-state

if [[ "${1:-}" == build ]]; then
    context="$(mktemp -d -t moka-image.XXXXXX)"
    trap 'rm -r -- "$context"' EXIT
    mkdir -p "$context/src/sam3_bridge/scripts" "$context/moka-gateway"
    cp -a "$repo/src/moka_gateway" "$context/src/moka_gateway"
    cp -a "$repo/moka-gateway/presence" "$context/moka-gateway/presence"
    cp "$repo/src/sam3_bridge/scripts/segment_overlay.proto" "$context/src/sam3_bridge/scripts/"
    docker build -f "$repo/moka-gateway/Dockerfile" --build-arg "BASE_IMAGE=${MOKA_BASE_IMAGE:-piper-ros-humble-dev:cpu}" -t "$image" "$context"
    exit
fi

bind="${MOKA_BIND:-}"
if [[ -z "$bind" ]]; then
    bind="$(tailscale ip -4)"
fi
docker volume create "$volume" >/dev/null
docker run --rm --network none -v "$volume:/var/lib/moka" --entrypoint python3 "$image" -c '
import os
import secrets

try:
    fd = os.open("/var/lib/moka/token", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    pass
else:
    with os.fdopen(fd, "w") as token:
        token.write(secrets.token_urlsafe(40))
'
if docker container inspect "$container" >/dev/null 2>&1; then
    current_image="$(docker container inspect --format '{{.Image}}' "$container")"
    desired_image="$(docker image inspect --format '{{.Id}}' "$image")"
    if [[ "$current_image" != "$desired_image" ]]; then
        echo "[ERROR] $container は旧イメージです。動作停止後にコンテナを作り直してください。" >&2
        exit 1
    fi
    docker start "$container" >/dev/null
else
    docker run -d --name "$container" --restart unless-stopped --network host --ipc host \
        -e "MOKA_BIND=$bind" -e "MOKA_PORT=${MOKA_PORT:-8765}" \
        -e "ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-12}" -e RMW_IMPLEMENTATION=rmw_fastrtps_cpp \
        -e MOKA_HYBRID_ENDPOINT -e MOKA_SAM3_ENDPOINT -e MOKA_YOLOE_ENDPOINT \
        -v "$volume:/var/lib/moka" "$image" >/dev/null
fi
echo "[INFO] 接続先は http://$bind:${MOKA_PORT:-8765} です。稼働状態は GET /state で確認してください。"
