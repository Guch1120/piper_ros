> このファイルは サブモジュール `src/piper_sdk/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# Piper SDK(Guch1120 のフォーク)

## 概要

Piper アームの CAN 通信 SDK。CAN のデータフレームを受け取って Python のデータ型に変換し、関節・グリッパの指令を送る。

## このプロジェクトでの使われ方

Piper の ROS ドライバ(`src/piper` の各ノード)が使う。CAN の設定は `can_activate.sh` など(Terminator の CAN 有効化ペイン)。

## 取得元

| 項目 | 値 |
|---|---|
| リポジトリ | `git@github.com:Guch1120/piper_sdk.git` |
| ブランチ(`.gitmodules`) | (指定なし) |
| 親リポジトリが固定しているコミット | `144795e` |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init src/piper_sdk
```

## 中にある Markdown(13 件、`144795e` 時点)

リンクは `README/` からの相対パスです。

### 主な文書

| 文書 | 内容 |
|---|---|
| [`README.MD`](<../src/piper_sdk/README.MD>) | SDK の使い方(英語) |
| [`README(ZH).MD`](<../src/piper_sdk/README(ZH).MD>) | 同(中国語) |
| [`asserts/V2/INTERFACE_V2.MD`](<../src/piper_sdk/asserts/V2/INTERFACE_V2.MD>) | V2 インタフェース関数の詳細 |
| [`piper_sdk/demo/V2/README.MD`](<../src/piper_sdk/piper_sdk/demo/V2/README.MD>) | V2 のデモ一覧 |
| [`asserts/can_config.MD`](<../src/piper_sdk/asserts/can_config.MD>) | CAN の設定方法 |
| [`asserts/double_piper.MD`](<../src/piper_sdk/asserts/double_piper.MD>) | 2 台のアームのマスター/スレーブ構成 |
| [`asserts/Q&A.MD`](<../src/piper_sdk/asserts/Q&A.MD>) | よくある質問 |
| [`CHANGELOG.MD`](<../src/piper_sdk/CHANGELOG.MD>) | 変更履歴 |

### そのほか

- [`CHANGELOG(ZH).MD`](<../src/piper_sdk/CHANGELOG(ZH).MD>)
- [`DESCRIPTION.MD`](<../src/piper_sdk/DESCRIPTION.MD>)
- [`asserts/V2/CHANGELOG-V2.MD`](<../src/piper_sdk/asserts/V2/CHANGELOG-V2.MD>)
- [`piper_sdk/demo/detect_arm.MD`](<../src/piper_sdk/piper_sdk/demo/detect_arm.MD>)
- [`piper_sdk/piper_msgs/msg_v2/CHANGELOG.MD`](<../src/piper_sdk/piper_sdk/piper_msgs/msg_v2/CHANGELOG.MD>)
