> このファイルは `README/` フォルダの索引です。

リポジトリ内の Markdown(各ディレクトリの README と文書)は、ファイル名を「元のディレクトリを `__` でつないだもの + 元の名前」にしてここに集めています
(例: `src/vlm_agent/README.md` → `src__vlm_agent__README.md`、リポジトリのルートは `root__`)。
各ファイルの 1 行目にも、どのディレクトリのものか(元の場所)を書いています。

- AI エージェント向けの引き継ぎ資料は `handoff/` にあります(人が読む文書とは分けています)。
- 例外: `src/sam3/AGENTS.md` は元の場所に残しています。Codex などのエージェントは、この名前のファイルを置かれた場所で読むためです(中のリンクはここを指すように直してあります)。
- サブモジュールの中の Markdown は動かしていません。代わりにサブモジュールごとの案内 README(`submodule__*.md`、下の節)を置いています。

| ファイル | 元の場所 |
|---|---|
| `READEME_HOWtoDO.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `README_TODO.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `README_km.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `README_エラーと分かったこと.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `docker__scripts__README-flexbe-vscode.md` | `docker/scripts/README-flexbe-vscode.md` |
| `flexbe_ros2-conversion-best-practices.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `memo.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `moka-gateway.md` | モカ用ゲートウェイの NUC 起動・操作・ブラウザプレゼンス |
| `old_sam3_howtodo.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `root__README(EN).md` | `README(EN).MD` |
| `root__README(中国語).md` | `README.MD` |
| `root__README(日本語訳).md` | `README(日本語訳).MD` |
| `root__README_ROBOT_CORE.md` | `README_ROBOT_CORE.md` |
| `root__README_実行手順.md` | `README_実行手順.md` |
| `root__kachaka_NUC.md` | `kachaka_NUC.md` |
| `root__kochaka_architecture_detailed.md` | `kochaka_architecture_detailed.md` |
| `root__kochaka_architecture_summary.md` | `kochaka_architecture_summary.md` |
| `src__cotyaka_flexbe_behaviors__cotyaka_omega_behaviors__CONTRIBUTING.md` | `src/cotyaka_flexbe_behaviors/cotyaka_omega_behaviors/CONTRIBUTING.md` |
| `src__cotyaka_flexbe_behaviors__cotyaka_omega_behaviors__README.md` | `src/cotyaka_flexbe_behaviors/cotyaka_omega_behaviors/README.md` |
| `src__cotyaka_flexbe_behaviors__cotyaka_omega_behaviors__cotyaka_omega_flexbe_states__flexbe_states__ros2-conversion-best-practices.md` | `src/cotyaka_flexbe_behaviors/cotyaka_omega_behaviors/cotyaka_omega_flexbe_states/flexbe_states/ros2-conversion-best-practices.md` |
| `src__iphone_llm__README.md` | `src/iphone_llm/README.md` |
| `src__piper__docs__teleop_bridge.md` | `src/piper/docs/teleop_bridge.md` |
| `src__piper_flexbe_behaviors__manifest__README.md` | `src/piper_flexbe_behaviors/manifest/README.md` |
| `src__piper_moveit__README(EN).md` | `src/piper_moveit/README(EN).md` |
| `src__piper_moveit__README.md` | `src/piper_moveit/README.md` |
| `src__piper_sim__README(EN).md` | `src/piper_sim/README(EN).md` |
| `src__piper_sim__README.md` | `src/piper_sim/README.md` |
| `src__record3d__memo.md` | `src/record3d/memo.md` |
| `src__sam3__docs__PLANS.md` | `src/sam3/docs/PLANS.md` |
| `src__sam3__docs__architecture_rule.md` | `src/sam3/docs/architecture_rule.md` |
| `src__sam3__docs__improvement.md` | `src/sam3/docs/improvement.md` |
| `src__sam3__docs__log.md` | `src/sam3/docs/log.md` |
| `src__sam3__docs__plan.md` | `src/sam3/docs/plan.md` |
| `src__sam3__markdown__CODE_OF_CONDUCT.md` | `src/sam3/markdown/CODE_OF_CONDUCT.md` |
| `src__sam3__markdown__CONTRIBUTING.md` | `src/sam3/markdown/CONTRIBUTING.md` |
| `src__sam3__markdown__DOCKER_SETUP.md` | `src/sam3/markdown/DOCKER_SETUP.md` |
| `src__sam3__markdown__QUICKSTART_JA.md` | `src/sam3/markdown/QUICKSTART_JA.md` |
| `src__sam3__markdown__README.md` | `src/sam3/markdown/README.md` |
| `src__sam3__markdown__README_TRAIN.md` | `src/sam3/markdown/README_TRAIN.md` |
| `src__sam3__markdown__howtodo.md` | `src/sam3/markdown/howtodo.md` |
| `src__sam3__scripts__README.md` | `src/sam3/scripts/README.md` |
| `src__sam3__scripts__eval__gold__README.md` | `src/sam3/scripts/eval/gold/README.md` |
| `src__sam3__scripts__eval__silver__README.md` | `src/sam3/scripts/eval/silver/README.md` |
| `src__sam3__scripts__eval__veval__README.md` | `src/sam3/scripts/eval/veval/README.md` |
| `src__sam3_bridge__ROS1_SAM3_gRPC.md` | `src/sam3_bridge/ROS1_SAM3_gRPC.md` |
| `src__vlm_agent__README.md` | `src/vlm_agent/README.md` |
| `src__vlm_topo_nav__README.md` | `src/vlm_topo_nav/`(新規。パッケージ内には置かず、ここに書いている) |
| `unity_kotyaka_plan.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `unity_plan.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `vlm_supervisor__README.md` | `vlm_supervisor/README.md` |
| `恨み辛み嘆き.md` | (全体のメモ・計画。もとから `README/` にあるもの) |
| `handoff/` | AI エージェント向けの引き継ぎ資料(`handoff/README.md`) |

## サブモジュールの案内

サブモジュールの中の Markdown は動かさず、サブモジュールごとの案内 README(概要・使われ方・取得元・中の文書へのリンク)をここに置いています。

各案内の下半分(取得元と Markdown の一覧)は、そのときの checkout から自動生成しています。サブモジュールのブランチやコミットを切り替えたら、リポジトリのルートで次を実行して作り直してください(手書きの概要などは変わりません)。

```bash
python3 README/tools/update_submodule_guides.py
```

| ファイル | サブモジュール |
|---|---|
| `submodule__ROS-TCP-Endpoint.md` | `ROS-TCP-Endpoint/`(ROS TCP Endpoint(Unity Technologies)) |
| `submodule__src__flexbe_app.md` | `src/flexbe_app/`(FlexBE App(HSR-OIT のフォーク)) |
| `submodule__src__flexbe_behavior_engine.md` | `src/flexbe_behavior_engine/`(FlexBE Behavior Engine) |
| `submodule__src__piper_sdk.md` | `src/piper_sdk/`(Piper SDK(Guch1120 のフォーク)) |
| `submodule__src__realsense-ros.md` | `src/realsense-ros/`(RealSense ROS ラッパー(Intel RealSense)) |
| `submodule__sam3.md` | `sam3/`(SAM3(HSR-OIT/sam3)) |
