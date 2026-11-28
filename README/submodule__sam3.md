> このファイルは サブモジュール `sam3/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# SAM3(HSR-OIT/sam3)

## 概要

SAM3 によるセグメンテーションのアプリ群。GPU 版の gRPC サーバ(`sam3_noros` コンテナ)と、ブランチ `feature/try_cpu` の CPU 版(SAM3 + YOLOE の gRPC サーバ `grpc_sam3/`、検証記録 `sam3_try_cpu/`)を含む。

## このプロジェクトでの使われ方

物体検出(`detect` スキル)の推論サーバ。GPU 機は `sam3_noros`、NUC は `docker/scripts/sam3-cpu-server.bash` → `sam3/docker/cpu/run_server.bash` で CPU 版を起動し、ROS 側は `sam3/grpc_sam3/ros2/sam3_bridge_node.py` でつなぐ。

## 取得元

| 項目 | 値 |
|---|---|
| リポジトリ | `git@github.com:HSR-OIT/sam3.git` |
| ブランチ(`.gitmodules`) | (指定なし) |
| 親リポジトリが固定しているコミット | `d1c0ae6` |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init sam3
```

**注意**: NUC では、親が固定している `d1c0ae6` ではなく、`feature/try_cpu`(`3a9ce51`)を独自に clone して使っています(CPU 版の SAM3 はこのブランチにあります)。
`git submodule update` をすると固定コミットに戻ってしまうので、NUC では実行しないでください。下の一覧は、この NUC で checkout している内容に基づきます。

## 中にある Markdown(37 件、`3a9ce51` 時点)

リンクは `README/` からの相対パスです。

### 主な文書

| 文書 | 内容 |
|---|---|
| [`README.md`](<../sam3/README.md>) | アプリ全体の概要とセットアップ |
| [`grpc_sam3/README_cpu.md`](<../sam3/grpc_sam3/README_cpu.md>) | CPU 推論サーバと ROS 2 ブリッジの使い方(NUC で使う構成) |
| [`sam3_try_cpu/docs/README.md`](<../sam3/sam3_try_cpu/docs/README.md>) | CPU 化の検証記録の目次(最初に読むのは 08) |
| [`sam3_try_cpu/docs/07_how-to-run.md`](<../sam3/sam3_try_cpu/docs/07_how-to-run.md>) | CPU 版の実行手順 |
| [`sam3_try_cpu/docs/08_status-and-next.md`](<../sam3/sam3_try_cpu/docs/08_status-and-next.md>) | CPU 版の現状と次の作業 |
| [`AGENTS.md`](<../sam3/AGENTS.md>) | このリポジトリで作業する AI エージェント向けの指示 |

### そのほか

- [`DA3_Video_App_Spec.md`](<../sam3/DA3_Video_App_Spec.md>)
- [`README/implement.md`](<../sam3/README/implement.md>)
- [`README/log.md`](<../sam3/README/log.md>)
- [`README/plan.md`](<../sam3/README/plan.md>)
- [`da3_slam_guideline.md`](<../sam3/da3_slam_guideline.md>)
- [`docs/LOG.md`](<../sam3/docs/LOG.md>)
- [`docs/PLAN.md`](<../sam3/docs/PLAN.md>)
- [`docs/TASK.md`](<../sam3/docs/TASK.md>)
- [`dualfisheye_test/README.md`](<../sam3/dualfisheye_test/README.md>)
- [`grpc_sam3/click_segment/click_segment_navigation.md`](<../sam3/grpc_sam3/click_segment/click_segment_navigation.md>)
- [`gs_export_logic.md`](<../sam3/gs_export_logic.md>)
- [`sam3_repo_linux/CODE_OF_CONDUCT.md`](<../sam3/sam3_repo_linux/CODE_OF_CONDUCT.md>)
- [`sam3_repo_linux/CONTRIBUTING.md`](<../sam3/sam3_repo_linux/CONTRIBUTING.md>)
- [`sam3_repo_linux/README.md`](<../sam3/sam3_repo_linux/README.md>)
- [`sam3_repo_linux/README_TRAIN.md`](<../sam3/sam3_repo_linux/README_TRAIN.md>)
- [`sam3_repo_linux/scripts/eval/gold/README.md`](<../sam3/sam3_repo_linux/scripts/eval/gold/README.md>)
- [`sam3_repo_linux/scripts/eval/silver/README.md`](<../sam3/sam3_repo_linux/scripts/eval/silver/README.md>)
- [`sam3_repo_linux/scripts/eval/veval/README.md`](<../sam3/sam3_repo_linux/scripts/eval/veval/README.md>)
- [`sam3_try_cpu/UPSTREAM_RESEARCH.md`](<../sam3/sam3_try_cpu/UPSTREAM_RESEARCH.md>)
- [`sam3_try_cpu/bench/ACCELERATION_RESULTS.md`](<../sam3/sam3_try_cpu/bench/ACCELERATION_RESULTS.md>)
- [`sam3_try_cpu/bench/OPTIMIZATION_RESULTS.md`](<../sam3/sam3_try_cpu/bench/OPTIMIZATION_RESULTS.md>)
- [`sam3_try_cpu/bench/README.md`](<../sam3/sam3_try_cpu/bench/README.md>)
- [`sam3_try_cpu/bench/VALIDATION.md`](<../sam3/sam3_try_cpu/bench/VALIDATION.md>)
- [`sam3_try_cpu/docker/README.md`](<../sam3/sam3_try_cpu/docker/README.md>)
- [`sam3_try_cpu/docs/01_goal-and-environment.md`](<../sam3/sam3_try_cpu/docs/01_goal-and-environment.md>)
- [`sam3_try_cpu/docs/02_sam3-cpu-speedup.md`](<../sam3/sam3_try_cpu/docs/02_sam3-cpu-speedup.md>)
- [`sam3_try_cpu/docs/03_yoloe-and-hybrid.md`](<../sam3/sam3_try_cpu/docs/03_yoloe-and-hybrid.md>)
- [`sam3_try_cpu/docs/04_realtime-replay-and-eval.md`](<../sam3/sam3_try_cpu/docs/04_realtime-replay-and-eval.md>)
- [`sam3_try_cpu/docs/05_tracker-results.md`](<../sam3/sam3_try_cpu/docs/05_tracker-results.md>)
- [`sam3_try_cpu/docs/06_transparent-depth.md`](<../sam3/sam3_try_cpu/docs/06_transparent-depth.md>)
- [`sam3_try_cpu/sam3-cpu-1hz-experiments/exp/video/README.md`](<../sam3/sam3_try_cpu/sam3-cpu-1hz-experiments/exp/video/README.md>)
