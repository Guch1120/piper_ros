# 引き継ぎ: VLM エージェント(vlm_agent)と NUC 用 CPU コンテナ

> 続き(NUC での確認と vlm_topo_nav、2026-11-29): `nuc_vlm_topo_nav_handoff.md` を先に読んでください。

最終更新: 2026-11-28。ブランチは `fix-humble-dev` です。

## 1. 何を作ったか

iPhone 上の VLM(Local_Mobile_LLM)がカメラ画像を見て「次の 1 動作」を選びます。選ばれた動作は、ロボット側のモジュールが実行します。2 層の自律動作です。

```
上位層 (System 2)  agent_node ──画像+履歴──> iphone_llm ブリッジ ──> iPhone VLM
                       │  応答 JSON を検証・上限クランプ → モードに応じて承認 → 実行依頼
                       ▼  /vlm_agent/execute_skill (vlm_agent_interfaces/action/ExecuteSkill)
下位層 (System 1)  skill_server ── MoveIt / SAM3+YOLOE / Kobuki(/commands/velocity, /odom)
操作端末           operator_cli(タスク入力・承認・停止)
```

| パッケージ | 中身 |
|---|---|
| `src/vlm_agent_interfaces` | `ExecuteSkill.action` だけ(goal: `skill`, `args_json` / result: `success`, `message`, `result_json`) |
| `src/vlm_agent` | `agent_node`, `skill_server`, `operator_cli`、`core.py`(ROS 非依存の検証・計算、単体テスト 29 本)、launch・config |
| `src/iphone_llm` | 既存のブリッジ。画像変換を cv2 から Pillow に変更(GPU コンテナの cv2 が numpy 2 と非互換のため) |

詳しい仕様は `README/src__vlm_agent__README.md` を見てください。

### スキル(VLM が選べる基本動作)

