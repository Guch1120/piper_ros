> このファイルは サブモジュール `src/piper_sdk/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# Piper SDK(Guch1120 のフォーク)

## 概要

Piper アームの CAN 通信 SDK。CAN のデータフレームを受け取って Python のデータ型に変換し、関節・グリッパの指令を送る。

## このプロジェクトでの使われ方

Piper の ROS ドライバ(`src/piper` の各ノード)が使う。CAN の設定は `can_activate.sh` など(Terminator の CAN 有効化ペイン)。

<!-- BEGIN AUTO: update_submodule_guides.py -->
<!-- この印の間は README/tools/update_submodule_guides.py が書き直します。説明は行末の「 — 説明」だけ手で足せます -->

## まず読むもの

このサブモジュールの使い方は、サブモジュール自身の文書が正です。まず [`README.MD`](<../src/piper_sdk/README.MD>) を読んでください。この案内には、概要とこのプロジェクトでの使われ方だけを書いています。

## サブモジュールのブランチを切り替えたら

この案内の下半分(取得元と Markdown の一覧)は、その時点の checkout から自動生成しています。サブモジュールのブランチやコミットを切り替えたら、リポジトリのルートで次を実行して作り直してください。

```bash
python3 README/tools/update_submodule_guides.py
```

「概要」「このプロジェクトでの使われ方」は手書きなので、役割が変わったときは手で直してください。

## 取得元(144795e 時点)

| 項目 | 値 |
|---|---|
| リポジトリ | `git@github.com:Guch1120/piper_sdk.git` |
| ブランチ(`.gitmodules`) | (指定なし) |
| 親リポジトリが固定しているコミット | `144795e` |
| この clone で checkout しているもの | `144795e`(detached HEAD) |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init src/piper_sdk
```

## 中にある Markdown(13 件、`144795e` 時点)

リンクは `README/` からの相対パスです。サブモジュールを取得した clone の中でだけ開けます(GitHub の画面ではサブモジュールの中へは辿れません)。

### 主な文書

- [`README.MD`](<../src/piper_sdk/README.MD>) — SDK の使い方(英語)
- [`asserts/V2/INTERFACE_V2.MD`](<../src/piper_sdk/asserts/V2/INTERFACE_V2.MD>) — V2 インタフェース関数の詳細
- [`piper_sdk/demo/V2/README.MD`](<../src/piper_sdk/piper_sdk/demo/V2/README.MD>) — V2 のデモ一覧
- [`asserts/can_config.MD`](<../src/piper_sdk/asserts/can_config.MD>) — CAN の設定方法
- [`asserts/double_piper.MD`](<../src/piper_sdk/asserts/double_piper.MD>) — 2 台のアームのマスター/スレーブ構成
- [`asserts/Q&A.MD`](<../src/piper_sdk/asserts/Q&A.MD>) — よくある質問
- [`CHANGELOG.MD`](<../src/piper_sdk/CHANGELOG.MD>) — 変更履歴

### そのほか

- [`CHANGELOG(ZH).MD`](<../src/piper_sdk/CHANGELOG(ZH).MD>)
- [`DESCRIPTION.MD`](<../src/piper_sdk/DESCRIPTION.MD>)
- [`README(ZH).MD`](<../src/piper_sdk/README(ZH).MD>)
- [`asserts/V2/CHANGELOG-V2.MD`](<../src/piper_sdk/asserts/V2/CHANGELOG-V2.MD>)
- [`piper_sdk/demo/detect_arm.MD`](<../src/piper_sdk/piper_sdk/demo/detect_arm.MD>)
- [`piper_sdk/piper_msgs/msg_v2/CHANGELOG.MD`](<../src/piper_sdk/piper_sdk/piper_msgs/msg_v2/CHANGELOG.MD>)

<!-- END AUTO: update_submodule_guides.py -->
