> このファイルは `src/vlm_topo_nav/` の README です(パッケージのソースは `src/vlm_topo_nav/`)。

# vlm_topo_nav: 場所のつながりで覚えて走る(VLM + SAM3)

nav2 の細かい地図ではなく、「どの場所の先にどの場所があるか」というつながり(トポロジカルな地図)で場所を覚えます。

- **ノード** は地点です。odom 上の位置と、そこで見えた目印を持ちます。
- **エッジ** は地点どうしのつながりです。
- 目印の名前は iPhone の VLM が付け、その位置は SAM3 で測ります。

設計の経緯は `README/handoff/vlm_agent_handoff.md` の「5.5 設計メモ」にあります。

**今あるのは、地図作り(map_builder)と、サブゴールを順に走る巡回走行(patrol)です。** 巡回走行は odom だけで走る最初の版で、自己位置の推定はまだありません(「巡回走行」の節)。

## 地図作りの流れ

keyop で Kobuki を走らせながら記録します。

1. **記録するタイミング**
   - 自動: 最後に記録した地点から `node_spacing`(既定 2.0 m)離れたとき、**曲がり角**(`node_yaw_deg`: 45° 以上旋回して 0.3 m 以上移動)、または **LiDAR の空間構造変化**(開口部の増減や前・左右の空きの急変)。既存のノードから `revisit_radius`(0.6 m)以内かつ**向きも近い**(`revisit_yaw_deg`: 60° 以内)なら、新しく作らずにそのノードへつなぐだけにします(逆向きに往復したときは別視点のノードとして記録します)。
   - 手動: builder_cli で Enter を押したとき。文章を入れて Enter を押すと、VLM へのヒントになります(例: `lab entrance`)。直前の記録を取り消したいときは `u` + Enter。
2. **停止を待つ。** `/odom` の速度がほぼ 0 の状態が 0.5 秒続くまで撮りません。builder_cli に「停止待ち」と出て、ベルが鳴ります。
3. **LiDAR の形を取る。** 止まった時点の URG(`/scan`)から、方向ごとの空き(前・左・右・後はロボット幅 0.4 m の帯で一番近い点まで、左前・右前は扇形)、開口部(2 m 以上抜けていて幅 0.6 m 以上の所: 廊下の分かれ道・開いたドアなど)、2° ごとに間引いた距離を記録します。
4. **VLM がラベルを付ける。** 場所の名前・一文の説明・目印になる物(最大 6 個、英語の名詞)・表示の文字(`signs`: 案内板・部屋の札などの文字をそのまま。読めなければ空)を答えます。人・床・壁などは目印から除きます。
5. **SAM3 で確かめる。** 目印の名前と `floor` を `/object_name_list` に渡し、`/sam3/objects` を 4 フレーム集めます。各目印の 3D 位置(→ odom 上の位置)と、画像に占める床の割合を記録します。見つからなかった名前は `not_found` に残します。
6. **保存する。** ノードを追加して直前のノードとつなぎ、`graph.json` と画像を保存します。builder_cli に「動かして大丈夫です」と出たら、走らせてかまいません。

**既存のノードに戻ってきたとき**(`revisit_observe`、既定で有効)

- `revisit_radius` 以内に来ると、builder_cli に「停止してください (node N の目印を見直します)」と出ます(LED とブザーも記録時と同じ)。
- 止まると、LiDAR の形を取り、そのノードの目印を SAM3 で探し直します(VLM は使わないので数秒)。目印ごとの「見えた回数 `seen` / 見えなかった回数 `missed`」を数え、ノードの `visits` に残します。自己位置推定で「当てになる目印」を選ぶためのものです。
- 止まらずに `revisit_radius + revisit_leave_margin`(1.0 m)より離れれば、見直しは飛ばします(つなぐだけ)。
- SAM3 から結果が来なかったときは、「見えなかった」とは数えません。

1 地点の記録には 10〜20 秒かかります(VLM 5 秒前後 + SAM3 数秒)。その間は止めておいてください。

## 起動

### NUC の Terminator(`RUN-DOCKER-CONTAINER-NUC.bash`)

ウィンドウ上部のタブ **`vlm_topo_nav`** に、ただのシェルが 4 つあります。各ペインの冒頭に使い方を表示しています。Enter を押して起動を待つ形式ではなく、コマンドは自分で打ちます。タブは Ctrl+PageDown / Ctrl+PageUp で切り替えられます。

| 位置 | 場所 | 打つコマンド |
|---|---|---|
| 上段左 | piper コンテナ | `ros2 launch vlm_topo_nav map_builder.launch.py map_name:=<名前>` |
| 上段中 | piper コンテナ | `ros2 run vlm_topo_nav builder_cli` |
| 上段右 | Kobuki コンテナ | keyop(1 つ目のタブと同じ。Enter で起動) |
| 左下 | ホスト | `bash docker/scripts/record-topo-bag.bash <名前> --note "状況のメモ"` |
| 右下 | ホスト | `bash docker/scripts/kobuki-signal.bash` |

Kobuki コア・URG・RealSense・SAM3・iPhone 転送は、1 つ目のタブのペインで起動します。

