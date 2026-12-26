#!/usr/bin/env bash
# source して使う。GUI の表示先 (物理画面 / 仮想画面) を決める。
#
#   COTYAKA_DISPLAY_MODE=physical (既定) : 従来どおり。何も変更しない
#   COTYAKA_DISPLAY_MODE=virtual         : cotyaka-display-server の仮想画面
#     COTYAKA_DISPLAY_NUM=100 (既定) はデスクトップ表示、101 は Seamless (アプリごとのウィンドウ)
#   未指定で DISPLAY が仮想画面を指している場合は virtual とみなす
#
# 仮想画面のまま従来の compose up / xhost を実行すると、停止中のコンテナが作り直されて中の環境が消え、
# 仮想画面の認証も外れるため、呼び出し側は piper_is_virtual で分岐する。

_PIPER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [ -z "${COTYAKA_DISPLAY_NUM:-}" ]; then
    case "${DISPLAY:-}" in
        :101|:101.*) COTYAKA_DISPLAY_NUM=101 ;;
        *)           COTYAKA_DISPLAY_NUM=100 ;;
    esac
fi
COTYAKA_DISPLAY_RUNTIME="$_PIPER_ROOT/.runtime/display"
[ "$COTYAKA_DISPLAY_NUM" = 100 ] || COTYAKA_DISPLAY_RUNTIME+="-$COTYAKA_DISPLAY_NUM"
COTYAKA_XAUTHORITY="$COTYAKA_DISPLAY_RUNTIME/Xauthority"

_piper_display_is_virtual() {
    [[ "${DISPLAY:-}" =~ ^:(100|101|$COTYAKA_DISPLAY_NUM)(\.[0-9]+)?$ ]]
}

piper_is_virtual() { [ "$COTYAKA_DISPLAY_MODE" = virtual ]; }

# 物理画面の環境変数を付けてコマンドを実行する (compose に仮想画面の DISPLAY を見せない)
piper_with_physical_display() {
    local auth="/run/user/$(id -u)/gdm/Xauthority"
    if [ -f "$auth" ]; then
        DISPLAY="${COTYAKA_PHYSICAL_DISPLAY:-:0}" XAUTHORITY="$auth" "$@"
    else
        env -u XAUTHORITY DISPLAY="${COTYAKA_PHYSICAL_DISPLAY:-:0}" "$@"
    fi
}

# 仮想画面に接続できるか。できなければ理由を表示して 1 を返す
piper_check_virtual_display() {
    if [ ! -r "$COTYAKA_XAUTHORITY" ] \
        || ! DISPLAY=":$COTYAKA_DISPLAY_NUM" XAUTHORITY="$COTYAKA_XAUTHORITY" timeout 5 xset q >/dev/null 2>&1; then
        echo "[ERROR] 仮想画面 :$COTYAKA_DISPLAY_NUM に接続できません" >&2
        local opt=""; [ "$COTYAKA_DISPLAY_NUM" != 101 ] || opt="--seamless "
        echo "[ERROR] bash docker/display/scripts/display-server.bash ${opt}start で起動してください" >&2
        return 1
    fi
}

# コンテナ内の GUI を仮想画面に向ける docker exec の引数を、配列 PIPER_DISPLAY_EXEC_ENV に入れる。
# 接続用の cookie は標準入力でコンテナ内に渡す (引数やログに出さない)。
piper_prepare_container_display() {
    local container="$1" path="/tmp/.cotyaka-display-xauthority-$COTYAKA_DISPLAY_NUM"
    piper_check_virtual_display || return 1
    docker exec -i "$container" sh -c "umask 077; cat > $path.\$\$ && mv -f $path.\$\$ $path" \
        < "$COTYAKA_XAUTHORITY" || return 1
    PIPER_DISPLAY_EXEC_ENV=(-e "DISPLAY=:$COTYAKA_DISPLAY_NUM" -e "XAUTHORITY=$path" -e QT_X11_NO_MITSHM=1)
}

case "${COTYAKA_DISPLAY_MODE:-}" in
    "") if _piper_display_is_virtual; then COTYAKA_DISPLAY_MODE=virtual; else COTYAKA_DISPLAY_MODE=physical; fi ;;
    virtual|physical) ;;
    *)  echo "[ERROR] COTYAKA_DISPLAY_MODE は physical か virtual です: $COTYAKA_DISPLAY_MODE" >&2; exit 2 ;;
esac

if piper_is_virtual; then
    export DISPLAY=":$COTYAKA_DISPLAY_NUM" XAUTHORITY="$COTYAKA_XAUTHORITY"
elif _piper_display_is_virtual; then
    # 仮想画面の端末から physical を選んだ場合だけ、物理画面に戻す
    export DISPLAY="${COTYAKA_PHYSICAL_DISPLAY:-:0}"
    if [ -f "/run/user/$(id -u)/gdm/Xauthority" ]; then
        export XAUTHORITY="/run/user/$(id -u)/gdm/Xauthority"
    else
        unset XAUTHORITY
    fi
fi
export COTYAKA_DISPLAY_MODE COTYAKA_DISPLAY_NUM
