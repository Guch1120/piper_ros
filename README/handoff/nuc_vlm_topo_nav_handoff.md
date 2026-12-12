# 引き継ぎ: NUC での動作確認と vlm_topo_nav(2026-11-28〜29)

AI エージェント向けの引き継ぎです。NUC(GPU なし)での確認と、そこから始めた `vlm_topo_nav`(場所のつながりで覚えて走る)の作業をまとめます。

- 経緯の全文: `2026-11-29-081747-piperiphoneusbrealsene2026-1.txt`(このフォルダ。Claude Code のチャット履歴をそのまま書き出したもの)
- vlm_agent 本体の引き継ぎ: `vlm_agent_handoff.md`(3.5 節に NUC での確認、5.5 節に vlm_topo_nav の設計メモ)
- vlm_topo_nav の使い方: `README/src__vlm_topo_nav__README.md`

## 0. 次にやること(ユーザーが NUC を実機のある場所へ移した後)

1. **明るい場所で地図作りを試す。** keyop で走らせながら map_builder で記録します。同時に rosbag を `--note` 付きで取ります。
   - 深夜の暗い部屋でしか試していないため、VLM が付けるラベルの質は未確認です(暗い画像に「hallway / door」と当て推量で答えた)。
   - 確かめること:
     - ラベルの質
     - SAM3 で目印が見つかる率
     - 1 地点の記録にかかる時間
     - Kobuki の LED とブザーが実際に点く・鳴るか
     - keyop と builder_cli を行き来する手間
2. **自己位置推定を作る。** 取った rosbag を再生して、記録データの上で作ります(下の 3 節)。
3. **走行部分を作る。** 安全の層 → 局所の動きの層 → 経路の層の順です。

ユーザーの要望で保留しているもの・提案中のものです。

- builder_cli に矢印キーの操作(keyop の代わり)を持たせる案は**作りません**(2026-11-29 ユーザー判断: 機能を複合し過ぎると後で面倒になるので、keyop と builder_cli のペインを行き来する)。
- 自己位置推定は、rosbag を取った後に、その再生データの上で作ります。
- `arm_base_offset`(Kobuki から見たアームの base_link の位置)の実測。今は 0 です。base_footprint → base_link の tf も、ユーザーの判断で後回しにしています。
- `home_joints` の構え姿勢(`vlm_agent_handoff.md` の 4 節)。

## 0.5 追記(2026-12-12): 巡回走行(patrol)を作った

ユーザーが、取りそこねた rosbag を待たずに、実機で地図取りと走行をぶっつけで試すことにしたため、サブゴールを順に走る `patrol` を実装しました。使い方・限界・確認済みの内容は `README/src__vlm_topo_nav__README.md` の「巡回走行」にあります。

- 走り方は、経路(最短経路)・局所の動き(次のノードの odom 座標へ)・安全(URG の前方)の 3 層で、**自己位置の推定は入れていません**(odom だけ)。
- ユーザーの条件: 速さは 0.5 m/s 前後で、走行中に変えられる。keyop で割り込める。各ノードで目印が見えたかをログに残す。URG の前方停止距離は URG から 0.45 m。
- **URG の取り付けの向きは未確認です**(前向きか後ろ向き。ユーザーが走行直前に報告する)。`scan_yaw_offset` を合わせてください。後ろ向きだと前方に死角ができ、patrol は走りません(`require_scan_coverage:=false` で解除できるが、前方では止まらなくなる)。
- 地図は数百 m〜1 km の範囲を予定しています。odom だけでは長距離でずれるので、最初は出発点から数十 m の範囲で試し、ログ(`patrol_*.jsonl` の `arrival_error` と `deltas`)でずれを見てください。
- 実機では未実行です。偽の Kobuki・URG・SAM3 の通しテストだけ済んでいます。
- 次: 実機の結果を見て、自己位置の推定(3 節の方針)を作る。

## 0.6 現状まとめ(2026-12-12 時点)と、ユーザーとのやり取りで分かったこと