- **keyop は、どちらか一方のタブでだけ起動してください。** keyop は速度指令を出し続けるので、2 つ起動すると、操作していない方が出す 0 の指令とぶつかります。
- キー入力は、フォーカスのあるペインにしか届きません。keyop と builder_cli は隣どうしに置いてあるので、Alt+←/→ でフォーカスを移してください(クリックでも移せます)。

### 止めるタイミングの知らせ方(NUC にスピーカが無いため)

| 状態 | builder_cli | Kobuki 本体(`kobuki-signal.bash`) |
|---|---|---|
| 止めてほしい(`waiting_stop`) | 赤い帯「停止してください」 | LED1 が赤く点滅、ブザー(ERROR 音)を 1 回 |
| 止めたまま(VLM・SAM3 の処理中) | 赤い帯 | LED1 が赤 |
| 動かしてよい(`saved` / `revisit`) | 緑の帯「動かして大丈夫です」 | LED1 が緑、ブザー(CLEANINGEND 音) |
| エラー | 黄色の帯の後に緑の帯 | LED1 が橙から緑、ブザー(BUTTON 音) |

- ブザーは Kobuki 本体のものなので、NUC にスピーカが無くても鳴ります。鳴らしたくないときは `--no-sound` を付けます。
- `kobuki_ros_interfaces` は Kobuki のコンテナ(`oit-kobuki-ws-ros2`)にしか無いため、LED を点けるスクリプト(`src/vlm_topo_nav/tools/kobuki_signal.py`)はそのコンテナの中で動かします。

### 検証用の rosbag(`docker/scripts/record-topo-bag.bash`)

自己位置推定を、あとで再生して試すために取ります。保存先は `bags/topo/<日時>_<名前>/` で、git の対象外です。中身は次のとおりです。

- `main/`: piper のコンテナで記録します。odom、Kobuki の IMU(`/sensors/imu_data`)、車輪の joint_states、速度指令、`/diagnostics`(モータ電流など)、URG(`/scan`)、カラー画像(JPEG)、tf、アームの joint_states、地図作りの状態、VLM の要求と応答、SAM3 の結果。
- `kobuki/`: Kobuki のコンテナで記録します。`/sensors/core`(エンコーダの生値・モータ電流)、バンパ・車輪の浮き・段差などのイベント、LED とブザーの指令です。piper のコンテナには Kobuki のメッセージ型が無いため、別に取っています。
- `meta.txt`: 日時、git のコミット、`--note` のメモ、記録したトピック、終了時の `ros2 bag info`。

補足です。

- 終了すると、ファイルの所有者を自分に直します(コンテナは root で書くため)。
- 大きさの目安は 1 分あたり 200〜300 MB です(ほとんどがカラー画像)。`--depth` を付けると深度も取ります。
- `kobuki_node` は `use_imu_heading: false` なので、odom の向きは車輪だけから計算されます。ジャイロ(`/sensors/imu_data`)と比べれば、横滑りや回転不足が分かります。
- 取りたい状況の例: 同じ廊下の往復、人が通り過ぎる・ロボットの前で立ち止まる、目印の物を動かす、床の材質が変わる所、急な旋回。

### 手で起動する場合

前提として、次のものが動いている必要があります(NUC の piper-arm-nuc レイアウトのペインで起動できます)。

- Kobuki コア(`/odom`)と keyop
- RealSense(`align_depth.enable:=true`)
- iPhone の USB 転送
- SAM3 CPU サーバとブリッジ(`world_frame:=base_link`、`use_3d:=true`)
- アームの tf(`base_link → camera_color_optical_frame`)

```bash
# piper のシェルペインで
ros2 launch vlm_topo_nav map_builder.launch.py with_bridge:=true map_name:=lab3f
# もう 1 つのシェルペインで(操作用)
ros2 run vlm_topo_nav builder_cli
```

- `with_bridge:=true` は iPhone ブリッジも一緒に起動します。vlm_agent を `with_bridge:=true` で動かしているときは、ブリッジは 1 つで足りるので `false` にしてください。
- 地図は `/ros2_ws/maps/vlm_topo_nav/<map_name>/` に保存されます(ホスト側では `~/guch1/piper_ros/maps/…`、git の対象外です)。`map_name` を省略すると日時になります。
- 記録のたびに保存しているので、途中で Ctrl-C しても失われません。
- `resume:=true` を付けると、同じ `map_name` の続きから記録します。ただし odom の原点が前回と同じとき(Kobuki を再起動していないとき)だけ使ってください。

### builder_cli の操作

| 入力 | 動作 |
|---|---|
| Enter | いまの場所を記録(止まってから撮影) |
| 文章 + Enter | ヒント付きで記録 |
| `a` + Enter | 自動記録(距離・旋回・構造変化)の ON / OFF |
| `u` + Enter | 最後に記録したノードを取り消し(undo) |
| Ctrl-C | 終了 |

## トピック

| トピック | 型 | 内容 |
|---|---|---|
| `/vlm_topo_nav/capture` | `std_msgs/String` | 手動で記録する(中身はヒント。空でよい) |
| `/vlm_topo_nav/auto` | `std_msgs/Bool` | 自動記録の有効 / 無効 |
| `/vlm_topo_nav/status` | `std_msgs/String`(JSON、latched) | 状態: `ready` / `waiting_stop` / `labeling` / `detecting` / `saved` / `revisit` / `error` |
| `/vlm_topo_nav/graph` | `std_msgs/String`(JSON、latched) | 地図全体 |
| `/vlm_topo_nav/markers` | `visualization_msgs/MarkerArray`(latched) | RViz 用の表示(固定フレームは `odom`)。地点は緑の球(今いる地点は黄)、つながりは水色の線、目印は青い箱と名前 |

