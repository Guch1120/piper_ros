#!/usr/bin/env bash
# 仮想画面のメモリを記録し、増え続けていないかを調べる (NUC で実行。読み取りだけで、何も止めない)
#   measure-display.bash record     : 現在の値を 1 回記録する (cron から 10 分ごとに呼ぶ)
#   measure-display.bash report     : 記録を集計する
#   measure-display.bash install    : cron に登録する / uninstall で解除 (記録は残る)
set -euo pipefail
SELF="$(readlink -f "${BASH_SOURCE[0]}")"
LOG="${COTYAKA_DISPLAY_LOG:-$HOME/.local/state/cotyaka/display-memory.csv}"
TAG='# cotyaka-display-measure'

record() {
    mkdir -p "$(dirname "$LOG")"
    [ -s "$LOG" ] || echo 'time,container,clients,restarts,process,pid,start_ticks,rss_anon_kb,rss_kb,threads,container_anon_kb,mem_available_kb,boot' > "$LOG"
    local now boot avail c port id restarts clients canon pid name start anon rss thr
    now="$(date +%s)"; boot="$(cut -c1-8 /proc/sys/kernel/random/boot_id)"
    avail="$(awk '/^MemAvailable/{print $2}' /proc/meminfo)"
    for c in cotyaka-display-server:14600 cotyaka-seamless-server:14601; do
        port="${c#*:}"; c="${c%:*}"
        [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ] || continue
        read -r id restarts < <(docker inspect -f '{{.Id}} {{.RestartCount}}' "$c")
        clients="$(ss -tnH state established "( sport = :$port )" | wc -l)"
        canon="$(awk '$1=="anon"{print int($2/1024)}' "/sys/fs/cgroup/system.slice/docker-$id.scope/memory.stat" 2>/dev/null || true)"
        while read -r pid name; do
            # 途中で終了したプロセスは飛ばす
            start="$(sed 's/.*) //' "/proc/$pid/stat" 2>/dev/null | cut -d' ' -f20)" || continue
            read -r anon rss thr < <(awk '/^RssAnon/{a=$2}/^VmRSS/{r=$2}/^Threads/{t=$2}END{print a+0,r+0,t+0}' "/proc/$pid/status" 2>/dev/null) || continue
            [ -n "$start" ] && echo "$now,$c,$clients,$restarts,$name,$pid,$start,$anon,$rss,$thr,$canon,$avail,$boot" >> "$LOG"
        done < <(docker top "$c" -eo pid,comm | awk 'NR>1 && $2 ~ /^(xpra|Xvfb|xfwm4|xfdesktop|xfce4-panel|xfsettingsd|xfce4-session)/{print $1,$2}')
    done
}

report() {
    [ -s "$LOG" ] || { echo "記録がありません: $LOG"; exit 1; }
    python3 -I - "$LOG" <<'P'
import csv, sys, time
WARMUP = 3600        # 起動直後の増加を除く
runs = {}
for r in csv.DictReader(open(sys.argv[1])):
    runs.setdefault((r["container"], r["process"], r["boot"], r["pid"], r["start_ticks"]), []).append(
        (int(r["time"]), int(r["rss_anon_kb"]) / 1024, int(r["clients"])))
print(f"{'container':25}{'process':16}{'start':13}{'hours':>7}{'conn%':>7}{'first':>8}{'last':>8}{'max':>8}{'MiB/day':>9}  判定")
for (c, p, *_), v in sorted(runs.items(), key=lambda x: (x[0][0], x[0][1], x[1][0][0])):
    start = v[0][0]
    w = [x for x in v if x[0] - start >= WARMUP]
    hours = (v[-1][0] - start) / 3600
    if len(w) < 6:
        slope, verdict = None, "記録不足"
    else:
        # 全期間の回帰直線の傾きを見る (接続中と未接続で水準が違うので、短い記録では当てにならない)
        t = [(x[0] - start) / 86400 for x in w]; y = [x[1] for x in w]
        mt, my = sum(t) / len(t), sum(y) / len(y)
        slope = sum((a - mt) * (b - my) for a, b in zip(t, y)) / sum((a - mt) ** 2 for a in t)
        verdict = "24時間未満 (参考値)" if hours < 24 else ("要調査" if slope > 24 else "OK")
    b = w or v
    print(f"{c:25}{p:16}{time.strftime('%m/%d %H:%M', time.localtime(start)):13}{hours:7.1f}"
          f"{100 * sum(x[2] > 0 for x in v) / len(v):7.0f}{b[0][1]:8.1f}{v[-1][1]:8.1f}{max(x[1] for x in v):8.1f}"
          + (f"{slope:9.1f}" if slope is not None else f"{'-':>9}") + f"  {verdict}")
print("\n値は共有分を除いたメモリ (MiB)。目安は 24 MiB/日 (= 1 MiB/時) 以内。")
P
}

case "${1:-}" in
    record)    record ;;
    report)    report ;;
    install)   { crontab -l 2>/dev/null | grep -vF "$TAG" || true; echo "*/10 * * * * /bin/bash '$SELF' record >/dev/null 2>&1 $TAG"; } | crontab -; echo "[INFO] 10 分ごとに記録します: $LOG" ;;
    uninstall) { crontab -l 2>/dev/null | grep -vF "$TAG" || true; } | crontab -; echo "[INFO] 記録を止めました: $LOG" ;;
    *)         sed -n '2,5p' "$SELF"; exit 2 ;;
esac
