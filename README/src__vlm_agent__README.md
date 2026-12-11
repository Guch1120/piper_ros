> このファイルは `src/vlm_agent/`(ROS 2 パッケージ vlm_agent) の README です(元の場所: `src/vlm_agent/README.md`)。

# vlm_agent

iPhone 上の VLM(`Local_LLM_by_using_MobilePhone`)に、カメラ画像を見て「次の 1 動作」を判断させます。
選ばれた動作は、各モジュールが実行します。2 層構成です。

```
 上位層  agent_node ──(画像付き要求)──> iphone_llm ブリッジ ──> iPhone VLM
   │  応答 JSON を検証・上限クランプ → mode に応じて承認 → 実行 → 結果を履歴に積んで次の判断へ
   ▼  /vlm_agent/execute_skill (vlm_agent_interfaces/action/ExecuteSkill)
 下位層  skill_server
   move_hand  手先の相対移動      MoveIt compute_cartesian_path + execute_trajectory(直線補間)
   look       視線を上下左右へ    手先カメラの光学中心まわりに手先を回す(カメラの位置は動かない、直線補間)
   shift      視点を平行移動      向きはそのまま手先を base_link の前後左右上下へ(直線補間)
   gripper    開/閉 + 把持判定    MoveIt move_action(gripper グループ joint7)、/joint_states の開き幅
   home       腕を待機姿勢へ      MoveIt move_action(home_joints)
   detect     物体認識 + 3D 位置  /object_name → /sam3/object_list(SAM3 + YOLOE)、aligned depth + tf
   approach   検出物体へ寄る      最新 detect の 3D 位置へ今の手先の向きのまま直線で(駄目なら MoveIt 計画)
   turn_base  Kobuki のその場回転 /odom を見ながら /commands/velocity
   drive_base Kobuki の直進/後退  /odom を見ながら /commands/velocity
```

VLM は 1 ステップに 1 つ、次の形の JSON を返します。

```json
{"thought": "...", "skill": "move_hand", "args": {"dz": 0.03}}
```

`done` か `fail` が返る、`max_steps` に達する、または `/vlm_agent/stop` を受けると終了します。

## 動作の上限(1 回あたり)

