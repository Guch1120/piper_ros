#!/usr/bin/env bash
# Terminator の「vlm_topo_nav」タブの各ペイン用: 使い方を表示してから、ただのシェルを開く。
# Enter 待ちで起動するペインとは違い、コマンドは自分で打つ (検証段階のため)。
#   kind: map_builder | builder_cli  -> piper のコンテナのシェル
#         rosbag | signal            -> ホストのシェル (リポジトリのルート)
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$PROJECT_DIR" || exit 1
B='\033[1;36m' R='\033[0m'
case "${1:-}" in
    map_builder)
        printf "${B}== vlm_topo_nav 地図作り (piper コンテナ) ==${R}\n"
        echo "  ros2 launch vlm_topo_nav map_builder.launch.py map_name:=<名前>"
        echo "    iPhone ブリッジも要るとき (vlm_agent を起動していない): with_bridge:=true を足す"
        echo "    自動記録なし: auto_capture:=false / 続きから: resume:=true (Kobuki 再起動前のみ)"
        echo "  地図: maps/vlm_topo_nav/<名前>/  説明: README/src__vlm_topo_nav__README.md"
        exec bash ./docker/scripts/exec-in-docker-container.bash piper-humble-dev ;;
    builder_cli)
        printf "${B}== vlm_topo_nav 操作端末 (piper コンテナ) ==${R}\n"
        echo "  ros2 run vlm_topo_nav builder_cli"
        echo "    Enter = 記録 / 文章+Enter = ヒント付きで記録 / a+Enter = 自動記録 ON/OFF"
        echo "    赤い帯 = 止めておく / 緑の帯 = 動かしてよい (Kobuki の LED も同じ色)"
        exec bash ./docker/scripts/exec-in-docker-container.bash piper-humble-dev ;;
    rosbag)
        printf "${B}== 検証用 rosbag (ホスト) ==${R}\n"
        echo "  bash docker/scripts/record-topo-bag.bash <名前> --note \"状況のメモ\""
        echo "    深度も取る: --depth / Kobuki の生データを取らない: --no-kobuki"
        echo "    Ctrl-C で終了 -> bags/topo/<日時>_<名前>/"
        exec bash -i ;;
    signal)
        printf "${B}== Kobuki の LED・ブザーで状態を知らせる (ホスト) ==${R}\n"
        echo "  bash docker/scripts/kobuki-signal.bash        (ブザーなし: --no-sound)"
        echo "    LED1 赤点滅+ブザー = 止めて / 赤 = 止めたまま / 緑 = 動かしてよい"
        exec bash -i ;;
    *)
        echo "usage: $0 map_builder|builder_cli|rosbag|signal"; exec bash -i ;;
esac
