> このファイルは サブモジュール `src/flexbe_app/` の案内 README です。サブモジュールの中のファイルは外部リポジトリのものなので動かさず、ここから参照します。

# FlexBE App(HSR-OIT のフォーク)

## 概要

FlexBE の GUI(ステートマシンのエディタと実行時の操作画面)。

## このプロジェクトでの使われ方

Terminator の FlexBE ペイン(`ros2 launch flexbe_app flexbe_full.launch.py`)で使う。`setup/flexbe.bash` でビルドする。

<!-- BEGIN AUTO: update_submodule_guides.py -->
<!-- この印の間は README/tools/update_submodule_guides.py が書き直します。説明は行末の「 — 説明」だけ手で足せます -->

## まず読むもの

このサブモジュールの使い方は、サブモジュール自身の文書が正です。まず [`README.md`](<../src/flexbe_app/README.md>) を読んでください。この案内には、概要とこのプロジェクトでの使われ方だけを書いています。

## サブモジュールのブランチを切り替えたら

この案内の下半分(取得元と Markdown の一覧)は、その時点の checkout から自動生成しています。サブモジュールのブランチやコミットを切り替えたら、リポジトリのルートで次を実行して作り直してください。

```bash
python3 README/tools/update_submodule_guides.py
```

「概要」「このプロジェクトでの使われ方」は手書きなので、役割が変わったときは手で直してください。

## 取得元(ee756c0 時点)

| 項目 | 値 |
|---|---|
| リポジトリ | `https://github.com/HSR-OIT/flexbe_app.git` |
| ブランチ(`.gitmodules`) | humble |
| 親リポジトリが固定しているコミット | `ee756c0` |
| この clone で checkout しているもの | `ee756c0`(detached HEAD) |

取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。

```bash
git submodule update --init src/flexbe_app
```

## 中にある Markdown(2 件、`ee756c0` 時点)

リンクは `README/` からの相対パスです。サブモジュールを取得した clone の中でだけ開けます(GitHub の画面ではサブモジュールの中へは辿れません)。

### 主な文書

- [`README.md`](<../src/flexbe_app/README.md>) — インストールと起動方法

### そのほか

- [`CONTRIBUTING.md`](<../src/flexbe_app/CONTRIBUTING.md>)

<!-- END AUTO: update_submodule_guides.py -->
