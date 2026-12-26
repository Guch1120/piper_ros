#!/usr/bin/env bash
# Display Server の起動処理 (コンテナ内)
set -euo pipefail

NUM="${DISPLAY_NUM:-100}"
PORT="${XPRA_PORT:-14600}"
SIZE="${SCREEN_SIZE:-1920x1080}"
SOCKET="/tmp/.X11-unix/X$NUM"
export XAUTHORITY=/run/display/Xauthority XDG_RUNTIME_DIR=/tmp/xdg

# 使用中の番号には触らない。待ち受けのない自分の残骸だけ消す (host network なのでホストの X も見える)
if ss -lxH | grep -qE "/tmp/\.X11-unix/X$NUM( |$)"; then
    echo "[ERROR] display :$NUM は使用中です" >&2
    exit 1
fi
if [ -S "$SOCKET" ] && [ -O "$SOCKET" ]; then
    echo "[INFO] 前回の残骸を削除します: $SOCKET"
    rm -f "$SOCKET"
fi

umask 077
mkdir -p "$XDG_RUNTIME_DIR"
[ -s /run/secrets/display/password ] || { echo "[ERROR] パスワードファイルがありません" >&2; exit 1; }
touch "$XAUTHORITY"

# TCP はループバックだけ。HTML5 / VNC / RDP / SSH / 音声 / 印刷 / ファイル転送は使わない。
# rfb-upgrade=no は必須: 7.0.3 より前は VNC 経由で認証を回避される (GHSA-2w56-48vc-38vr)
# 既定のままだと、描き続ける画面やウィンドウ移動で送信間隔が延び、操作の遅延が 150 ms を超える
export XPRA_BATCH_MAX_DELAY="${XPRA_BATCH_MAX_DELAY:-20}"
case "${DISPLAY_STYLE:-desktop}" in
    desktop)  STYLE=(desktop ":$NUM" --resize-display="$SIZE" --start=startxfce4) ;;
    # ウィンドウは接続側で管理するので、デスクトップ環境は起動しない。
    # --start=true: 何も指定しないと Xpra が起動用のウィンドウを出す
    seamless) STYLE=(seamless ":$NUM" --resize-display=yes --exit-with-windows=no --start=true) ;;
    *) echo "[ERROR] DISPLAY_STYLE が不正です: $DISPLAY_STYLE" >&2; exit 1 ;;
esac
exec xpra "${STYLE[@]}" --daemon=no --attach=no --use-display=no --systemd-run=no \
    --bind=none --bind-tcp="127.0.0.1:$PORT,auth=file(filename=/run/secrets/display/password)" \
    --rfb-upgrade=no --rdp-upgrade=no --html=off --http-scripts=off --ssl=off --ssh=no --mdns=no \
    --audio=no --pulseaudio=no --printing=no --file-transfer=no --open-files=no --open-url=no --webcam=no \
    --start-new-commands=no --exit-with-children=no --exit-with-client=no \
    --clipboard="${XPRA_CLIPBOARD:-yes}" --refresh-rate="${XPRA_REFRESH_RATE:-60}"
