#!/usr/bin/env bash
# Alienware で実行する。SSH トンネルを張り、NUC の仮想画面をウィンドウで開く。
# docker/display/ だけをコピーすれば動く (リポジトリ全体は不要)。
#   connect-display.bash build                 : クライアントのイメージを作る (初回と更新時)
#   connect-display.bash [--wired|--remote]    : 接続 (既定は有線)
#   connect-display.bash --seamless [--remote] : 1 つの大きな窓ではなく、アプリごとのウィンドウで表示
#   connect-display.bash screenshot [--remote] : 仮想画面を Alienware の ~/Pictures に保存 (接続中でも可)
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE=cotyaka-display-client:7.0.3
STYLE=desktop
REMOTE_REPO="${PIPER_REPO:-/home/robo25/guch1/piper_ros}"
HOST="${SSH_WIRED:-cotyaka}"
TERMINAL=1
SHOT=0

for arg in "$@"; do
    case "$arg" in
        build) exec docker build --target client --build-arg "UID=$(id -u)" --build-arg "GID=$(id -g)" -t "$IMAGE" "$DIR" ;;
        --wired)  HOST="${SSH_WIRED:-cotyaka}" ;;
        --remote) HOST="${SSH_REMOTE:-cotyaka-remote}" ;;
        screenshot) SHOT=1 ;;
        --seamless) STYLE=seamless ;;
        --no-terminal) TERMINAL=0 ;;   # NUC ホストの端末を自動で出さない
        *) echo "usage: connect-display.bash [build | screenshot] [--seamless] [--wired | --remote] [--no-terminal]" >&2; exit 2 ;;
    esac
done
SERVER="bash '$REMOTE_REPO/docker/display/scripts/display-server.bash'"
if [ "$STYLE" = seamless ]; then
    SERVER+=" --seamless"; PORT=14601; CLOSE=forward; EXTRA=()
else
    PORT=14600; CLOSE=disconnect
    # 既定のままだと、壁紙の上でウィンドウを動かしたときに大きく遅れることがある (サーバー側の指定では効かない)
    EXTRA=(--min-quality=90 --min-speed=60)
fi
LOCAL_PORT="${LOCAL_PORT:-$PORT}"
XPRA_PORT="${XPRA_PORT:-$PORT}"
die() { echo "[ERROR] $*" >&2; exit 1; }

if [ "$SHOT" = 1 ]; then
    FILE="$HOME/Pictures/cotyaka-$(date +%Y%m%d-%H%M%S).png"
    mkdir -p "$HOME/Pictures"
    ssh -o BatchMode=yes -o ConnectTimeout=8 "$HOST" \
        "$SERVER screenshot -" > "$FILE" \
        || { rm -f "$FILE"; die "スクリーンショットを取得できません"; }
    echo "[INFO] 保存しました: $FILE"
    exit 0
fi

[ -n "${DISPLAY:-}" ] || die "DISPLAY がありません。Alienware の画面上の端末で実行してください"
docker image inspect "$IMAGE" >/dev/null 2>&1 || die "イメージがありません。先に connect-display.bash build を実行してください"
if ss -ltnH | awk '{print $4}' | grep -qE "[:.]$LOCAL_PORT\$"; then
    die "ローカルポート $LOCAL_PORT は使用中です (LOCAL_PORT=別の番号 で変更できます)"
fi

umask 077
TMP="$(mktemp -d)"
CTL="$TMP/ssh"
cleanup() {
    [ -S "$CTL" ] && ssh -S "$CTL" -O exit "$HOST" 2>/dev/null || true   # 自分のトンネルだけ閉じる
    rm -rf "$TMP"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

echo "[INFO] $HOST に接続します"
ssh -fNT -M -S "$CTL" -o BatchMode=yes -o ConnectTimeout=8 -o ExitOnForwardFailure=yes \
    -L "127.0.0.1:$LOCAL_PORT:127.0.0.1:$XPRA_PORT" "$HOST" \
    || die "SSH 接続に失敗しました (ssh $HOST を確認してください)"
remote() { ssh -S "$CTL" -o BatchMode=yes "$HOST" "$@"; }

remote 'cat "$HOME/.config/cotyaka/display/password"' > "$TMP/password" || die "NUC からパスワードを取得できません"
if ! remote "$SERVER status" 2>/dev/null; then
    [ "$STYLE" = seamless ] || die "NUC の仮想画面が動いていません"
    echo "[INFO] Seamless 用の仮想画面を起動します"
    remote "$SERVER start" >/dev/null || die "起動できませんでした"
fi
remote "$SERVER status" >/dev/null || die "NUC の仮想画面が動いていません"
if [ "$TERMINAL" = 1 ]; then
    remote "$SERVER terminal" || true
fi

# この画面の cookie だけを、コンテナのホスト名に依存しない形で渡す
touch "$TMP/Xauthority"
xauth nlist "$DISPLAY" | sed 's/^..../ffff/' | xauth -f "$TMP/Xauthority" nmerge - 2>/dev/null
[ -s "$TMP/Xauthority" ] || die "$DISPLAY の認証情報を取得できません (echo \$XDG_SESSION_TYPE が x11 か確認してください)"

if [ "$STYLE" = seamless ]; then
    echo "[INFO] 切断するには、この端末で Ctrl+C を押します (アプリは NUC で動き続けます)"
    echo "[INFO] 各ウィンドウの×は、そのアプリを終了します"
else
    echo "[INFO] ウィンドウを閉じても、NUC 側の仮想画面と ROS は動き続けます"
fi
docker run --rm --network host --ipc host --cap-drop ALL --security-opt no-new-privileges \
    -e DISPLAY="$DISPLAY" -e XAUTHORITY=/run/client/Xauthority \
    -v /tmp/.X11-unix:/tmp/.X11-unix:ro -v "$TMP:/run/client:ro" "$IMAGE" \
    xpra attach "tcp://127.0.0.1:$LOCAL_PORT/" --password-file=/run/client/password \
        --window-close="$CLOSE" "${EXTRA[@]}" --audio=no --printing=no --file-transfer=no --open-files=no --open-url=no \
        --webcam=no --mdns=no --splash=no --opengl="${XPRA_OPENGL:-no}"
