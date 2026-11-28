> このファイルは サブモジュール `src/flexbe_behavior_engine/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# FlexBE Behavior Engine

## 概要

階層ステートマシンでロボットの動作を組み立てて実行する、FlexBE の本体(エンジン・状態ライブラリ・メッセージ)。

## このプロジェクトでの使われ方

`src/cotyaka_flexbe_behaviors`・`src/piper_flexbe_behaviors` のビヘイビアがこの上で動く。

## 取得元

| 項目 | 値 |
|---|---|
| リポジトリ | `git@github.com:FlexBE/flexbe_behavior_engine.git` |
| ブランチ(`.gitmodules`) | humble |
| 親リポジトリが固定しているコミット | `1f2e139` |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init src/flexbe_behavior_engine
```

## 中にある Markdown(3 件、`1f2e139` 時点)

リンクは `README/` からの相対パスです。

### 主な文書

| 文書 | 内容 |
|---|---|
| [`README.md`](<../src/flexbe_behavior_engine/README.md>) | 概要とインストール |
| [`flexbe_states/ros2-conversion-best-practices.md`](<../src/flexbe_behavior_engine/flexbe_states/ros2-conversion-best-practices.md>) | ROS 1 のステートを ROS 2 へ移植するときの注意(`README/` にある同名の文書の原本) |

### そのほか

- [`CONTRIBUTING.md`](<../src/flexbe_behavior_engine/CONTRIBUTING.md>)
