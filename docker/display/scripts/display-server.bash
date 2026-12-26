#!/usr/bin/env bash
# NUC で実行する。仮想画面 (cotyaka-display-server) だけを操作し、他のコンテナには触らない。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
COTYAKA_DISPLAY_MODE=physical
if [ "${1:-}" = --seamless ]; then
    STYLE_ARG=(--seamless); shift
    NAME=cotyaka-seamless-server COTYAKA_DISPLAY_NUM=101
    export DISPLAY_STYLE=seamless XPRA_PORT="${XPRA_PORT:-14601}"
else
    STYLE_ARG=()
    NAME=cotyaka-display-server COTYAKA_DISPLAY_NUM=100
    export DISPLAY_STYLE=desktop XPRA_PORT="${XPRA_PORT:-14600}"
fi
source "$ROOT/docker/scripts/display-env.bash"

export DISPLAY_NAME="$NAME" DISPLAY_RUNTIME="$COTYAKA_DISPLAY_RUNTIME"
export DISPLAY_UID="$(id -u)" DISPLAY_GID="$(id -g)"
export DISPLAY_SECRET_DIR="${DISPLAY_SECRET_DIR:-$HOME/.config/cotyaka/display}"
compose() { docker compose -p "$NAME" -f "$SCRIPT_DIR/../compose.server.yml" "$@"; }

usage() {
    cat <<'U'
usage: display-server.bash [--seamless] <command>
  既定はデスクトップ表示 (:100)、--seamless はアプリごとのウィンドウ (:101)
  build     イメージを作る (初回と更新時。ネットワークが必要)
  start     起動して、使えるようになるまで待つ
  stop      仮想画面だけを止める (仮想画面上の GUI は終了する)
  restart   stop + start
  status    状態を表示する
  logs      ログを表示する (docker logs の引数を渡せる)
  screenshot [FILE]  仮想画面を PNG で保存する (- で標準出力)
  terminal  NUC ホストの Terminator を仮想画面に出す (--new で追加)
U
}

prepare() {
    ( umask 077
      mkdir -p "$COTYAKA_DISPLAY_RUNTIME" "$DISPLAY_SECRET_DIR"
      echo '*' > "$ROOT/.runtime/.gitignore"          # cookie を git に入れない
      if [ ! -s "$DISPLAY_SECRET_DIR/password" ]; then
          head -c 24 /dev/urandom | base64 | tr -d '\n' > "$DISPLAY_SECRET_DIR/password"
      fi )
    chmod 700 "$COTYAKA_DISPLAY_RUNTIME" "$DISPLAY_SECRET_DIR"
}

running() { [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = true ]; }

start() {
    prepare
    if ! compose up -d --no-build --pull never --wait --wait-timeout 60; then
        echo "[ERROR] 起動できませんでした" >&2
        docker logs --tail 20 "$NAME" >&2 || true
        # 番号やポートの競合で再起動を繰り返さないように止める
        docker stop "$NAME" >/dev/null 2>&1 || true
        return 1
    fi
    start_agent
    echo "[INFO] 仮想画面 :$COTYAKA_DISPLAY_NUM を使えます"
}

status() {
    docker ps -a --filter "name=^$NAME\$" --format '{{.Names}}: {{.Status}}'
    if piper_check_virtual_display; then echo "X11: OK (:$COTYAKA_DISPLAY_NUM)"; else return 1; fi
    ss -ltnH | awk -v p=":$XPRA_PORT$" '$4 ~ p {print "Xpra: " $4}'
}

screenshot() {
    local file="${1:-$HOME/Pictures/cotyaka-$(date +%Y%m%d-%H%M%S).png}"
    piper_check_virtual_display
    local grab=(docker exec -e DISPLAY=":$COTYAKA_DISPLAY_NUM" -e XAUTHORITY=/run/display/Xauthority "$NAME"
        python3 -c 'import os,sys; from PIL import ImageGrab; ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).save(sys.stdout.buffer, "PNG")')
    if [ "$file" = - ]; then "${grab[@]}"; return; fi
    mkdir -p "$(dirname "$file")"
    "${grab[@]}" > "$file" || { rm -f "$file"; return 1; }
    echo "[INFO] 保存しました: $file"
}

REQUEST_FIFO="$COTYAKA_DISPLAY_RUNTIME/terminal.request"
AGENT_PID="$COTYAKA_DISPLAY_RUNTIME/agent.pid"

