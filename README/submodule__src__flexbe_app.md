> このファイルは サブモジュール `src/flexbe_app/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# FlexBE App(HSR-OIT のフォーク)

## 概要

FlexBE の GUI(ステートマシンのエディタと実行時の操作画面)。

## このプロジェクトでの使われ方

Terminator の FlexBE ペイン(`ros2 launch flexbe_app flexbe_full.launch.py`)で使う。`setup/flexbe.bash` でビルドする。

## 取得元

| 項目 | 値 |
|---|---|
| リポジトリ | `https://github.com/HSR-OIT/flexbe_app.git` |
| ブランチ(`.gitmodules`) | humble |
| 親リポジトリが固定しているコミット | `ee756c0` |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init src/flexbe_app
```

## 中にある Markdown(2 件、`ee756c0` 時点)

リンクは `README/` からの相対パスです。

### 主な文書

| 文書 | 内容 |
|---|---|
| [`README.md`](<../src/flexbe_app/README.md>) | インストールと起動方法 |

### そのほか

- [`CONTRIBUTING.md`](<../src/flexbe_app/CONTRIBUTING.md>)