### できていること
- 地図作り(map_builder / builder_cli / rosbag / signal)。実機は未実行(暗い部屋での手動記録のみ確認)。
- 巡回走行(patrol / patrol_cli、コミット 9ea1237)。偽の Kobuki・URG・SAM3 で通しテスト済み。実機は未実行。

### まだ無いこと(重要)
- **自己位置推定・ノード照合・見失ったときの回復は未実装です。** 3 節の設計(離散ベイズ、目印の並びの照合、観察し直す→全体探索→戻る→人に聞く)は、合意しただけで、コードにはありません。patrol は odom だけでノード座標へ向かい、着いたノードで目印が見えたかを**ログに残すだけ**です(位置も走り方も変えません)。
- 滑りで odom ほど進まないのは普通なので、数百 m の範囲では照合が要ります。ユーザーも照合を期待していました。
- SAM3 の床(floor)を使った走行の補助(進路の補正、床でない領域の検出)も未実装です。SAM3 は CPU で約 2 Hz、遅れ 0.5 秒前後なので、直接の速度指令ではなく補助に使う想定です。
- nav2 は使っていません(大域はグラフの最短経路、局所は odom、安全は URG の前方の帯)。

### 実機の前に決めること・確かめること
- URG の取り付けの向き(前 / 後ろ)をユーザーが走行直前に報告する。後ろ向きだと前方に死角ができ、patrol は走らない。
- 地図を取った Kobuki は再起動しない(odom の原点が変わる)。
- 地図の範囲は数百 m〜1 km。最初は数十 m の範囲で `arrival_error` と `deltas`(`patrol_*.jsonl`)を見る。

### ユーザーの疑問と答え(次の AI 向け)
- 2 つ目の Terminator タブは手動起動(ヒント表示だけ。keyop のみ Enter で起動)。
- URG は 1 つ目のタブの URG ペインが起動する。launch は起動しない(`/scan` が無ければ patrol は走らない)。
- `go 3 10 22` は 3 つのサブゴール(順に通る)。`list` の 60 件は表示の上限だけで、ノード数の上限ではない(直す予定)。
- 地図の名前は `map_name:=<名前>`(省略で日時)。巡回でも同じ名前で選ぶ(省略で最新)。

### 次の一手(ユーザーに提案済み、返事待ち)
1. patrol に最小限の照合と回復を入れる(見えた目印で今いるノードを推定 → odom との差を補正 → 見失ったら止まって視点を振る → 最後に確信のあった場所へ戻る → 人に聞く)。滑りを模擬した偽センサーでテスト。
2. `patrol_cli list` の表示上限を外す。
3. 実機のログが取れたら、照合のしきい値を決める。

## 1. このセッションでしたこと(コミット)

| コミット | 内容 |
|---|---|
| `3e27420` 以前 | NUC で動かすための修正、NUC 用のレイアウト `piper-arm-nuc`、視点移動のスキル look / shift(詳しくは `vlm_agent_handoff.md` の 3.5 節) |
| `f199e7c`〜`bfe6e78` | リポジトリ内の Markdown を `README/` に集めた(`<元のディレクトリを __ でつないだ名前>`、1 行目に元の場所)。AI 向けの資料は `README/handoff/` に分けた。サブモジュールの案内 `README/submodule__*.md` を追加 |
| `e571e82` | vlm_agent の fail の扱い。`min_steps_before_fail`(5)より前の fail は拒否して続行させる。confirm モードでは fail も承認を求める(`confirm_fail`)。偽の VLM で確認済み |
| `071e53a` | サブモジュールの案内の下半分を `README/tools/update_submodule_guides.py` で作り直せるようにした(サブモジュールのブランチを変えたら実行する)。vlm_topo_nav の設計メモ |
| `cd2e347` | `src/vlm_topo_nav`(地図作り: `map_builder`、`builder_cli`) |
| `50c05bd` | 検証用 rosbag(`docker/scripts/record-topo-bag.bash`)。止めるタイミングを Kobuki の LED とブザー(`docker/scripts/kobuki-signal.bash`)と、builder_cli の色付きの帯で知らせる。Terminator に 2 つ目のタブ `vlm_topo_nav` |
| `94df8eb` | `vlm_topo_nav` タブに keyop を追加(builder_cli の隣)。rosbag の対象に D435i の IMU |