# pid ファイルのプロセスが、本当に期待したものかを確認して PID を出力する
alive() {
    local pid; pid="$(cat "$1" 2>/dev/null)" || return 1
    [ -n "$pid" ] && grep -qsaF -- "$2" "/proc/$pid/cmdline" && echo "$pid"
}

open_terminal() {
    # 普段の Terminator 設定の default レイアウト (端末 1 つ) を使う。ROS を起動するレイアウトは読まない
    local conf=(-l default) run="/run/user/$(id -u)"
    [ -f "$HOME/.config/terminator/config" ] || conf=(-g /dev/null)
    # -u: 物理画面の Terminator に渡さない
    ( cd "$ROOT"
      if [ -d "$run" ]; then export XDG_RUNTIME_DIR="$run"; fi
      if [ -S "$run/bus" ]; then export DBUS_SESSION_BUS_ADDRESS="unix:path=$run/bus"; fi
      exec env -u SSH_TTY -u SSH_CONNECTION -u SSH_CLIENT -u TMUX \
          -u DISPLAY_UID -u DISPLAY_GID -u DISPLAY_SECRET_DIR \
          -u DISPLAY_NAME -u DISPLAY_RUNTIME -u DISPLAY_STYLE -u XPRA_PORT \
          COTYAKA_DISPLAY_MODE=virtual COTYAKA_DISPLAY_NUM="$COTYAKA_DISPLAY_NUM" DISPLAY=":$COTYAKA_DISPLAY_NUM" XAUTHORITY="$COTYAKA_XAUTHORITY" \
          setsid bash -lc 'exec terminator "$@"' _ -u "${conf[@]}" -T "NUC host: $(hostname)" \
    ) </dev/null >/dev/null 2>&1 3>&- &
    TERMINAL_PID=$!
}

# 仮想画面の端末ボタンの合図を待つ。受け取った内容は使わない
agent() {
    exec 3<>"$REQUEST_FIFO"
    while read -r -u 3 _; do
        if piper_check_virtual_display; then open_terminal; fi
        sleep 1
        while read -r -t 0.01 -u 3 _; do :; done   # 連打は 1 回にまとめる
    done
}

start_agent() {
    [ "$DISPLAY_STYLE" = desktop ] || return 0   # Seamless には端末ボタンがない
    if alive "$AGENT_PID" "display-server.bash" >/dev/null; then return 0; fi
    rm -f "$REQUEST_FIFO"
    mkfifo -m 600 "$REQUEST_FIFO"
    setsid bash "$SCRIPT_DIR/display-server.bash" agent </dev/null >/dev/null 2>&1 &
    echo $! > "$AGENT_PID"
}

stop_agent() {
    local pid
    if pid="$(alive "$AGENT_PID" "display-server.bash")"; then kill "$pid"; fi
    rm -f "$AGENT_PID" "$REQUEST_FIFO"
}

terminal() {
    piper_check_virtual_display
    start_agent
    local pidfile="$COTYAKA_DISPLAY_RUNTIME/terminal.pid" pid
    if [ "${1:-}" != --new ] && pid="$(alive "$pidfile" terminator)"; then
        echo "[INFO] ホストの端末は起動済みです (PID=$pid)"
        return 0
    fi
    open_terminal
    sleep 2
    kill -0 "$TERMINAL_PID" 2>/dev/null || { echo "[ERROR] Terminator を起動できませんでした" >&2; return 1; }
    echo "$TERMINAL_PID" > "$pidfile"
    echo "[INFO] ホストの端末を仮想画面に出しました (PID=$TERMINAL_PID)"
}

stop() {
    stop_agent
    if running; then docker stop "$NAME" >/dev/null; fi
}

cmd="${1:-}"; [ $# -gt 0 ] && shift
case "$cmd" in
    build)    prepare; compose build "$@" ;;
    start)    start ;;
    stop)     stop; echo "[INFO] 停止しました" ;;
    restart)  stop; start ;;
    agent)    agent ;;   # 内部用 (start / terminal から起動)
    status)   status ;;
    logs)     docker logs "$@" "$NAME" ;;
    screenshot) screenshot "$@" ;;
    terminal) terminal "$@" ;;
    *)        usage; exit 2 ;;
esac
