#!/usr/bin/env bash
# ホスト側で実行: 127.0.0.1:LOCAL_PORT -> USB 接続の iPhone:DEVICE_PORT を転送する。
# usbmuxd はホストのサービスなので、転送はコンテナではなくホストで張る。
# piper-humble-dev は network_mode: host なので、コンテナ内の iphone_llm ブリッジは
# http://127.0.0.1:LOCAL_PORT にそのまま届く (ブリッジ側は manage_usb_forward:=false)。
#
# iproxy (libusbmuxd-tools) か pymobiledevice3 (sudo 不要: pip install --user pymobiledevice3) が必要。
# iPhone が抜けたり転送が落ちたりしたら、待ってから張り直す。Ctrl-C で終了。
set -u

LOCAL_PORT="${1:-8080}"
DEVICE_PORT="${2:-8080}"
# pymobiledevice3 は pipx / venv (~/.local/share/pymobiledevice3-venv) に入れている場合もある
export PATH="$HOME/.local/bin:$HOME/.local/share/pymobiledevice3-venv/bin:$PATH"

device_visible() {
    if command -v idevice_id >/dev/null 2>&1; then
        idevice_id -l 2>/dev/null | grep -q .
    else
        pymobiledevice3 usbmux list 2>/dev/null | grep -q '"DeviceClass": "iPhone"'
    fi
}

if command -v iproxy >/dev/null 2>&1; then
    FORWARD=(iproxy "$LOCAL_PORT" "$DEVICE_PORT")
elif command -v pymobiledevice3 >/dev/null 2>&1; then
    FORWARD=(pymobiledevice3 usbmux forward "$LOCAL_PORT" "$DEVICE_PORT")
else
    echo "[ERROR] iproxy も pymobiledevice3 も見つかりません (ホストにインストールしてください)"
    echo "        sudo apt install libusbmuxd-tools libimobiledevice-utils"
    echo "        または python3 -m pip install --user -U pymobiledevice3"
    exit 1
fi

trap 'echo; echo "[INFO] 転送を終了します"; exit 0' INT TERM

port_in_use() {
    ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "(127\.0\.0\.1|\*|0\.0\.0\.0|\[::1?\]):${LOCAL_PORT}$"
}

while true; do
    if port_in_use; then
        echo "[INFO] 127.0.0.1:${LOCAL_PORT} は既に転送中 (別の端末等で起動済み) なので、それを使います。"
        echo "       この端末では何もしません。10 秒ごとに確認し、止まったらここで張り直します..."
        while port_in_use; do sleep 10; done
        echo "[WARN] 既存の転送が止まりました"
        continue
    fi
    if ! device_visible; then
        echo "[WAIT] iPhone が見えません (USB 接続・信頼・ロック解除を確認)。5 秒後に再確認..."
        sleep 5
        continue
    fi
    echo "[INFO] USB 転送: 127.0.0.1:${LOCAL_PORT} -> iPhone:${DEVICE_PORT} (${FORWARD[0]})"
    echo "[INFO] iPhone アプリをフォアグラウンドで起動し、モデルをロードしておくこと"
    "${FORWARD[@]}"
    echo "[WARN] 転送が終了しました (code $?)。3 秒後に張り直します..."
    sleep 3
done