| skill | 引数 | 上限(`limits.*`) |
|---|---|---|
| move_hand | `dx, dy, dz` [m](base_link: x 前、y 左、z 上)、`droll, dpitch, dyaw` [deg](手先自身の軸) | 0.05 m / 15° |
| look | `direction: up \| down \| left \| right`、`degrees` [deg](省略時は上限) | 15°(`limits.hand_rotation_deg`) |
| shift | `direction: forward \| backward \| left \| right \| up \| down`(ロボット基準)、`meters`(省略時は上限) | 0.05 m(`limits.hand_translation_m`) |
| turn_base | `degrees` [deg](左が +)。その場で回転 | 45° |
| drive_base | `meters` [m](後退は −)。直進 | 0.30 m |
| gripper | `command: open \| close` | — |
| home | なし | — |
| detect | `prompt`(英語の物体名) | — |
| approach | `object`(detect 結果の番号 #N、既定 1)、`distance` [m](指先を物体の手前に残す距離、既定 0.05) | 0.15 m(手先の移動は `approach_max_travel` 0.6 m まで) |

### 視点の変え方(手先カメラ)

カメラはグリッパに付いているので、視点を変えるにはまずアーム(`look` で向き、`shift` で位置)を使います。台車は使いません。

- `look`: カメラの位置を保ったまま、視線を上下左右へ回します。
  - アームで回しきれないときは、結果文で VLM を誘導します。左右なら `turn_base` を、上下なら角度を小さくするか `home` を勧めます。
- `shift`: カメラの向きを保ったまま、ロボット基準の前後左右上下へ動かします。
  - アームで届かないときは、結果文で台車での代わり方を伝えます。前後なら `drive_base`、左右なら `turn_base` してから `drive_base` です。上下は台車では代われないので `look` を勧めます。
- `turn_base`: VLM への説明では「look left/right で足りないとき、または部屋の別の方向を探すときに使う」としています。
- `drive_base`: VLM への説明では「腕が届かないとき(move_hand / approach が届かないと返したとき)に使う」としています。
- `drive_base` の前進は、手先カメラの深度画像で前方を確かめます。
  - 車体の前端(`base_front_offset`、Piper の土台から固定棚の前端まで 0.15 m)から、車体の幅(`base_half_width`)と床より上(`obstacle_z_min`)の範囲で一番近い物までの距離を測ります。
  - 障害物の `base_stop_margin`(0.10 m)手前までしか進みません。指定より短く止めたときは結果文にそう書きます。走行中も新しい深度フレームごとに確かめ、近づいたら止まります。
  - 深度・tf が無い、またはカメラが前を向いていない(`obstacle_min_forward_view`)ときは、確かめられないので進みません(home してから)。
  - カメラに写らない低い物(足元)は検知できません。後退は確認しません。
  - `move_hand` の並進が失敗したときの結果文でも、台車で寄る/引くよう誘導します。
- `camera_frame`(既定 `camera_color_optical_frame`)の tf が必要です。

Kobuki は差動二輪で横に動けないため、左右の物体へは `turn_base` で向きを変え、画像を見直してから `drive_base` で近づきます(1 手に 1 動作)。

### 把持まわりの流れ

1. `detect`: 物体ごとに番号・画像上の位置・3D 位置(base_link [m])を返します。
   - 3D 位置は、bbox 中央付近の深度の中央値をカメラ内部パラメータで逆投影し、tf で base_link に変換したものです。
   - 深度・camera_info・tf のどれかが無いときは 2D だけを返し、理由を結果文に付けます。
2. `move_hand`(回転)で手先の向きを決め、`gripper open`。
3. `approach`: 今の手先の向き(link6 の +z = 指の向き)のまま、指先が物体の `distance` 手前に来る位置まで寄ります。
   - 直線で行けなければ MoveIt に経路計画を任せます(向きは保ったまま)。
   - 台車を動かすと detect 結果は無効になります(base_link 基準の位置がずれるため)。もう一度 detect してください。
4. `move_hand` で細かく合わせ、`gripper close`。
   - 閉じた後の指の間隔が `gripper_hold_gap`(6 mm)より広ければ「掴んでいる」と返します。
   - 物を掴んで指が目標に届かず MoveIt がエラーを返した場合も、間隔で判断して成功にします。
5. `move_hand`(dz +)で持ち上げ、もう一度画像で確認。

- 上限を超えた値はクランプし、その旨を VLM への結果文に書いて伝えます。
- 上位層と下位層の両方で同じ値を使ってクランプします。`config/vlm_agent.yaml` の 2 か所は揃えてください。

## モード(`mode`)

| mode | 動作 |
|---|---|
| `dry_run` | 判断して記録するだけで、ロボットは動かしません |
| `confirm`(既定) | 1 動作ごとに承認を待ちます。`operator_cli` で Enter/y なら実行、n なら却下(却下も VLM に伝えます)、s なら停止 |
| `auto` | 判断したら即実行します |

## セットアップ(初回のみ、piper-humble-dev コンテナ内)

`bash setup_all.bash` に含まれています。単体で実行する場合は次のとおりです。

```bash
bash setup/vlm_agent.bash   # Pillow/requests の導入、rosdep、colcon build --packages-up-to vlm_agent
```

画像処理は Pillow だけで、cv2 と torch は使いません。そのため GPU の無い PC(CPU 版イメージ)でも動きます。

iPhone の API キーは、ホストの `~/.config/iphone-local-ai/api-key`(chmod 600)に置きます。
`exec-in-docker-container.bash` が環境変数 `IPHONE_LLM_API_KEY` にしてコンテナへ渡します(値は表示しません)。

## 起動(RUN-DOCKER-CONTAINER.bash の terminator ペイン)

先に次を起動しておきます。

1. Piper と MoveIt
2. カメラ
3. SAM3 サーバと `object_name_bridge`。**入力をこのカメラにする**こと
4. Kobuki(`/odom` と `/commands/velocity`)
5. iPhone アプリでモデル(mmproj 付き GGUF。例: LFM3-VL)をロード

| ペイン(プロファイル) | 実行内容 |
|---|---|
| `cmd_iphone_forward` | **ホスト側**で USB 転送: 127.0.0.1:8080 → iPhone:8080(`docker/scripts/iphone-usb-forward.bash`) |
| `cmd_vlm_agent` | `ros2 launch vlm_agent vlm_agent.launch.py mode:=confirm with_bridge:=true` |
| `cmd_vlm_operator` | `ros2 run vlm_agent operator_cli`: 待機中に 1 行入力するとタスクを送信、承認待ちでは Enter/y で実行・n で却下、`s` でいつでも停止 |

- usbmuxd はホストのサービスなので、USB 転送はホストで行います。コンテナは `network_mode: host` なので、ブリッジは `127.0.0.1:8080` にそのまま届きます(`usb_forward:=false` が既定)。
- 最初は `mode:=dry_run` で、VLM の判断が妥当かをログで確かめることを勧めます。
- ペインを使わずに操作する場合は次のとおりです。

```bash
ros2 topic pub --once /vlm_agent/task std_msgs/msg/String "{data: '机の上のカップをつかんで'}"
ros2 topic pub --once /vlm_agent/stop std_msgs/msg/Empty "{}"
ros2 service call /vlm_agent/approve std_srvs/srv/SetBool "{data: true}"
```

- 下位層だけを直接試すこともできます(上位層と同じ検証・クランプが掛かります)。

```bash
ros2 action send_goal /vlm_agent/execute_skill vlm_agent_interfaces/action/ExecuteSkill \
  "{skill: move_hand, args_json: '{\"dz\": 0.02}'}" --feedback
```

## 状態とログ

- `/vlm_agent/status`(latched JSON): `idle / thinking / waiting_approval / executing`、直前の結果
- `/ros2_ws/logs/vlm_agent/<日時>_ep<N>/`(`latest` が最新を指します)
  - `steps.jsonl`: 各ステップのプロンプト、VLM の生応答、解釈結果、実行結果
  - `step_XX.jpg`: そのステップで VLM に送ったのと同じカメラの画像

## 安全

`turn_base` / `drive_base` は次の場合に必ず速度 0 を送ります。

- 正常終了・失敗・キャンセル・Ctrl-C/SIGTERM の各時点
- `/odom` が 0.5 s 途絶えたとき(即停止)

Kobuki の keyop も `/commands/velocity` に直接出しているので、走行中に keyop で割り込めます。
ただし指令が混ざるので、確実に止めたいときは operator の `s`(または `/vlm_agent/stop`)を使ってください。

## テスト

`vlm_agent/core.py`(プロンプト生成、応答の解釈とクランプ、姿勢計算)は ROS に依存しません。ホストで確認できます。

```bash
cd src/vlm_agent && python3 -m pytest test -q
```

## 未検証(実機で要確認)

- **home_joints**: 既定のすべて 0 の姿勢では、joint2(0〜3.14)と joint3(-2.967〜0)が可動限界の端にあります。
  - この姿勢からは `move_hand` も `look` も直線経路が作れません(MoveIt の FakeSystem で 0% を確認)。
  - 構えの姿勢、たとえば `[0, 0.8, -0.8, 0, 0.5, 0]` では、`look` と `move_hand` が通りました(カメラは 30° 下向き)。
  - 実機で安全を確かめたうえで、構えの姿勢を `home_joints` に設定してください。

- move_hand: Piper 実機での Cartesian 経路と、`hand_speed_scale`(軌道時間を 1/scale 倍に引き伸ばす)の速さ
- gripper: 開閉値 `gripper_open` / `gripper_close`(0.099 / 0.0。joint7 = 指の間隔で、xacro と SRDF "open" の上限が 0.099)と、把持判定のしきい値 `gripper_hold_gap`
- home: `home_joints`(既定は SRDF の "zero")が実機で安全な待機姿勢か
- detect の 3D: カメラの位置姿勢は `piper_macro.xacro` の D435i(`gripper_base` に校正値で取付、eye-in-hand)から来ます。
  robot_state_publisher がこの URDF で動いていれば tf `base_link` → `camera_color_optical_frame` が出ます。
  手先と一緒にカメラも動くので、深度画像の時刻の tf で変換しています(無ければ最新の tf)
- approach: `tcp_offset`(link6 → 指先、既定 0.1358 m)を実機の指先位置に合わせること。机の高さが分かれば `approach_min_z` も設定する
- detect: piper 用 object_name_bridge の入力トピックと、`/sam3/object_list` の実データ
- `robot_description`(VLM に伝えるカメラ位置などの説明): 実機の構成に合わせて書き換えると判断が安定するはず
