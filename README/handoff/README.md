> このフォルダ(`README/handoff/`)は、**AI エージェント(Claude Code など)向けの引き継ぎ資料**です。

人と AI の両方が読む各ディレクトリの README・文書は、1 つ上の `README/` にあります(一覧は `README/00_INDEX.md`)。
このフォルダには、作業の経緯・判断・未確認事項など、次のセッションの AI が作業を続けるための資料だけを置きます。

| ファイル | 中身 |
|---|---|
| `vlm_agent_handoff.md` | VLM エージェント(vlm_agent)と NUC 用 CPU コンテナの引き継ぎ。作ったもの・起動方法・NUC での確認結果・実機で未確認の項目 |
| `2026-11-28-220104-hello.txt` | GPU 機で vlm_agent を作ったときの Claude Code のチャット履歴(そのまま) |
| `nuc_vlm_topo_nav_handoff.md` | NUC(GPU なし)での確認と vlm_topo_nav(場所のつながりで覚えて走る)の引き継ぎ。次にやること・合意した設計方針・センサの事実・作業上の注意 |
| `2026-11-29-081747-piperiphoneusbrealsene2026-1.txt` | NUC で確認し、vlm_topo_nav を作ったときの Claude Code のチャット履歴(そのまま) |

新しい引き継ぎを書くときは、`<対象>_handoff.md` の名前でここに置き、上の表に 1 行足してください。