## 2. vlm_topo_nav の今の状態

- **地図**: ノード(odom 上の姿勢、VLM による場所の名前と説明、目印 = VLM の名前 + SAM3 の位置、見つからなかった名前、床の割合、画像)と、エッジ(距離と、通った回数)。`graph.json` に保存します。
- **記録のタイミング**
  - 自動: 1 m ごと。既存ノードの 0.6 m 以内に来たら、新しく作らずにつなぐだけにします。
  - 手動: builder_cli で Enter。
  - どちらも `/odom` で止まっていることを確かめてから撮ります。
- **SAM3**: CPU 版ブリッジ(`sam3/grpc_sam3/ros2/sam3_bridge_node.py`)の `/object_name_list` にプロンプトを渡し、`/sam3/objects`(JSON、3D 位置入り)を 4 フレーム集めます。
- **VLM**: iphone_llm ブリッジ経由です。ブリッジは 1 つで足ります。vlm_agent を `with_bridge:=true` で動かしているときは、map_builder 側は `false` にします。
- `graph.py` には、最短経路(`shortest_path`)と名前による検索(`find_by_name`)まで用意してあります。走行部分はまだありません。
- テスト:
  - 単体テスト 8 本(`cd src/vlm_topo_nav && python3 -m pytest test -q`)
  - 偽の odom・VLM・SAM3 での通しテスト
  - 本物の RealSense・iPhone・SAM3 での手動記録(1 地点で約 7 秒。ただし暗い部屋)

## 3. 合意した設計方針(自己位置の頑健さ)

ユーザーと詰めた結論です。経緯はチャット履歴の後半にあります。

- **問題の所在**: 細かい位置が外れても、衝突は安全の層で防げます。問題は経路の層で、今いるノードの推定がずれると、経由するノードが次々にずれていきます。
- **想定している意地悪な状況**
  - 車輪が滑って、斜めに進む・指令ほど進まない・回り足りない
  - 人が近づいて止まる(2D の URG では障害物と区別がつかない)
  - 文字が無い、または読めない
  - 似た景色との取り違え
  - 目印が動く
- **方針**: 外さないことは目指さず、「外しても危なくない」「外したことに気づける」「気づいたら戻れる」の 3 つを目指します。
  - **3 層構造**
    - 安全(URG で止まる)と局所の動き(廊下に沿う、分かれ道で曲がる)は、自己位置を使いません。
    - 経路の層だけが、判断点でノードの推定を使います。
  - **ノードの推定**: グラフ上の離散ベイズフィルタ(AMCL のような考え方)です。odom で確率を先へ動かし、観測で重み付けします。1 枚の画像で決めず、目印の並び順で照合します。
  - **気づく**
    - odom と Kobuki のジャイロの食い違い
    - 速度指令と odom の食い違い
    - odom では進んでいるのに URG が変わらない
    - 期待した分かれ道が、odom で予想した距離の 1.5 倍進んでも現れない
    - 推定の確信度が低い
  - **戻る(ユーザーが 1〜4 をすべて採用)**
    1. 止まって観測し直す(その場で回転、アームで見回す)
    2. 地図全体から探し直す
    3. 最後に確信できた地点まで引き返す
    4. 人に聞く(候補の地点を画像付きで示して選んでもらう)
  - **記録しておく項目**(2026-11-29 に GPU 機で実装済み。偽データでの確認まで。NUC の実機では未確認)
    - 各ノードでの LiDAR の形の特徴(前・左・右・後の空き、開口部、間引いた距離): `scanfeat.py`
    - 目印ごとの、見えた回数と見えなかった回数: 再訪して止まったときに SAM3 で探し直す(`revisit_observe`)
    - VLM に表示の文字(`"signs"`)も答えさせる
    - 詳細と、NUC で次に確かめることは `README/src__vlm_topo_nav__README.md` の「確認済み(GPU 機)」の節
