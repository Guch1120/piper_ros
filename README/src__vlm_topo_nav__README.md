> このファイルは `src/vlm_topo_nav/` の README です(パッケージのソースは `src/vlm_topo_nav/`)。

# vlm_topo_nav: 場所のつながりで覚えて走る(VLM + SAM3)

nav2 の細かい地図ではなく、「どの場所の先にどの場所があるか」というつながり(トポロジカルな地図)で場所を覚えます。

- **ノード** は地点です。odom 上の位置と、そこで見えた目印を持ちます。
- **エッジ** は地点どうしのつながりです。
- 目印の名前は iPhone の VLM が付け、その位置は SAM3 で測ります。

設計の経緯は `README/handoff/vlm_agent_handoff.md` の「5.5 設計メモ」にあります。

**今あるのは地図作り(map_builder)だけです。** 地図を使って走る部分はまだありません。

## 地図作りの流れ

keyop で Kobuki を走らせながら記録します。

1. **記録するタイミング**
   - 自動: 最後に記録した地点から `node_spacing`(1.0 m)離れたとき。既存のノードから `revisit_radius`(0.6 m)以内なら、新しく作らずにそのノードへつなぐだけにします(同じ場所に戻ってきたとき)。
   - 手動: builder_cli で Enter を押したとき。文章を入れて Enter を押すと、VLM へのヒントになります(例: `lab entrance`)。
2. **停止を待つ。** `/odom` の速度がほぼ 0 の状態が 0.5 秒続くまで撮りません。builder_cli に「停止待ち」と出て、ベルが鳴ります。
3. **VLM がラベルを付ける。** 場所の名前・一文の説明・目印になる物(最大 6 個、英語の名詞)を答えます。人・床・壁などは目印から除きます。
4. **SAM3 で確かめる。** 目印の名前と `floor` を `/object_name_list` に渡し、`/sam3/objects` を 4 フレーム集めます。各目印の 3D 位置(→ odom 上の位置)と、画像に占める床の割合を記録します。見つからなかった名前は `not_found` に残します。
5. **保存する。** ノードを追加して直前のノードとつなぎ、`graph.json` と画像を保存します。builder_cli に「動かして大丈夫です」と出たら、走らせてかまいません。

1 地点の記録には 10〜20 秒かかります(VLM 5 秒前後 + SAM3 数秒)。その間は止めておいてください。

## 起動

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
| `a` + Enter | 距離による自動記録の ON / OFF |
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
{"version": 1, "frame": "odom",
 "nodes": [{"id": 0, "pose": {"x": 0.0, "y": 0.0, "yaw": 0.0}, "trigger": "manual",
            "place": "hallway", "description": "...",
            "landmarks": [{"name": "door", "score": 0.8, "pos_robot": [1.5, 0.0, 0.4],
                           "pos_odom": [1.5, 0.0], "centroid_px": [320, 240], "count": 1}],
            "not_found": ["shelf"], "floor_ratio": 0.49, "image": "images/node_000.jpg",
            "vlm_reply": "..."}],
 "edges": [{"a": 0, "b": 1, "distance": 1.2, "count": 2}]}
```

- `pos_robot` は、SAM3 ブリッジの `world_frame`(アームの `base_link`)を基準にした位置です。
- `pos_odom` は、それを odom 上の位置に直したものです。Kobuki とアームの base_link の位置関係を表す tf がまだ無いため、パラメータ `arm_base_offset`(`[x, y, yaw]`、既定は 0)で与えます。実測して合わせてください。

## 主な設定(`src/vlm_topo_nav/config/map_builder.yaml`)

| パラメータ | 既定 | 意味 |
|---|---|---|
| `node_spacing` | 1.0 | 自動で記録する間隔 [m] |
| `revisit_radius` | 0.6 | 既存ノードにこれより近ければ、新しく作らずにつなぐ [m] |
| `still_linear` / `still_angular` / `still_hold_sec` | 0.02 / 0.05 / 0.5 | 「止まっている」とみなす条件 |
| `max_objects` | 6 | VLM に挙げさせる目印の数の上限 |
| `detect_frames` / `detect_timeout` | 4 / 15.0 | SAM3 の結果を集めるフレーム数と、待つ時間の上限 |
| `detect_min_score` | 0.3 | これより低いスコアの検出は捨てる |
| `arm_base_offset` | `[0, 0, 0]` | Kobuki から見たアームの base_link の位置 |

## 確認済み(2026-11-29、NUC、隔離ドメイン 77)

- 単体テスト 8 本: `cd src/vlm_topo_nav && python3 -m pytest test -q`
- **偽の odom・VLM・SAM3 での通しテスト。** 台本は「停止 → 1.2 m 前進 → 停止 → 1.1 m 後退 → 手動記録」です。
  - 自動で node 0(開始地点)と node 1(1.2 m 先)を作りました。
  - 戻ってきたときは、node 0 への再訪としてつなぎました(エッジ 0–1 の `count` が 2)。
  - 手動記録で node 2 を作りました(ヒント付き)。
  - 目印の odom 上の位置、見つからなかった名前、床の割合、画像は、どれも期待どおりでした。
- **本物の RealSense・iPhone VLM・SAM3 CPU サーバでの手動記録**(odom だけ偽物で停止状態)。
  - 1 地点の記録が最後まで通りました(撮影から保存まで約 7 秒)。
  - ただし深夜で部屋が真っ暗だったため、画像はほぼ黒でした。VLM は「hallway / door」と答えましたが、これは推測です。SAM3 は何も検出しませんでした。**明るい場所でのラベルの質は未確認です。**

## 未実装・今後

- 地図を使って走る部分(グラフ上で経路を決める → 走りながら、URG と SAM3 の floor で細かく動く → 見えた目印で今いるノードを判定する)。`graph.py` には、最短経路(`shortest_path`)と名前による検索(`find_by_name`)まで用意してあります。
- 走行用のアーム姿勢を固定する(ready 姿勢を基準にする)。
- odom のずれの補正。
- vlm_agent から「〇〇へ行く」として呼べるようにする。
- Terminator のレイアウトに、map_builder と builder_cli のペインを追加する。