## 地図ファイル(`graph.json`)

```json
{"version": 2, "frame": "odom",
 "nodes": [{"id": 0, "pose": {"x": 0.0, "y": 0.0, "yaw": 0.0}, "trigger": "manual",
            "place": "hallway", "description": "...",
            "landmarks": [{"name": "door", "score": 0.8, "pos_robot": [1.5, 0.0, 0.4],
                           "pos_odom": [1.5, 0.0], "centroid_px": [320, 240], "count": 1,
                           "seen": 2, "missed": 0}],
            "not_found": ["shelf"], "floor_ratio": 0.49, "image": "images/node_000.jpg",
            "vlm_reply": "...", "signs": ["B101"],
            "scan": {"free": {"front": 6.0, "left": 4.0, "right": 1.0, "back": null,
                              "front_left": 1.2, "front_right": 1.2},
                     "openings": [{"bearing_deg": 90.0, "span_deg": 60.0, "width_m": 2.1, "depth_m": 4.0}],
                     "ranges": {"angle_min_deg": -120.0, "step_deg": 2.0, "range_max": 30.0,
                                "values": [1.15, 1.13, "..."]}},
            "visits": [{"stamp": 1795900000.0, "pose": [0.1, 0.0, 0.0], "seen": ["door"],
                        "missed": ["shelf"], "scan": {"free": {}, "openings": []}}]}],
 "edges": [{"a": 0, "b": 1, "distance": 1.2, "count": 2}]}
```

- version 1 の地図もそのまま読めます(増えた項目は空・既定値になります)。
- `scan.free` の `null` は、その方向が LiDAR の視野の外(URG は前方 240° なので後ろは `null`)という意味です。
- `pos_robot` は、SAM3 ブリッジの `world_frame`(アームの `base_link`)を基準にした位置です。
- `pos_odom` は、それを odom 上の位置に直したものです。Kobuki とアームの base_link の位置関係を表す tf がまだ無いため、パラメータ `arm_base_offset`(`[x, y, yaw]`、既定は 0)で与えます。実測して合わせてください。

## 主な設定(`src/vlm_topo_nav/config/map_builder.yaml`)