- **走行中はアームを固定します**(視点を振らない)。前方の床が 1〜2 m 先まで見える姿勢にし、ready 姿勢を基準に調整します。
- ArUco マーカーは使いません(貼れない場所があるため)。nav2 は使わない方針です。

## 4. センサについて確かめた事実

- **Kobuki の `/sensors/core`**
  - `current`: 左右のモータ電流の**測った値**(10 mA 単位)。
  - `left_pwm` / `right_pwm`: かけた電圧の %(こちらが指令側)。
  - エンコーダの生値も入っています。
  - これらは `kobuki_ros_interfaces` の型なので、rosbag の `kobuki/` 側で記録しています。
- **Kobuki の IMU**: ジャイロだけで、加速度はありません。
  - `/sensors/imu_data` は yaw と角速度 z。
  - `/sensors/imu_data_raw` は 3 軸ジャイロの生の値。
  - `kobuki_node` の設定は `use_imu_heading: false` なので、odom の向きは車輪だけから計算されます。odom とジャイロを比べれば滑りが見えます。
- **D435i の IMU**(加速度 + ジャイロ): RealSense を `enable_accel:=true enable_gyro:=true unite_imu_method:=2` で起動すると `/camera/camera/imu` が出ます。RealSense のペインのコマンドは変えていません。
- **Kobuki の LED とブザー**: `/commands/led1`(`Led`: 0 消灯 / 1 緑 / 2 橙 / 3 赤)、`/commands/sound`(`Sound`: 3 BUTTON / 4 ERROR / 6 CLEANINGEND など)。NUC にはスピーカが無いので、Kobuki 本体のブザーを使います。

## 5. 作業上の注意(この環境でハマったこと)

- **cotyaka-\* のコンテナには触らないでください**(robot-core。restart policy が `unless-stopped`)。
- **テストは隔離したドメインで行います**: `ROS_DOMAIN_ID=77 ROS_LOCALHOST_ONLY=1`(本番は 12)。`docker exec -e ROS_DOMAIN_ID -e ROS_LOCALHOST_ONLY` で渡します。
- **`ros2 run` をシェルの `kill` で止めると、子の python が残ることがあります。** 終わったら `docker exec <コンテナ> pgrep -af <名前>` で確かめ、PID を指定して止めてください。
- **`pkill -f` を `bash -c '...'` の中で使うと、その bash 自身にも一致します**(終了コード 144)。`docker exec <コンテナ> pkill ...` と直接呼んでください。
- **bash は、前面で実行中のコマンドが終わるまで trap を遅らせます。** シグナルで止めたいスクリプトでは、子を裏で動かして `wait` で待ちます(`kobuki-signal.bash` で対応済み)。
- **バックグラウンドのジョブは SIGINT を無視します。** テストで Ctrl-C の代わりに SIGINT を送るときは、`setsid` で起動してから、スクリプト本体の PID に送ります(setsid 自身の PID ではありません)。
- **コンテナは root で書くので、作ったファイルはホストで root 所有になります。** rosbag スクリプトは終了時に `chown` します。`maps/` と `bags/` は git の対象外です。
- **`piper_description` の `display_xacro.launch.py` は、RViz とスライダーの GUI を画面に出します。** tf だけ欲しいときは、`robot_state_publisher`(xacro を渡す)と `joint_state_publisher`(GUI なし)を個別に起動してください。
- **NUC の sam3 は `feature/try_cpu`(`3a9ce51`)で、親リポジトリの固定コミット(`d1c0ae6`)とは違います。** `git submodule update` は実行しないでください。`sam3` のポインタ変更と `core.8706` は、意図的にコミットしていません。
- **Terminator**
  - `-u` を付けて起動します。
  - レイアウトの `last_active_term` は、実在する端末の uuid である必要があります。
  - 画面の撮影は、PIL の `ImageGrab.grab(xdisplay=':0')` で行います。
  - タブの切り替えは、ctypes と libXtst でキー(Ctrl+PageDown / PageUp)を送ります。xdotool は入っていません。
- **API キー**(`~/.config/iphone-local-ai/api-key`)は、値を表示・記録しないでください。書き出したチャット履歴にキーが含まれていないことは確認済みです。
