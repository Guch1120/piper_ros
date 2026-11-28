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
| turn_base | `degrees` [deg](左が +)。その場で回転 | 45° |
| drive_base | `meters` [m](後退は −)。直進 | 0.30 m |

Kobuki は差動二輪で横に動けないため、左右の物体へは `turn_base` で向きを変え、画像を見直してから `drive_base` で近づきます(1 手に 1 動作)。
| gripper | `command: open \| close` | — |
| detect | `prompt`(英語の物体名) | — |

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

- move_hand: Piper 実機での Cartesian 経路と、`hand_speed_scale`(軌道時間を 1/scale 倍に引き伸ばす)の速さ
- gripper: 開閉値 `gripper_open` / `gripper_close`(FlexBE state と同じ 0.07 / 0.0)
- detect: piper 用 object_name_bridge の入力トピックと、`/sam3/object_list` の実データ
- `robot_description`(VLM に伝えるカメラ位置などの説明): 実機の構成に合わせて書き換えると判断が安定するはず