各種しきい値・除外語・LiDAR フィルタ・画像ゲートはすべて [map_builder.yaml](file:///home/guch1/ssd_yamaguchi/piper_ros/src/vlm_topo_nav/config/map_builder.yaml) にまとめてあります(Python コードを直接編集せず、この YAML または `config:=/path/to/custom.yaml` で変更できます)。

| パラメータ | 既定 | 意味 |
|---|---|---|
| `node_spacing` | 2.0 | 自動で記録する最大間隔 [m] |
| `node_yaw_deg` / `min_yaw_move_dist` | 45.0 / 0.3 | 曲がり角で自動記録する旋回角 [deg] と最小移動距離 [m] |
| `structure_trigger` / `min_structure_move_dist` / `structure_hold_sec` | true / 1.0 / 1.0 | LiDAR の空間構造変化で自動記録するか / 最小移動距離 [m] / 変化の持続時間 [s](横切る人への誤反応防止) |
| `revisit_radius` / `revisit_yaw_deg` | 0.6 / 60.0 | 既存ノードへの再訪とみなす距離 [m] と向きの許容差 [deg] |
| `still_linear` / `still_angular` / `still_hold_sec` | 0.02 / 0.05 / 0.5 | 「止まっている」とみなす条件 |
| `max_objects` / `max_signs` / `ignore_objects` | 6 / 5 / リスト | VLM に挙げさせる目印・表示文字の上限と、SAM3 に渡さない除外語(人・背景など) |
| `detect_frames` / `detect_timeout` / `detect_wait_confirmed` | 4 / 15.0 / true | SAM3 の結果を集めるフレーム数 / 上限時間 / SAM3 確定済み(`confirmed`)を待って優先するか |
| `detect_min_score` | 0.3 | これより低いスコアの検出は捨てる |
| `floor_prompts` | `[floor, pavement]` | 床割合を測る SAM3 プロンプト(屋内/屋外両対応) |
| `dynamic_gate_enable` / `dynamic_gate_prompts` / `dynamic_gate_max_ratio` / `dynamic_gate_max_dist` | true / `[person]` / 0.12 / 2.5 | SAM3/YOLOE 画像ゲート: 待機(走行)中に人・移動物を監視し、画像面積が大きい or 3D 距離が近ければ LiDAR 構造変化トリガを棄却 |
| `arm_base_offset` | `[0, 0, 0]` | Kobuki から見たアームの base_link の位置 |
| `scan_topic` / `scan_yaw_offset` | `/scan` / 0.0 | URG のトピックと、取り付けの向き [rad](逆向きなら 3.1416) |
| `scan_min_valid_range` / `scan_ignore_sectors` | 0.25 / `[0, 0]` | 機体の支柱や非常停止カバーなど自己遮蔽を除外する最小距離 [m] と固定角度マスク |
| `scan_open_depth` / `scan_open_min_width` / `scan_open_max_gap` | 2.0 / 0.6 / 2 | 開口部とみなす奥行き・幅 [m] と許容する欠損点数 |
| `revisit_observe` / `revisit_leave_margin` | true / 0.4 | 再訪したときに止まって目印を見直すか / 止まらずに離れたとみなす余裕 [m] |

### LiDAR の自己遮蔽(非常停止ボタンのカバー・支柱など)の調整方法

ロボットのフレーム・支柱・非常停止ボタンのカバーなどが URG(`/scan`)に映り込むと、`LiDAR: F.. L.. R..` の左右の空きが常に 0.1〜0.4 m 程度に潰れ、開口部や構造変化の判定が狂います。ハードウェア構成を変えたときは、[config/map_builder.yaml](file:///home/guch1/ssd_yamaguchi/piper_ros/src/vlm_topo_nav/config/map_builder.yaml) の次の 2 つを調整してください。

1. **近距離を一括で除外する(`scan_min_valid_range`)**
   - 既定は `0.25` m。この距離未満の反射は機体自身とみなして無視します。
   - 機体部品が 0.1〜0.2 m 付近に映る場合はこれだけで解消します。
2. **特定の角度だけマスクする(`scan_ignore_sectors`)**
   - 0.3〜0.5 m 付近の部品(非常停止カバーやアーム支柱など)を `scan_min_valid_range` で切ると、本来の近い壁も見えなくなってしまいます。特定の角度だけ映り込む場合は、`[開始角, 終了角, ...]`(ロボット基準 [deg]、前が 0°、左が +、右が -)で指定します。
   - 例: 右側 `-95°〜-70°` と左側 `+90°〜+100°` を無視したい場合:
     ```yaml
     scan_ignore_sectors: [-95.0, -70.0, 90.0, 100.0]
     ```
   - 確認方法: 広い場所で 1 回記録し、builder_cli に出る `LiDAR: F.. L.. R..` が実際の空き距離と合っているかを見ます(あるいは `graph.json` の `scan.ranges` で常に小さく出ている角度を確認します)。
   - 開口部の途中で 1〜2 点がマスクされても、`scan_open_max_gap`(既定 `2`)により開口部は分裂しません。

※ 起動時の引数で別 YAML を渡すこともできます(`config:=/path/to/custom.yaml`)。また、人の集団などによる LiDAR の誤検知は、待機中に SAM3 で `person` 等を監視する**画像ゲート(`dynamic_gate_enable: true`)**と持続判定(`structure_hold_sec: 1.0`)で自動抑制されます。さらに厳しく抑えたい場合は `dynamic_gate_prompts: [person, cart, bicycle]` に増やすか、`structure_trigger: false` にしてください。

## 確認済み(2026-11-29、NUC、隔離ドメイン 77)

- 単体テスト 8 本: `cd src/vlm_topo_nav && python3 -m pytest test -q`
- rosbag スクリプトと Kobuki の信号(隔離ドメイン 77): 記録の開始と停止、`main/` と `kobuki/` への分け方、所有者の修正、一時フォルダの片付けを確認しました。`waiting_stop` で LED1 の赤と消灯が交互に出て、ERROR 音が 1 回鳴ることも確認しました(指令を `kobuki/` に記録して確認。Kobuki の実機は未接続)。
- **偽の odom・VLM・SAM3 での通しテスト。** 台本は「停止 → 1.2 m 前進 → 停止 → 1.1 m 後退 → 手動記録」です。
  - 自動で node 0(開始地点)と node 1(1.2 m 先)を作りました。
  - 戻ってきたときは、node 0 への再訪としてつなぎました(エッジ 0–1 の `count` が 2)。
  - 手動記録で node 2 を作りました(ヒント付き)。
  - 目印の odom 上の位置、見つからなかった名前、床の割合、画像は、どれも期待どおりでした。
- **本物の RealSense・iPhone VLM・SAM3 CPU サーバでの手動記録**(odom だけ偽物で停止状態)。
  - 1 地点の記録が最後まで通りました(撮影から保存まで約 7 秒)。
  - ただし深夜で部屋が真っ暗だったため、画像はほぼ黒でした。VLM は「hallway / door」と答えましたが、これは推測です。SAM3 は何も検出しませんでした。**明るい場所でのラベルの質は未確認です。**

## 確認済み(2026-11-29、GPU 機、隔離ドメイン 77、記録項目の追加分)

- 単体テスト 13 本(LiDAR の特徴、表示の文字、再訪の数え方、version 1 の地図の読み込み)。
- 偽の odom・URG(左右 1 m の廊下、途中まで左に開口部)・VLM・SAM3 での通しテスト。台本は「手動記録 → 1.2 m 前進して停止 → 0.1 m まで戻って停止 → 止まらずに 2.6 m まで進んで停止」です。
  - 各ノードに LiDAR の特徴が入りました(廊下: 左右 1.0 m、開口部のある所: 左 4.0 m と左 90° の開口部)。
  - 表示の文字(`B101 ロボット研究室`)が保存され、`find_by_name` で引けました。
  - 戻ってきた node 0 では、止まった後に目印を探し直し、途中でどかした shelf を `missed` と数えました(door は seen 2、shelf は seen 1 / missed 1)。
  - 止まらずに通過した node 2 は、見直しを飛ばしてつなぐだけにしました。
- builder_cli が入力の終わり(EOF)で異常終了していたのを直しました(終了の順番)。

**NUC で次に確かめること**(実物の URG・RealSense・iPhone)

- `/scan` の向き: builder_cli の `LiDAR: F.. L.. R..` が実際の前・左・右の空きと合っているか。逆なら `scan_yaw_offset: 3.1416`。
- 表示の文字: 案内板や部屋の札が写る場所で、VLM が文字を読めるか(読めないときに作り話をしないか)。
- 再訪の見直し: 止まって見直す手間が、地図作りの邪魔にならないか(邪魔なら `revisit_observe: false`)。

## 人力 odom で地図を作る(Kobuki を使わない。台車で運ぶ)

Kobuki のバッテリが無いときの地図作りです。カメラ・iPhone・SAM3 は起動したまま、台車に乗せて運び、**人が測った距離と回転を入力して姿勢を積み上げます**(`handodom.py`)。

```bash
# piper のペインで (/odom は使わない)
ros2 launch vlm_topo_nav map_builder.launch.py odom_mode:=manual map_name:=lab3f
# 続きから作るとき: 同じ map_name で resume:=true を付ける (最後のノードの姿勢から始める)
ros2 launch vlm_topo_nav map_builder.launch.py odom_mode:=manual resume:=true map_name:=lab3f
# 操作用のペインで
ros2 run vlm_topo_nav builder_cli
```

builder_cli の入力(操作は書いた順に適用する。残りの文章は VLM へのヒント):

| 入力 | 動作 |
|---|---|
| `d 5` | 前へ 5 m 進んだ。**その地点で記録する**(後ろへは負の値) |
| `t 90` | 左へ 90° 回った(右は `t -90`)。回っただけなので記録しない。次の `d` でその向きに進む |
| `t 90 d 5 入口` | 左へ 90° 回ってから 5 m 進み、ヒント「入口」付きで記録 |
| (空の Enter) | 今の位置でそのまま記録(最初のノードなど) |

- 最初のノードは (0, 0, 向き 0) です。向きは「最初に台車が向いていた方向」が x 軸になります。
- 記録の間隔は人が決めます(5 m おき)。自動記録・「止まるまで待つ」・再訪の自動判定は、このモードでは無効です。同じ場所に戻ったときも新しいノードになります(つなぎ直しは未実装)。
- 記録中(VLM と SAM3 の処理中。10〜20 秒)は台車を動かさないでください。builder_cli の赤い帯が出ている間です。入力も、この間は無視されます。
- **入力した距離を取り消す操作はまだありません。** 間違えたら、`graph.json` を直すか、その地点から作り直してください。
- 距離の誤差は、そのままノードの位置の誤差になります。誤差は積み上がるので、遠いノードほど地図の絶対位置はあてになりません(つながりと目印は、それでも使えます)。
- **この地図で patrol を走らせるとき**: Kobuki の odom は電源を入れた位置が原点です。最初のノード(または `go` の出発点に一番近いノード)で、地図を作ったときと同じ向きに置いてから Kobuki を起動してください。odom と地図の座標が合わないと、`max_start_dist` で止まります。
- `l 45` は左へ 45°、`r 45` は右へ 45° です(`t 45` / `t -45` と同じ)。`t` の符号を間違えやすいので、こちらを使ってください。
- 距離 `d` を入れずに記録して、前のノードと同じ位置になったときは、builder_cli に黄色の帯「前のノードと同じ位置です」が出ます。
- 各ノードに、前のノードから入力した動きを `hand_ops`(`[["t", 度], ["d", m]]`)として保存します。

### 入力を間違えた地図の直し方(事後)

`maptools.py` で、ノードごとの動きを指定し直して、全ノードの姿勢とつながりの距離を作り直します。**元の地図は `graph.json.orig` に残り、何度でもやり直せます**(毎回、元から作り直します)。

```bash
python3 -m vlm_topo_nav.maptools show maps/vlm_topo_nav/lab3f          # ノードごとの動き (回転° 距離m) を表示
python3 -m vlm_topo_nav.maptools fix  maps/vlm_topo_nav/lab3f 修正.json  # 適用
```

`修正.json`: `{"edits": {"1": {"d": 5}, "7": {"t": -45}, "15": {"t": -45}}}`。ノード k の動きは「ノード k-1 から、回転(`t`、左 +)してから進む(`d`)」で、書いたキーだけを置き換えます。後ろのノードは、新しい向き・位置で全部ずれます。

- `maps/` は、コンテナ(root)が作るので、ホストの自分では書けないことがあります。その場合は、`piper-ros-humble-dev:cpu` の使い捨てコンテナに `maps/` と `src/vlm_topo_nav` をマウントして実行し、終わったら `chown` してください。
- 目印の `pos_odom` は、`pos_robot` があれば、新しいノードの姿勢から作り直します。

### SAM3 を使わずに作った地図の事後処理

SAM3 サーバを起動せずに作ると、`description` に `(SAM3: no result ...)` と入り、目印が空になります(VLM が挙げた名前は `not_found` に残る)。保存済みの画像にかけ直して追記できます(`reannotate.py`)。

```bash
# SAM3 サーバ (静止画なので MODE=sam3)。終わったら docker stop sam3-cpu-server
MODE=sam3 bash sam3/docker/cpu/run_server.bash
# 別の端末で、サーバのイメージの中でクライアントを動かす
docker run --rm --network host --user $(id -u):$(id -g) -e HOME=/tmp --entrypoint python3 \
  -v $PWD/maps:/maps -v $PWD/src/vlm_topo_nav:/pkg:ro -v $PWD/sam3/grpc_sam3:/grpc:ro -w /pkg \
  sam3-cpu-server:local -m vlm_topo_nav.reannotate /maps/vlm_topo_nav/lab3f --grpc-dir /grpc
```

- 探す名前: ノードの `not_found` と既存の目印(最大 9 個 + `floor`)。見つかった物は目印になり、見つからなかった物は `not_found` に残る。床の割合も入る。元の地図は `graph.json.pre_sam3`。
- **画像だけなので、深度が無く、目印の 3D 位置(`pos_robot` / `pos_odom`)は入りません**(名前・スコア・画像上の重心だけ)。ノードの照合(見えた / 見えなかった)には足ります。1 枚約 2 秒(CPU)。

- 確認: 偽の VLM・カメラ・SAM3 で、`d 0` → `t 90 d 5 entrance` → `t -90` → `d 5` を入れて、ノード (0,0)・(0,5)・(5,5) とつながり(距離 5.0)ができること、`/odom` が無くても動くことを確認した。`resume` の続き、実機は未確認。

## 巡回走行(patrol)

地図のノードをサブゴールとして、順に走ります。サブゴールは、ノード番号か、場所・目印の名前で指定します。

### 起動

```bash
# 地図作り(map_builder)は止めておく(どちらも /object_name_list を使うため)
ros2 launch vlm_topo_nav patrol.launch.py map_name:=lab3f scan_yaw_offset:=0.0 speed:=0.5
# 別のペインで(操作用)
ros2 run vlm_topo_nav patrol_cli
```

- 前提は、kobuki_node(`/odom`)、URG(`/scan`)、keyop(割り込み用)です。目印の確認もするなら、RealSense と SAM3 のサーバ・ブリッジも要ります。
- `map_name` を省略すると、`/ros2_ws/maps/vlm_topo_nav/` の下で一番新しい地図を使います。
- Terminator の `vlm_topo_nav` タブでは、map_builder のペインで `patrol` を、builder_cli のペインで `patrol_cli` を、それぞれ起動してください。
- **地図を取った Kobuki の電源を切らないでください。** 再起動すると odom の原点が変わり、地図の座標とずれます。今の位置から一番近いノードが 2 m(`max_start_dist`)より遠いと、走り出さずに理由を表示します。

### patrol_cli のコマンド

| 入力 | 動作 |
|---|---|
| `list [文字]` | ノードの一覧(場所・目印の名前に「文字」を含むものだけ) |
| `go 3 10 22` / `go kitchen door` | サブゴールを順に走る |
| `loop on` / `loop off` | 最後まで行ったら、また最初のサブゴールへ向かう(巡回) |
| `speed 0.3` | 走る速さ [m/s]。走行中でも変えられる(上限 `max_speed_limit` 0.7)。`ros2 param set /vlm_topo_patrol speed 0.3` でも同じ |
| `pause` / `resume` | 一時停止 / 今の位置から経路を引き直して再開 |
| `stop` | 中止 |

### 走り方(3 つの層)

| 層 | 内容 |
|---|---|
| 経路 | サブゴールをつなぐノード列を、グラフの最短経路で作る。今の位置が最初のノードと次のノードの間なら、最初のノードは省く |
| 局所の動き | 次のノードの odom 座標へ向かう。向きが 0.5 rad 以上ずれていればその場で回る。サブゴール以外のノードは 0.4 m 以内(横に通り過ぎたときも)で次へ進み、サブゴールは 0.25 m 以内で止まる。加速は 0.5 m/s² まで緩やかに、減速は即時 |
| 安全 | URG で、前方の幅 0.5 m(`half_width` 0.25 × 2)の帯を見る。URG から 0.45 m(`stop_dist`)以内に物があれば止まり、その手前 1.0 m(`slow_dist`)の間は減速する。前方が空いて 1 秒たつと自動で走り出す。60 秒ふさがったままなら一時停止にする |

**この安全の層は自己位置を使いません。** odom がずれても、障害物の手前では止まります。

### keyop による割り込み

- kobuki_keyop は、速度が 0 でないあいだだけ `/commands/velocity` に指令を出し、スペースで 0 を 1 回出します。patrol は、自分が出していない指令がこのトピックに流れたことを検出して、**すぐ一時停止します**(止める指令を 1 回出し、そのあとは何も出しません)。
- そのあとは keyop で自由に動かせます。**再開は `resume`** です。keyop で動かした後でも、今の位置から残りのサブゴールを引き直します。
- 走行中の止め方は、keyop のスペースか、`pause` / `stop` です。patrol が止まったり落ちたりしても、Kobuki は 0.6 秒指令が来なければ止まります(`cmd_vel_timeout_sec`)。

### 目印のログ(`<地図のフォルダ>/patrol_<日時>.jsonl`)

各ノードに着くたびに、記録してあった目印が見えたかを残します。

- サブゴール: 止まって、SAM3 のフレームを 4 つ集めて確かめます(`stopped`)。
- ほかのノード: 走りながら、近づく間に来たフレームで確かめます(`passive`)。フレームが少ないので、弱い証拠です。
- 記録の中身: `seen`(見えた)、`not_seen`(フレームはあったが見えなかった)、`unknown`(フレームが無かった)、`deltas`(見えた位置 − 記録した位置。odom のずれの目安)、`arrival_error`(ノードまでの誤差 [m])、`pose`。ほかに、`paused`・`blocked`・`unblocked`・`loop_again` なども残ります。
- 地図(`graph.json`)は書き換えません。
- `check_landmarks` で `off` / `stopped` / `stopped+passive` を選べます。

### URG の取り付けの向き(走行直前に確かめること)

- `scan_yaw_offset`: 前向きなら `0.0`、後ろ向きなら `3.1416`。builder_cli の `LiDAR: F.. L.. R..` が実際の前・左・右と合っているかで確かめられます。
- **後ろ向きに付けていると、前方に死角ができます。** URG の視野は 240〜270° なので、後ろ向きだと前方 ±45〜60° が見えません。その場合 patrol は「進行方向が URG の視野に入っていません」と表示して走りません。承知のうえで走るなら `require_scan_coverage:=false` にできますが、前方の障害物では止まらなくなります(keyop のスペースで止める人が要ります)。

### 確認済み(2026-12-12、GPU 機、隔離ドメイン 77、偽の Kobuki・URG・SAM3)

- 単体テスト 22 本(`cd src/vlm_topo_nav && python3 -m pytest test -q`)。
- 11 ノードの L 字の地図で `go 3 10` を走らせ、次のことを確認しました。
  - 経路が作られ、サブゴール 3 で止まって目印を確かめる。
  - 目印の位置のずれ(模擬した 0.1, 0.06 m)がログに出る。
  - `speed 0.3` が走行中に効く。
  - keyop の指令で一時停止し、`resume` で残りの経路を引き直して続ける。
  - 前方 0.45 m の障害物で止まり、取り除くと自動で走り出す。
  - サブゴール 10 で完了する。
- `loop on; go 2 4` で、折り返して 2 周し、`stop` で止まって動かなくなる。
- **実機(Kobuki・URG)では、まだ走らせていません。**

### 限界(odom だけで走る最初の版)

- **長い距離では odom のずれが溜まります。** 今の版は、次のノードの odom 座標へ向かうだけで、位置を補正しません。まず、出発点から数十 m の範囲で、`arrival_error` と `deltas` のログを見てください。数百 m を走るには、自己位置の推定が要ります。
- **Kobuki の向きは、車輪だけから計算されています**(`kobuki_node_params.yaml` の `use_imu_heading: false`)。ジャイロを使う `true` にすると向きのずれが減るはずですが、地図取りと走行で同じ設定にする必要があります(再起動すると地図も取り直し)。
- 直線でノードをつなぐだけなので、角では少し内側を通ります(通過判定 0.4 m)。
- 障害物は止まって待つだけで、避けません。

### ノードの推定と、床による針路の補正(2026-12-12 追加。どちらも今は記録だけ)

- **ノードの推定**(`localizer.py`、ROS 非依存): 「今どのノードか」の確率を、離散ベイズで持つ。
  - 事前確率: odom からの距離のガウス。走った距離が長いほど広がる(1 m あたり 0.1 m)。
  - 観測: 目印の見えた / 見えなかった(地図の seen / missed から、目印ごとの見える確率を決める)。止まって確かめたときは、LiDAR の形(前後左右の空きと開口部)も観測に足す。人が立っても全体が 0 にならないよう、方向ごとに下限を置き、全体を弱める(`scan_weight`)。
  - 観測の重みは走るほど薄める(5 m で 1/e)。確信できたとき、目印の位置のずれ(deltas)の中央値から odom の補正量の案を出す。
  - 結果は `patrol_*.jsonl` の `node_reached` の `localize`(推定ノード、確率、2 位、確信 / 見失い、補正量の案、belief 上位 5 件)に出る。**走り方も odom も変えない。**
- **撮影時刻の姿勢**: SAM3 の結果は 0.5 秒ほど遅れる。`/sam3/object_list` の `header.stamp`(撮影時刻)で、odom の姿勢(5 秒分を保持)を補間して引く。目印の deltas もこの姿勢で測る。取れなければ、届いた時刻の姿勢で代用。
- **床による針路の補正**(`floorguide.py`): `/sam/mask` と `/sam3/objects` の `floor` の id から床の領域を取り、画像の下から列ごとに床が続く高さを測って、「進める方向」と「正面に先まで床が続く割合(`ahead`)」を出す。
  - `floor_steer: log`(既定)は `patrol_*.jsonl` の `floor` に、方向・幅・補正量・実際の指令 `w_cmd` を 1 秒ごとに残すだけ。`apply` で角速度に足す(上限 `floor_max_w` 0.15 rad/s)。`off` で無効。
  - カメラの向き(光学軸がロボットの前から何 rad 回っているか)は、`floor_camera_yaw_auto: true`(既定)で、tf(`base_link` → `camera_color_optical_frame`、`joint_states` から `robot_state_publisher` が作る)を毎回引いて出す。`arm_base_offset` の yaw(Kobuki から見たアームの向き)も足す。tf が引けない・光学軸が真上か真下を向いているときは、固定値 `floor_camera_yaw`(既定 0)を使う。ログの `floor` に `camera_yaw_deg` が出る。
  - 床は走行中ずっと SAM3 のプロンプトに入る。
- 確認: 単体テスト 41 本。偽の odom(滑り 20%)・URG・SAM3(マスク・カメラ情報つき)・30° 左を向いたカメラの tf で 3 ノードの経路を最後まで走り、`localize` と `floor` が jsonl に出ることを確認した。実機は未実行。

### 経路上の位置の推定(`RouteFilter`、屋外の似た景色向け。2026-12-12)

ノード単位の推定(上の `Localizer`)は、屋外で目印が似通う地図では**誤って確信します**。`lab3f`(19 ノード、`building` が 7 ノード、`steps` が 6 ノード)で、記録済みの目印を取りこぼしつき(25%)で観測する模擬をした結果です。実体が odom より短くしか進まない(滑り)としました。

| 実体が odom の何% 進むか | 正解率(旧 → 新) | 誤って確信(旧 → 新) |
|---|---|---|
| 100% | 98% → 90% | 2% → 0% |
| 95% | 55% → 71% | 35% → 10% |
| 90% | 32% → 86% | 56% → 2% |
| 85% | 21% → 75% | 66% → 9% |
| 80% | 14% → 76% | 61% → 6% |

厳しい条件(取りこぼし 50%、滑りが区間ごとに変わる、誤検出 10%)でも、正解率は 54% まで下がるだけで、誤って確信するのは 9% 以下でした。

- **旧の問題**: odom の絶対位置の事前確率が強く、観測が弱いと odom に引っ張られる。観測の重みを走るたびに薄めるので、「どこに何があるか」の並びの情報を捨てる。
- **新(`localizer.RouteFilter`)**: 経路(ノード列)の上の連続位置 s と、滑りの率 r(実際に進んだ距離 / odom の進み)を、同時に推定するグリッドフィルタ。
  - odom の絶対位置は使わず、進んだ距離(相対)だけを使う。観測は薄めずに積み上げる。
  - 多くのノードにある名前(`building` など)は、区別する力が弱いので、重みを小さくする(`name_weights`、IDF)。
  - 位置が割れている・広がっているときは `confident: false` を返す。**確信できないときは補正にも「見失い」の判断にも使わない。**
- patrol の `node_reached` の `localize` に、`node` / `prob` / `s` / `spread` / `rate` / `confident` / `ambiguous` / `second` を記録する。走り方は変えない。passive(走りながら)は「見えた」だけを証拠にする。
- 観察し直し(recover)は、**確信できていて、かつ期待のノードと違うときだけ**起こす(旧は、見失いでも起こした)。
- 限界: 模擬は、地図を作ったときと同じ目印を観測するので、実機より楽です。実機では、同じ場所でも SAM3 の検出が変わります。

### 見失ったときの観察し直し(`recover: on`、既定)

サブゴールで止まって目印を確かめた結果、推定が「見失い」(最有力の確率が 0.3 未満)か、期待のノードと違うノードのとき、止まったまま観察し直します。走りながらの確認(passive)では起こしません(証拠が弱いため)。

1. 期待のノードと、推定で確率の高い上位 4 ノードの目印(最大 12 個)を SAM3 のプロンプトにして、今の向きで 4 フレーム集める。
2. その場で回って(`recover_angles_deg`: +60° → −60° → +120°、0.5 rad/s、前進はしない)、向きごとに同じことをする。ログは `recover_start` / `recover_look` / `recover_done`。
3. 見えた名前を全部まとめ、見えなかった名前と合わせて推定し直す(最初の確認の観測は捨てる。LiDAR の形は最初の向きのものだけ使う)。
4. 結果:
   - 期待のノードに確信できた → そのまま続ける。
   - 別のノードに確信できた(位置が地図とずれている) → 一時停止して理由を出す。確認して `resume`。
   - 決められない・SAM3 の結果が来ない・60 秒かかった → 一時停止。`resume` か `stop`。
- **まだ無いもの**: 地図全体から探し直す、最後に確信できた地点へ戻る、人に聞く(`resume` に頼る形)。odom の補正の適用。
- 確認: 偽のセンサーで、node 2 の目印が正面では見えず、回ると見える状況にして、見失い → 回転 → 再確認 → 続行まで通した。実機は未実行。回転中の安全(横・後ろの障害物)は URG の前方の帯だけでは見ていないので、狭い場所では `recover: off` にする。

## 未実装・今後

- 巡回走行の自己位置の推定(見えた目印や LiDAR の形で、今いるノードを判定して odom のずれを補正する)。SAM3 の floor で走行可能な領域を見ることも未実装です。
- 走行用のアーム姿勢を固定する(ready 姿勢を基準にする)。
- odom のずれの補正。
- vlm_agent から「〇〇へ行く」として呼べるようにする。
