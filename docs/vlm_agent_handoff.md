# 引き継ぎ: VLM エージェント(vlm_agent)と NUC 用 CPU コンテナ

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
| `src/vlm_agent` | `agent_node`, `skill_server`, `operator_cli`、`core.py`(ROS 非依存の検証・計算、単体テスト 25 本)、launch・config |
| `src/iphone_llm` | 既存のブリッジ。画像変換を cv2 から Pillow に変更(GPU コンテナの cv2 が numpy 2 と非互換のため) |

詳しい仕様は `src/vlm_agent/README.md` を見てください。

### スキル(VLM が選べる基本動作)

| skill | 引数 | 内容 |
|---|---|---|
| `move_hand` | `dx,dy,dz` [m](base_link)、`droll,dpitch,dyaw` [deg](手先軸) | 手先を相対移動。1 回最大 5 cm / 15°。Cartesian 直線補間で、速度 0.2 倍 |
| `gripper` | `command: open\|close` | 開閉(joint7 = 指の間隔、0.099 / 0.0)。`/joint_states` から間隔を返し、close では把持の有無を判定(6 mm 超なら掴んでいる。MoveIt が実行エラーでも間隔で判断) |
| `home` | なし | 腕を `home_joints` へ(既定は SRDF の zero) |
| `detect` | `prompt`(英語) | `/object_name` → `/sam3/object_list`。番号 #N・画像上の位置・3D 位置(base_link、深度画像 + tf)を返す |
| `approach` | `object`(#N)、`distance` [m] | 最新 detect の物体へ、今の手先の向きのまま、指先が distance 手前に来る位置まで寄る。直線で行けなければ MoveGroup で計画 |
| `turn_base` | `degrees`(左 +) | Kobuki のその場回転。最大 45°。`/odom` で閉ループ |
| `drive_base` | `meters`(後退 −) | Kobuki の直進。最大 0.30 m。終了・失敗・中断時は必ず速度 0 を送る |
| `done` / `fail` | `reason` | エピソードを終える |

- モードは `dry_run` / `confirm`(既定)/ `auto` の 3 つです。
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
| いつでも | `s` | 停止 |

## 3. 確認済みのこと

- 単体テスト 25 本(`cd src/vlm_agent && python3 -m pytest test -q`)。
- 隔離した ROS ドメイン(77、localhost のみ)での通しテスト。VLM・SAM3・odom・深度カメラ・tf・joint_states・MoveIt はすべて偽物を使いました。
  - detect → open → approach → close(把持判定)→ home → done が最後まで通りました。
  - 3D 位置と approach の目標位置は、計算どおりの値になりました。
  - turn_base 30° に対して 29.5°、drive_base −0.1 m に対して 0.098 m で、終了時の速度は 0 でした。
- NUC 版の起動: この PC で CPU 版イメージをビルドしました(torch 2.9.0+cpu)。Terminator が全ペインとも CPU コンテナで立ち上がり、タスク投入からエピソード終了まで通りました(カメラが無いので「画像を受信できません」で終了)。

## 4. 実機で未確認・要調整(`src/vlm_agent/config/vlm_agent.yaml`)

- [ ] `move_hand`: Piper 実機での Cartesian 経路と、`hand_speed_scale` の速さ
- [ ] `gripper`: 開き値 0.099 が実機の全開に合うか、`gripper_hold_gap`(6 mm)のしきい値
- [ ] `home_joints`: 関節角すべて 0 が安全な待機姿勢か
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

## 6. 関連リポジトリでの作業

- `oit_kobuki_ws`(`main`、7b6a87c): 非常停止で Kobuki の電源が切れたことを検出したら、速度指令を 0 にする変更です。
  - kobuki_keyop は `/events/robot_state` の OFFLINE を受けると、指令を 0 にして publish します。
  - kobuki_node は Offline のときに `setBaseControl(0, 0)` を呼びます。
  - 実機確認はユーザーが行います。

## 7. 作業上の注意

- ROS ノードの手元テストは、`ROS_DOMAIN_ID=77 ROS_LOCALHOST_ONLY=1` で隔離して行ってください。
- 非対話の bash でバックグラウンド起動すると、SIGINT が無視されます。`pkill -f` を使うときは、`[s]kill_server` のように自分自身にマッチしない書き方にしてください。
- コンテナでビルドすると、root 所有の `__pycache__` が残ります。消すときはコンテナ内で削除してください。
