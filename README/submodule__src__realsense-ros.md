> このファイルは サブモジュール `src/realsense-ros/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# RealSense ROS ラッパー(Intel RealSense)

## 概要

Intel RealSense カメラ(この構成では D435i)の ROS 2 ドライバ `realsense2_camera` と、メッセージ・URDF。

## このプロジェクトでの使われ方

手先カメラの起動(Terminator の RealSense ペイン、`align_depth.enable:=true`)。`setup/realsense.bash` は既定で apt 版(`ros-humble-realsense2-*`)を入れ、実行時はそちらが使われる(NUC で確認)。カメラの URDF マクロ `_d435i.urdf.xacro` は `piper_macro.xacro` から読まれる。

<!-- BEGIN AUTO: update_submodule_guides.py -->
<!-- この印の間は README/tools/update_submodule_guides.py が書き直します。説明は行末の「 — 説明」だけ手で足せます -->

## まず読むもの

このサブモジュールの使い方は、サブモジュール自身の文書が正です。まず [`README.md`](<../src/realsense-ros/README.md>) を読んでください。この案内には、概要とこのプロジェクトでの使われ方だけを書いています。

## サブモジュールのブランチを切り替えたら

この案内の下半分(取得元と Markdown の一覧)は、その時点の checkout から自動生成しています。サブモジュールのブランチやコミットを切り替えたら、リポジトリのルートで次を実行して作り直してください。

```bash
python3 README/tools/update_submodule_guides.py
```

「概要」「このプロジェクトでの使われ方」は手書きなので、役割が変わったときは手で直してください。

## 取得元(5ef0858 時点)

| 項目 | 値 |
|---|---|
| リポジトリ | `https://github.com/IntelRealSense/realsense-ros.git` |
| ブランチ(`.gitmodules`) | (指定なし) |
| 親リポジトリが固定しているコミット | `5ef0858` |
| この clone で checkout しているもの | `5ef0858`(detached HEAD) |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init src/realsense-ros
```

## 中にある Markdown(11 件、`5ef0858` 時点)

リンクは `README/` からの相対パスです。サブモジュールを取得した clone の中でだけ開けます(GitHub の画面ではサブモジュールの中へは辿れません)。

### 主な文書

- [`README.md`](<../src/realsense-ros/README.md>) — インストール・起動パラメータ・トピックの一覧
- [`realsense2_camera/examples/align_depth/README.md`](<../src/realsense-ros/realsense2_camera/examples/align_depth/README.md>) — 深度をカラー画像に合わせる例(vlm_agent / SAM3 の 3D 位置に必要な設定)

### そのほか

- [`.github/ISSUE_TEMPLATE.md`](<../src/realsense-ros/.github/ISSUE_TEMPLATE.md>)
- [`CONTRIBUTING.md`](<../src/realsense-ros/CONTRIBUTING.md>)
- [`NOTICE.md`](<../src/realsense-ros/NOTICE.md>)
- [`realsense2_camera/examples/dual_camera/README.md`](<../src/realsense-ros/realsense2_camera/examples/dual_camera/README.md>)
- [`realsense2_camera/examples/launch_from_rosbag/README.md`](<../src/realsense-ros/realsense2_camera/examples/launch_from_rosbag/README.md>)
- [`realsense2_camera/examples/launch_params_from_file/README.md`](<../src/realsense-ros/realsense2_camera/examples/launch_params_from_file/README.md>)
- [`realsense2_camera/examples/pointcloud/README.md`](<../src/realsense-ros/realsense2_camera/examples/pointcloud/README.md>)
- [`realsense2_camera/test/README.md`](<../src/realsense-ros/realsense2_camera/test/README.md>)
- [`security.md`](<../src/realsense-ros/security.md>)

<!-- END AUTO: update_submodule_guides.py -->
