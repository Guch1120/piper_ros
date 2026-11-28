# vlm_agent

iPhone 上の VLM(`Local_LLM_by_using_MobilePhone`)に、カメラ画像を見て「次の 1 動作」を判断させます。
選ばれた動作は、各モジュールが実行します。2 層構成です。

```
 上位層  agent_node ──(画像付き要求)──> iphone_llm ブリッジ ──> iPhone VLM
   │  応答 JSON を検証・上限クランプ → mode に応じて承認 → 実行 → 結果を履歴に積んで次の判断へ
   ▼  /vlm_agent/execute_skill (vlm_agent_interfaces/action/ExecuteSkill)
 下位層  skill_server
   move_hand  手先の相対移動      MoveIt compute_cartesian_path + execute_trajectory(直線補間)
   gripper    開/閉               MoveIt move_action(gripper グループ joint7)
   detect     物体認識            /object_name → /sam3/object_list(SAM3 + YOLOE)
   move_base  Kobuki の相対移動   /odom を見ながら /commands/velocity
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
| move_base | `turn` [deg](左が +)を先に実行し、次に `forward` [m](後退は −) | 45° / 0.30 m |
| gripper | `command: open \| close` | — |
| detect | `prompt`(英語の物体名) | — |

- 上限を超えた値はクランプし、その旨を VLM への結果文に書いて伝えます。
- 上位層と下位層の両方で同じ値を使ってクランプします。`config/vlm_agent.yaml` の 2 か所は揃えてください。

## モード(`mode`)

| mode | 動作 |
|---|---|
| `dry_run` | 判断して記録するだけで、ロボットは動かしません |
| `confirm`(既定) | 1 動作ごとに承認を待ちます。`confirm_cli` で Enter/y なら実行、n なら却下(却下も VLM に伝えます)、s なら停止 |
| `auto` | 判断したら即実行します |

## 起動(piper-humble-dev コンテナ内、ROS_DOMAIN_ID=12)

先に次を起動しておきます。

1. Piper と MoveIt(`ros2 launch cotyaka_bringup piper_core.launch.py` 等)
2. カメラ
3. SAM3 サーバと `object_name_bridge`。**入力をこのカメラにする**こと
4. Kobuki(oit_kobuki_ws の robot_core。`/odom` と `/commands/velocity`)
5. iPhone アプリでモデル(mmproj 付き GGUF。例: LFM3-VL)をロード

```bash
colcon build --packages-select vlm_agent_interfaces vlm_agent iphone_llm
source install/setup.bash

# 端末1: 上位層 + 下位層 (+ iphone_llm ブリッジ)
ros2 launch vlm_agent vlm_agent.launch.py mode:=confirm with_bridge:=true \
  image_topic:=/camera/camera/color/image_raw
# 端末2: 承認用 (confirm モード)
ros2 run vlm_agent confirm_cli
# 端末3: タスクを与える / 止める
ros2 topic pub --once /vlm_agent/task std_msgs/msg/String "{data: '机の上のカップをつかんで'}"
ros2 topic pub --once /vlm_agent/stop std_msgs/msg/Empty "{}"
```

- 最初は `mode:=dry_run` で、VLM の判断が妥当かをログで確かめることを勧めます。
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

`move_base` は次の場合に必ず速度 0 を送ります。

- 正常終了・失敗・キャンセル・Ctrl-C/SIGTERM の各時点
- `/odom` が 0.5 s 途絶えたとき(即停止)

Kobuki の keyop も `/commands/velocity` に直接出しています。**同時に操作しないでください**。

## テスト

`vlm_agent/core.py`(プロンプト生成、応答の解釈とクランプ、姿勢計算)は ROS に依存しません。ホストで確認できます。

```bash
cd src/vlm_agent && python3 -m pytest test -q
```

## 未検証(実機で要確認)

- move_hand: Piper 実機での Cartesian 経路と、`hand_speed_scale`(軌道時間を 1/scale 倍に引き伸ばす)の速さ
- gripper: 開閉値 `gripper_open` / `gripper_close`(FlexBE state と同じ 0.07 / 0.0)
- detect: piper 用 object_name_bridge の入力トピックと、`/sam3/object_list` の実データ
- `robot_description`(VLM に伝えるカメラ位置などの説明): 実機の構成に合わせて書き換えると判断が安定するはず
