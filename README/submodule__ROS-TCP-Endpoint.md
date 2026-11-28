> このファイルは サブモジュール `ROS-TCP-Endpoint/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# ROS TCP Endpoint(Unity Technologies)

## 概要

Unity のシーンと ROS をつなぐ ROS パッケージ `ros_tcp_endpoint`。Unity 側の ROS TCP Connector から TCP で送られてくる ROS メッセージを受け取り、ROS のトピック・サービスに中継する。

## このプロジェクトでの使われ方

Unity シミュレータとの接続に使う(`src/piper_sim/piper_unity`、`src/kobuki_sim/kobuki_unity` が依存)。`setup/piper.bash` の rosdep 対象にも入っている。

## 取得元

| 項目 | 値 |
|---|---|
| リポジトリ | `https://github.com/Unity-Technologies/ROS-TCP-Endpoint.git` |
| ブランチ(`.gitmodules`) | main-ros2 |
| 親リポジトリが固定しているコミット | `54c1a64` |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init ROS-TCP-Endpoint
```

## 中にある Markdown(7 件、`54c1a64` 時点)

リンクは `README/` からの相対パスです。

### 主な文書

| 文書 | 内容 |
|---|---|
| [`README.md`](<../ROS-TCP-Endpoint/README.md>) | 概要と Unity Robotics Hub のチュートリアルへの案内 |
| [`CHANGELOG.md`](<../ROS-TCP-Endpoint/CHANGELOG.md>) | 変更履歴 |

### そのほか

- [`.github/ISSUE_TEMPLATE/bug_report.md`](<../ROS-TCP-Endpoint/.github/ISSUE_TEMPLATE/bug_report.md>)
- [`.github/ISSUE_TEMPLATE/feature_request.md`](<../ROS-TCP-Endpoint/.github/ISSUE_TEMPLATE/feature_request.md>)
- [`.github/PULL_REQUEST_TEMPLATE.md`](<../ROS-TCP-Endpoint/.github/PULL_REQUEST_TEMPLATE.md>)
- [`CODE_OF_CONDUCT.md`](<../ROS-TCP-Endpoint/CODE_OF_CONDUCT.md>)
- [`CONTRIBUTING.md`](<../ROS-TCP-Endpoint/CONTRIBUTING.md>)
