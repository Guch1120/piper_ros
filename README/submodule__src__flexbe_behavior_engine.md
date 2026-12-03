> このファイルは サブモジュール `src/flexbe_behavior_engine/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# FlexBE Behavior Engine

## 概要

階層ステートマシンでロボットの動作を組み立てて実行する、FlexBE の本体(エンジン・状態ライブラリ・メッセージ)。

## このプロジェクトでの使われ方

`src/cotyaka_flexbe_behaviors`・`src/piper_flexbe_behaviors` のビヘイビアがこの上で動く。

<!-- BEGIN AUTO: update_submodule_guides.py -->
<!-- この印の間は README/tools/update_submodule_guides.py が書き直します。説明は行末の「 — 説明」だけ手で足せます -->

## まず読むもの

このサブモジュールの使い方は、サブモジュール自身の文書が正です。まず [`README.md`](<../src/flexbe_behavior_engine/README.md>) を読んでください。この案内には、概要とこのプロジェクトでの使われ方だけを書いています。

## サブモジュールのブランチを切り替えたら

この案内の下半分(取得元と Markdown の一覧)は、その時点の checkout から自動生成しています。サブモジュールのブランチやコミットを切り替えたら、リポジトリのルートで次を実行して作り直してください。

```bash
python3 README/tools/update_submodule_guides.py
```

「概要」「このプロジェクトでの使われ方」は手書きなので、役割が変わったときは手で直してください。

## 取得元(1f2e139 時点)

| 項目 | 値 |
|---|---|
| リポジトリ | `git@github.com:FlexBE/flexbe_behavior_engine.git` |
| ブランチ(`.gitmodules`) | humble |
| 親リポジトリが固定しているコミット | `1f2e139` |
| この clone で checkout しているもの | `1f2e139`(detached HEAD) |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init src/flexbe_behavior_engine
```

## 中にある Markdown(3 件、`1f2e139` 時点)

リンクは `README/` からの相対パスです。サブモジュールを取得した clone の中でだけ開けます(GitHub の画面ではサブモジュールの中へは辿れません)。

### 主な文書

- [`README.md`](<../src/flexbe_behavior_engine/README.md>) — 概要とインストール
- [`flexbe_states/ros2-conversion-best-practices.md`](<../src/flexbe_behavior_engine/flexbe_states/ros2-conversion-best-practices.md>) — ROS 1 のステートを ROS 2 へ移植するときの注意(`README/` にある同名の文書の原本)

### そのほか

- [`CONTRIBUTING.md`](<../src/flexbe_behavior_engine/CONTRIBUTING.md>)

<!-- END AUTO: update_submodule_guides.py -->
