> このファイルは サブモジュール `ROS-TCP-Endpoint/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# ROS TCP Endpoint(Unity Technologies)

## 概要

Unity のシーンと ROS をつなぐ ROS パッケージ `ros_tcp_endpoint`。Unity 側の ROS TCP Connector から TCP で送られてくる ROS メッセージを受け取り、ROS のトピック・サービスに中継する。

## このプロジェクトでの使われ方

Unity シミュレータとの接続に使う(`src/piper_sim/piper_unity`、`src/kobuki_sim/kobuki_unity` が依存)。`setup/piper.bash` の rosdep 対象にも入っている。

<!-- BEGIN AUTO: update_submodule_guides.py -->
<!-- この印の間は README/tools/update_submodule_guides.py が書き直します。説明は行末の「 — 説明」だけ手で足せます -->

## まず読むもの

このサブモジュールの使い方は、サブモジュール自身の文書が正です。まず [`README.md`](<../ROS-TCP-Endpoint/README.md>) を読んでください。この案内には、概要とこのプロジェクトでの使われ方だけを書いています。

## サブモジュールのブランチを切り替えたら

この案内の下半分(取得元と Markdown の一覧)は、その時点の checkout から自動生成しています。サブモジュールのブランチやコミットを切り替えたら、リポジトリのルートで次を実行して作り直してください。

```bash
python3 README/tools/update_submodule_guides.py
```

「概要」「このプロジェクトでの使われ方」は手書きなので、役割が変わったときは手で直してください。

## 取得元(54c1a64 時点)

| 項目 | 値 |
|---|---|
| リポジトリ | `https://github.com/Unity-Technologies/ROS-TCP-Endpoint.git` |
| ブランチ(`.gitmodules`) | main-ros2 |
| 親リポジトリが固定しているコミット | `54c1a64` |
| この clone で checkout しているもの | `54c1a64`(detached HEAD) |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init ROS-TCP-Endpoint
```

## 中にある Markdown(7 件、`54c1a64` 時点)

リンクは `README/` からの相対パスです。サブモジュールを取得した clone の中でだけ開けます(GitHub の画面ではサブモジュールの中へは辿れません)。

### 主な文書

- [`README.md`](<../ROS-TCP-Endpoint/README.md>) — 概要と Unity Robotics Hub のチュートリアルへの案内
- [`CHANGELOG.md`](<../ROS-TCP-Endpoint/CHANGELOG.md>) — 変更履歴

### そのほか

- [`.github/ISSUE_TEMPLATE/bug_report.md`](<../ROS-TCP-Endpoint/.github/ISSUE_TEMPLATE/bug_report.md>)
- [`.github/ISSUE_TEMPLATE/feature_request.md`](<../ROS-TCP-Endpoint/.github/ISSUE_TEMPLATE/feature_request.md>)
- [`.github/PULL_REQUEST_TEMPLATE.md`](<../ROS-TCP-Endpoint/.github/PULL_REQUEST_TEMPLATE.md>)
- [`CODE_OF_CONDUCT.md`](<../ROS-TCP-Endpoint/CODE_OF_CONDUCT.md>)
- [`CONTRIBUTING.md`](<../ROS-TCP-Endpoint/CONTRIBUTING.md>)

<!-- END AUTO: update_submodule_guides.py -->