| skill | 引数 | 内容 |
|---|---|---|
| `move_hand` | `dx,dy,dz` [m](base_link)、`droll,dpitch,dyaw` [deg](手先軸) | 手先を相対移動。1 回最大 5 cm / 15°。Cartesian 直線補間で、速度 0.2 倍 |
| `gripper` | `command: open\|close` | 開閉(joint7 = 指の間隔、0.099 / 0.0)。`/joint_states` から間隔を返し、close では把持の有無を判定(6 mm 超なら掴んでいる。MoveIt が実行エラーでも間隔で判断) |
| `home` | なし | 腕を `home_joints` へ(既定は SRDF の zero) |
| `detect` | `prompt`(英語) | `/object_name` → `/sam3/object_list`。番号 #N・画像上の位置・3D 位置(base_link、深度画像 + tf)を返す |
| `approach` | `object`(#N)、`distance` [m] | 最新 detect の物体へ、今の手先の向きのまま、指先が distance 手前に来る位置まで寄る。直線で行けなければ MoveGroup で計画 |
| `look` | `direction: up\|down\|left\|right`、`degrees`(既定・最大 15°) | 手先カメラの光学中心まわりに手先を回し、カメラの位置を保ったまま視線だけ変える。回しきれないときは turn_base(左右)などへ誘導する |
| `shift` | `direction: forward\|backward\|left\|right\|up\|down`、`meters`(既定・最大 0.05) | 向きはそのまま手先を平行移動する。届かないときは drive_base(前後)、turn_base+drive_base(左右)、look(上下)へ誘導する |
| `turn_base` | `degrees`(左 +) | Kobuki のその場回転。最大 45°。`/odom` で閉ループ |
| `drive_base` | `meters`(後退 −) | Kobuki の直進。最大 0.30 m。終了・失敗・中断時は必ず速度 0 を送る |
| `done` / `fail` | `reason` | エピソードを終える(fail には下の制限あり) |

- モードは `dry_run` / `confirm`(既定)/ `auto` の 3 つです。
- **fail(諦め)の扱い**: 小さいモデルは早めに諦めがちなので、fail をすぐには受け付けません。
  - `min_steps_before_fail`(既定 5)手より前の fail は、どのモードでも拒否します。「まず look や turn_base で周りを見て」と VLM に返して続けさせます。拒否した fail も 1 手として数えます。
  - confirm モードでは、`confirm_fail: true`(既定)なら fail も operator_cli で承認を求めます。`n` で却下すると「まだ可能なので別の方法を」と返して続行します。
  - 偽の VLM(毎回 fail を返す)で確認済みです: 1〜5 手目は拒否、6 手目で承認待ち → 却下で続行 → 承認で終了。
- 最大ステップ数は 20 です。これは暫定値で、根拠は「把持 1 回に 12〜19 手程度」という見積もりです。実機で調整してください。
- ログは `/ros2_ws/logs/vlm_agent/latest/` に `steps.jsonl` と `step_XX.jpg` として残ります。

## 2. 起動方法

| PC | コマンド(ホストで実行) | コンテナ |
|---|---|---|
| GPU あり | `bash RUN-DOCKER-CONTAINER.bash` | `piper-humble-dev` |
| NUC(GPU なし) | `bash RUN-DOCKER-CONTAINER-NUC.bash` | `piper-humble-dev-cpu`(compose プロジェクト `piper-ros-cpu`) |

- Terminator のレイアウトは、どちらも同じ piper-arm です。CPU 版は GPU 版と別コンテナで共存させています。同じプロジェクトにすると GPU 版コンテナが作り直され、中に入れた MoveIt が消えるためです。
- CPU モードでは、GPU 版 SAM3(`sam3_noros`)のペインは起動しません。HSR/sam3 の CPU 版 gRPC サーバを使ってください。
- NUC で初めて使うときは、次の 2 つを実行します。
  1. ホストで `docker compose -f docker/docker-compose.yml -f docker/docker-compose.cpu.yml build piper-humble-dev`
  2. 起動したら、コンテナ内で `bash setup_all.bash`。vlm_agent だけなら `setup/vlm_agent.bash` で足ります。
- vlm 関係のペインは 3 つあります。
  - `cmd_iphone_forward`: ホスト側の USB 転送。usbmuxd がホストにあるため、ホストで動かします。
  - `cmd_vlm_agent`: `ros2 launch vlm_agent vlm_agent.launch.py mode:=confirm with_bridge:=true` を実行します。
  - `cmd_vlm_operator`: `ros2 run vlm_agent operator_cli` を実行します。
- iPhone の API キーは、ホストの `~/.config/iphone-local-ai/api-key` から、exec 時に環境変数で渡しています。キーの値はコミットにもログにも出さないでください。

### NUC 実機での確認手順(pull 後)

```bash
cd ~/<ワークスペース>/piper_ros
git fetch origin && git switch fix-humble-dev && git pull
docker compose -f docker/docker-compose.yml -f docker/docker-compose.cpu.yml build piper-humble-dev   # 初回のみ
bash RUN-DOCKER-CONTAINER-NUC.bash
# piper の shell ペインで(初回のみ)
bash setup_all.bash      # vlm_agent だけなら: bash setup/vlm_agent.bash
```

1. 最初は `mode:=dry_run` で起動して、VLM の判断だけを見ます。ロボットは動きません。
2. `ros2 run tf2_ros tf2_echo base_link camera_color_optical_frame` で、カメラの tf が出ているか確かめます。
3. operator から `detect` 系のタスクを入れて、3D 位置が妥当な値になるか見ます。
4. `mode:=confirm` に切り替えて、1 手ずつ承認しながら動かします。

### operator_cli の使い方

| 状態 | 入力 | 動作 |
|---|---|---|
| 待機中 | 文章 + Enter | タスクとして送信 |
| 承認待ち | Enter / `y` | 実行 |
| 承認待ち | `n` | 却下(却下したことを VLM に伝える) |
| fail の承認待ち | Enter / `y` / `n` | `y` で諦めを認めて終了、`n` で却下して続けさせる |
| いつでも | `s` | 停止 |

## 3. 確認済みのこと

- 単体テスト 30 本(`cd src/vlm_agent && python3 -m pytest test -q`)。
- 隔離した ROS ドメイン(77、localhost のみ)での通しテスト。VLM・SAM3・odom・深度カメラ・tf・joint_states・MoveIt はすべて偽物を使いました。
  - detect → open → approach → close(把持判定)→ home → done が最後まで通りました。
  - 3D 位置と approach の目標位置は、計算どおりの値になりました。
  - turn_base 30° に対して 29.5°、drive_base −0.1 m に対して 0.098 m で、終了時の速度は 0 でした。
- NUC 版の起動: この PC で CPU 版イメージをビルドしました(torch 2.9.0+cpu)。Terminator が全ペインとも CPU コンテナで立ち上がり、タスク投入からエピソード終了まで通りました(カメラが無いので「画像を受信できません」で終了)。

## 3.5 NUC 実機での確認(2026-11-28、Piper なし・RealSense と iPhone を USB 接続)

### 起動のしかた(ユーザ向け)

```bash
bash RUN-DOCKER-CONTAINER-NUC.bash     # ホストで。Terminator のレイアウト piper-arm-nuc が開く
```

- 使うのは CPU 版の `piper-humble-dev-cpu` コンテナだけです。`cotyaka-*`(robot-core)のコンテナは使わず、触りもしません。cotyaka 側は `unless-stopped` で自動起動し、同じ `ROS_DOMAIN_ID=12` で動いています。
- 普通の `RUN-DOCKER-CONTAINER.bash` も、GPU が無ければ自動で CPU 版になります。ただしレイアウトは GPU 機用の `piper-arm` です。NUC では NUC 版を使ってください。
- `RUN-NUC-DOCKER-CONTAINER.bash`(`feat/cotyaka-robot-bringup` ブランチ、robot-core 方式。rosbag 用)は別物です。このブランチにはありません。

### piper-arm-nuc のペイン(Enter で実行、`q` + Enter でシェルへ)

2 つ目のタブ `vlm_topo_nav` には、地図作りの検証用のシェルが 4 つあります。詳しくは `README/src__vlm_topo_nav__README.md` の「起動」を見てください。

| | 列 1 | 列 2 | 列 3 | 列 4 |
|---|---|---|---|---|
| 1 段目 | RealSense(深度を位置合わせ) | CAN 有効化 | piper シェル | SAM3 CPU ブリッジ |
| 2 段目 | アーム脱力 | FlexBE | Kobuki コア(`kobuki_node_launch.py`) | SAM3+YOLOE CPU サーバ(ホスト) |
| 3 段目 | MoveIt(実機) | piper シェル | Kobuki keyop(`/commands/velocity`) | vlm_agent(confirm) |
| 4 段目 | Piper アクションサーバ | Hokuyo URG(`urg_node2_launch.py`、Ethernet) | iPhone USB 転送(ホスト) | vlm operator |

- Kobuki の 3 ペインは、`oit-kobuki-ws-ros2` コンテナの `bash_dir/run_ros_cmd.sh` で実行します。`q` を押すとそのコンテナのシェルになります。
- `base_footprint → laser` の tf は、今は出していません。Kobuki と Piper を合わせたコチャカの URDF の数値(取付位置)を実測してから入れます。スキャンを地図や nav2 で使うまでは不要です。
- Kobuki 側の `base_footprint → base_link` は、Piper の URDF の根 `base_link` と名前がぶつかります。同じドメインで両方を動かす前に、扱いを決めてください。
- 起動の順番: CAN 有効化 → RealSense → MoveIt → Piper アクションサーバ → SAM3 サーバ(「gRPCサーバー起動」と出るまで十数秒かかる)→ SAM3 ブリッジ → vlm_agent → operator。
- SAM3 サーバ: `docker/scripts/sam3-cpu-server.bash` → `sam3/docker/cpu/run_server.bash` を使います。イメージは `sam3-cpu-server:local`、モデルは `~/.cache/huggingface` です。Terminator を閉じるとサーバも止まります。
- SAM3 ブリッジ: `sam3/grpc_sam3/ros2/sam3_bridge_node.py` を python3 で直接実行します。出力は `/sam3/object_list` と `/sam3/objects`(3D 付きの JSON)で、`detect` はこれを使います。
- iPhone 転送: 127.0.0.1:8080 が既に転送中ならそれを使います。転送中でなければ、自分で `pymobiledevice3 usbmux forward` を張ります。pymobiledevice3 は `~/.local/share/pymobiledevice3-venv` にあります。
- Kobuki シェル: NUC に既にある `oit-kobuki-ws-ros2` コンテナに `docker start` + `exec` で入ります。このコンテナは `~/guch1/kobuki_ws` の compose で作られていて、マウント先も `kobuki_ws` です。piper 側の compose で `up` すると名前が衝突するため、このやり方にしています。
- dry_run にしたいときは、vlm_agent のペインで `q` を押してから `ros2 launch vlm_agent vlm_agent.launch.py mode:=dry_run with_bridge:=true` を実行します。

### NUC で初めて使うとき(この NUC では済み)

1. `git submodule update --init src/piper_sdk src/flexbe_app src/flexbe_behavior_engine src/realsense-ros ROS-TCP-Endpoint`
   - `sam3` は、NUC では HSR/sam3 の `feature/try_cpu` を独自に clone しています。そのため対象から外します。
   - `sam3/sam3_try_cpu/COLCON_IGNORE` を置きます(ベンチマーク用の CMake を colcon が拾わないようにするため)。
2. `docker compose -f docker/docker-compose.yml -f docker/docker-compose.cpu.yml build piper-humble-dev`
3. piper シェルで `bash setup_all.bash` を実行します。対話シェルで実行してください。`docker exec bash -c` のような非対話シェルで実行するときは、先に `source /opt/ros/humble/setup.bash` が必要です。
4. SAM3 サーバのイメージが無ければ、`bash sam3/docker/cpu/run_server.bash build` を実行します。

### 直したこと

- `setup/piper.bash`: rosdep に `--skip-keys mobile_manipulator_description` を追加しました(`kobuki_unity` が依存しているが、rosdep の対象外のため)。
- `piper_websim/package.xml`: rosdep に存在しない `<buildtool_depend>ament_python</buildtool_depend>` を削除しました。
- `setup/vlm_agent.bash`: pip で `grpcio>=1.60` を入れるようにしました。apt 版の 1.30 だと、SAM3 ブリッジの `insecure_channel()` で固まるためです。
- `RUN-DOCKER-CONTAINER.bash`:
  - `terminator -u` にしました。DBus 経由で既存の Terminator に渡されると、レイアウトが開かずにすぐ終了するためです。
  - `TERMINATOR_LAYOUT` で起動するレイアウトを変えられるようにしました。
  - 終了時に `sam3-cpu-server` も止めるようにしました。
- `exec-in-docker-container.bash`: 別の compose で作られた既存のコンテナにも入れるようにしました。
- `iphone-usb-forward.bash`: venv にある pymobiledevice3 も探すようにし、既に転送中ならそれを使うようにしました。

### 結果(隔離ドメイン 77 で確認)

- RealSense: カラー画像が約 24 Hz、位置合わせした深度が約 13 Hz で出ました。`base_link → camera_color_optical_frame` の tf も出ています(robot_state_publisher と、関節をすべて 0 にした joint_state_publisher を使用)。
- vlm_agent の dry_run:
  - iPhone(`lfm3-vl-2b-qad-q4_0`)が RealSense の画像を見て、1 手 4〜6 秒で判断しました。20 手で `max_steps` に達して正常に終了しました。
  - このときカメラは天井を向いていて、VLM は「天井が見えている」と正しく認識していました。ただし選んだ動作は `turn_base` で、`move_hand` の pitch ではありませんでした。
- SAM3+YOLOE(CPU): `/sam3/object_list` が約 2 Hz で出ました。skill_server の `detect` も 3D 位置付きで成功しました。
- 負荷: setup_all を並列ビルドしても、メモリの使用は最大 10 GiB 程度でした。nav2(`kobuki_ws`)をビルドするときは `--executor sequential` を使います。

## 4. 実機で未確認・要調整(`src/vlm_agent/config/vlm_agent.yaml`)

- [ ] `move_hand`: Piper 実機での Cartesian 経路と、`hand_speed_scale` の速さ
- [ ] `gripper`: 開き値 0.099 が実機の全開に合うか、`gripper_hold_gap`(6 mm)のしきい値
- [ ] `home_joints`: すべて 0 は joint2 と joint3 が可動限界の端にあり、ここからは `move_hand` も `look` も動けません(MoveIt の FakeSystem で確認)。構えの姿勢(例: `[0, 0.8, -0.8, 0, 0.5, 0]`)を実機で確かめて設定してください
- [ ] `tcp_offset`: link6 から指先まで。既定は 0.1358 m(指の関節原点)なので、実測で合わせる
- [ ] `approach_min_z`: 机の高さが分かったら、それより少し上に設定する
- [ ] `detect` の 3D 位置
  - カメラは `piper_macro.xacro` の D435i で、`gripper_base` に校正値で取り付けた手先カメラです。robot_state_publisher がこの URDF で動いていれば、tf は出ます。
  - RealSense は `align_depth.enable:=true` で起動してください。
  - 手先カメラなので、物体に近づくと深度の最短距離を切ります。最後は 2D の位置を見ながら `move_hand` で微調整する想定です。
- [ ] `turn_base` / `drive_base`: 実機の Kobuki での停止精度。keyop で割り込めるが、確実に止めたいときは operator の `s` を使う
- [ ] `max_steps`(20)と、VLM の 1 手あたりの所要時間
- [ ] `robot_description`(VLM に渡すロボットの説明文): 実機構成に合わせて書き換えると判断が安定するはず

## 5. 今後の候補

- GraspGen との連携: 保留(実行予定の PC に GPU が無いため)。リポジトリ直下の `graspGen/` は未追跡のままです。
- `feat/cotyaka-robot-bringup` ブランチの `RUN-NUC-DOCKER-CONTAINER.bash`(robot-core 方式)は取り込んでいません。
- 把持の精度を上げる案: approach の後に、近距離用の 2D 追従(画像中心へ寄せる)スキルを足す。

## 5.5 設計メモ: SAM3 と VLM で場所のつながりを覚えて走る(2026-11-29 時点の合意)

**実装状況**: パッケージ名は `vlm_topo_nav` に決まりました。地図作り(`map_builder` と `builder_cli`)まで実装済みです。使い方と確認結果は `README/src__vlm_topo_nav__README.md` にあります。走行部分は未実装です。

nav2 の地図(細かい距離)ではなく、「どの場所の先にどの場所があるか」というつながり(トポロジカルな地図)で覚えて走る案です。人も細かい距離ではなく位置関係で覚えている、という発想です。

### 地図の作り方(人が keyop で走らせながら作る)

- 地図はグラフです。ノードは地点、エッジは地点間のつながりです。
- ノードは odom 座標と「そこで見えた物とその位置」を持ちます。エッジは移動の向きと距離のおおよそを持ちます。
- ノードを作るタイミング:
  - 一定の odom 距離を進むごとに自動で作ります。
  - 人が Enter を押したときにも作ります。
- 1 ノードの中身の作り方:
  - **ラベルは VLM が付けます。** 画像を見て「何が見えるか(冷蔵庫、ドア、机…)」と場所の説明を答えさせます。
  - **SAM3 で位置を確かめます。** VLM が挙げた名前をプロンプトにして検出し、深度から位置と距離を測ります。SAM3 は名前を与えないと正確に検出できないので、この順番です。
  - 走行可能かどうかを見るために、`floor` も検出しておきます。
- 推論するときは止まっている必要があります。人の注意だけに任せず、`/odom` の速度がほぼ 0 のときだけ撮影します。動いている間は「停止待ち」と表示して待ちます(keyop の操作は今まで通り)。
- ArUco マーカーは使いません(貼れない場所があるため)。

### 走り方

- 目的地までの道筋は、グラフの上で大まかに決めます(ノードの列)。
- 細かい移動と走行可能かの判断は、走りながら行います。
  - 前方の障害物は URG(LiDAR、左右を含む前方)で見ます。
  - 床の領域は SAM3 の `floor` で見ます。
  - 速度は 30〜50 cm/s を想定しています。
- 今いるノードの判定は、odom の予測と、見えている物(SAM3 で検出した物と保存した物の一致)を合わせて行います。
- **走行中は視点を振りません。** 走行用の姿勢を 1 つ決めて、アームを固定します。前方の床が 1〜2 m 先まで見える姿勢にします。ready 姿勢(カメラ 30° 下向き、`[0, 0.8, -0.8, 0, 0.5, 0]`)を基準に調整します。走行中にアームを振ると、揺れやぶつかる危険があるうえ、推論待ちで止まる時間が増えるためです。

### 未決定

- (決定)パッケージ名は `vlm_topo_nav` です。
- (決定)保存形式は `graph.json` で、ノードごとに画像のパスも持たせます。
- odom がずれたときの補正方法。見えた物の一致でどこまで直すか。
- vlm_agent とのつなぎ方。たとえば「〇〇へ行く」スキルとして呼ぶ形。

## 6. 関連リポジトリでの作業

- `oit_kobuki_ws`(`main`、7b6a87c): 非常停止で Kobuki の電源が切れたことを検出したら、速度指令を 0 にする変更です。
  - kobuki_keyop は `/events/robot_state` の OFFLINE を受けると、指令を 0 にして publish します。
  - kobuki_node は Offline のときに `setBaseControl(0, 0)` を呼びます。
  - 実機確認はユーザーが行います。

## 7. 作業上の注意

- ROS ノードの手元テストは、`ROS_DOMAIN_ID=77 ROS_LOCALHOST_ONLY=1` で隔離して行ってください。
- 非対話の bash でバックグラウンド起動すると、SIGINT が無視されます。`pkill -f` を使うときは、`[s]kill_server` のように自分自身にマッチしない書き方にしてください。
- コンテナでビルドすると、root 所有の `__pycache__` が残ります。消すときはコンテナ内で削除してください。
