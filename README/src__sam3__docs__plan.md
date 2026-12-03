> このファイルは `src/sam3/docs/` の文書です(元の場所: `src/sam3/docs/plan.md`)。

# 目的と全体像
- SAM3 はテキストプロンプトで対象物を指示でき、検出精度も高い。一方で現状は 1FPS 未満であり、実運用には遅い。
- 主目標は `run_sam3_groceries.py` 相当の処理を 5FPS へ近づけること。
- 制約は、速度改善後も検出数とセグメント品質を大きく悪化させないこと、変更を小さく可逆に保つこと、Docker 内で再現できること。

## 現在判明していること

### 確認済みの事実
- 自律実行ルールは `docs/AGENT.md` にあり、複雑な作業では ExecPlan 運用が必須である。
- Docker 実行の不変条件は `README/src__sam3__docs__architecture_rule.md` にあり、作業コンテナは `piper-humble-dev`、コンテナ内ワークスペースは `/ros2_ws` である。
- `run_sam3_groceries.py` は単発推論スクリプトで、モデル構築、画像読み込み、`set_image`、`set_text_prompt`、可視化保存を 1 回ずつ順に実行している。
- 初回計測では `build_model: 13.8854s`、`set_image: 0.6717s`、`set_text_prompt: 0.4193s`、`plot_results: 0.2459s`、`save_figure: 0.3238s` だった。
- 可視化を除いた `set_image + set_text_prompt` の概算は約 `0.92FPS` で、目標の 5FPS には遠い。
- `sam3/model/sam3_image_processor.py` 側の `set_image` と `set_text_prompt` には既に `@torch.inference_mode()` が付いている。
- ウォームアップ後の反復計測では `avg_set_image: 0.3792s`、`avg_set_text_prompt: 0.0817s`、概算 `2.17FPS` だった。
- 定常状態でも `set_image` が `set_text_prompt` より明確に重く、次の切り分け対象として妥当である。
- `data/` 配下に COOC データセット相当の画像群があり、少なくとも `data/train2017` と `data/val2017`、合計約 `19GB / 123287 files` を確認した。
- 利用可能な計算資源は VRAM 16GB であり、大規模学習は負荷面の制約を受ける。
- `data/val2017` の先頭 6 枚、`prompt=person`、`resolution=1008` の平均ベンチでは `avg_set_image=0.3854s`、`avg_set_text_prompt=0.0912s`、概算 `2.10FPS` だった。
- `set_image` の内訳は `to_device=0.0022s`、`transform=0.0024s`、`forward_image=0.3808s` で、遅延の大半は `forward_image` に集中している。
- `resolution=768` では `sam3/model/vitdet.py` の rotary embedding 形状前提により `AssertionError` が発生した。
- `torch.compile(model.backbone.forward_image)` 実験は CUDAGraph の上書きエラーで継続実行できず、現状のままでは採用できない。
- `sam3.perflib.compile.compile_wrapper(..., mode=\"max-autotune-no-cudagraphs\")` による再実験は完走したが、初回 2 枚に大きなコンパイルコストが乗り、定常値も eager と同等で優位性は見られなかった。
- ベンチスクリプトは `result/benchmark_val2017/<run_name>/` に `summary.json`, `per_image.csv`, `visualizations/*.png` を保存するようになった。
- 現行の `build_sam3_image_model` は `ViT(img_size=1008, embed_dim=1024, depth=32, num_heads=16)` を前提としており、軽量バックボーン選択肢は現時点で公開されていない。
- `person,dog,car` の複数プロンプトでもベンチを回せるようになり、結果をプロンプト別に保存できる。
- `Sam3Processor` に CUDA 時の `autocast(bfloat16)` を導入した結果、`val2017` 6 枚平均で `avg_set_image: 0.3923s -> 0.2179s`、`person` の概算 `2.05FPS -> 3.55FPS` まで改善した。
- `run_sam3_groceries.py` の反復計測でも `avg_set_image=0.1851s`, `avg_set_text_prompt=0.0386s`, `approx_fps=4.4715` を確認した。
- ベンチ集計から初回ウォームアップ画像を除外するようにした結果、`val2017` の 5 枚平均では `avg_set_image=0.2054s`、`person/dog/car` いずれも概算 `約4.0 FPS` まで改善した。
- 推論時クエリ数削減 (`query_limit=100/50`) は改善せず、むしろ遅くなった。
- 推論時デコーダ層削減 (`decoder_layers=3`) も `約4.01 FPS -> 約3.94 FPS` と改善しなかった。
- ベンチ画像の抽出はランダム化され、run ごとに `selected_images` が `summary.json` に残るようになった。
- 可視化保存は既定で有効になり、空の `visualizations/` は「保存しないラン」が原因で、非検出そのものが原因ではないと確認した。
- ランダムサンプル (`seed=123`) の 5 枚平均では、`person` の end-to-end に対して `set_image` が `82.3%`、その内 `forward_image` が `80.6%` を占めた。`set_text_prompt` は `17.7%`、その内 text encoder は `2.9%`、grounding は `14.7%` だった。
- `vitdet.Attention` の RoPE 周波数を動的再計算するように修正したことで、`resolution=896/854/840` のベンチがクラッシュせず実行できるようになった。
- 同一ランダムサンプル (`seed=123`) での比較では、`896` で `person=4.9489FPS`, `avg_object_count=8.40`、`854` で `person=5.2750FPS`, `avg_object_count=7.00`、`840` で `person=5.0557FPS`, `avg_object_count=6.20` だった。
- `854` は 5FPS を超えつつ、`840` より検出数の落ち幅が小さいため、現時点の最良トレードオフ候補である。
- `run_sam3_groceries.py` は既定推論解像度を `854` に切り替え、反復計測で `approx_fps=5.4353` を確認した。
- `scripts/export_sam3_encoder_onnx.py` により `result/onnx/sam3_encoder_res854.onnx` の export に成功した。
- ONNX/TensorRT image encoder 経路では `avg_set_image=0.0883s`, `person=8.95FPS` まで改善したが、`avg_object_count=0.00` で精度維持に失敗した。
- したがって、ONNX/TensorRT は速度面では有望だが、現状の export 実装のままでは採用できない。

### 未確認の仮説
- 初回の遅さの大半はモデル初期化と重みロードであり、連続推論では `set_image` と `set_text_prompt` の比率が支配的になる可能性がある。
- `plot_results` と `plt.savefig` はデモ用途としては有用だが、FPS 評価では分離すべき固定コストである。
- 単発計測には CUDA 初期化や初回カーネル準備が混ざるため、ウォームアップ後の定常値はやや改善する可能性がある。
- 真の支配項は `set_image` 内の画像特徴抽出やリサイズ系前処理であり、テキスト側より画像側の最適化余地が大きい可能性がある。
- ウォームアップだけで 2FPS 台までは回復するが、5FPS 達成には画像エンコーダ側でさらに約 2 倍以上の短縮が必要である。
- 解像度を単純に落とす案は、現行実装では入力サイズ不変条件のためそのまま適用できない。
- `torch.compile` は理論上候補だが、少なくとも現行の `forward_image` 経路では安全に反復実行できない可能性が高い。
- `no-cudagraphs` compile は安全性は改善したが、今回のワークロードでは速度改善より初期コストの悪化が支配的だった。
- 5FPS に近づくには、局所最適化だけでなく、軽量バックボーンや構成変更を含むアーキテクチャ改良が必要になる可能性が高い。
- mixed precision は小変更で有効だったが、5FPS 達成にはなお追加の改善が必要である。
- 5FPS 目標は、autocast と入力解像度 `854` の組み合わせで達成した。
- 一方で、クエリ数やデコーダ層数を単純に削るだけでは有効な改善にならなかった。
- したがって主要ボトルネックは、推測どおりではあるが数値上も `image encoder` 経路である。
- ONNX/TensorRT は image encoder の時間をほぼ半減させる可能性がある一方、現状は export か TensorRT 最適化のどこかで特徴表現が壊れている可能性が高い。
- ROS 実運用の `resolution=384` では `約6 FPS` まで改善したが、`fwd_image` と `fwd_grounding` がなお支配的で、解像度低減だけでは `10 FPS` に未達である。
- 現在の Docker 環境には `onnxruntime` と既存 ONNX 成果物がないため、別実行系の再評価には環境復元コストがある。短期の次候補は PyTorch 経路の `channels_last` と CUDA runtime 自動設定である。

## マイルストーン
1. ベースライン計測
完了条件: Docker 内で現行スクリプトを再現実行し、モデル初期化、前処理、推論、可視化の時間内訳を取得する。
2. ボトルネック切り分け
完了条件: 5FPS 達成を阻害する主因を 1 つ以上特定し、改善仮説を `README/src__sam3__docs__improvement.md` に落とす。
3. 最小改善の実装
完了条件: 無関係な設計変更なしで、計測可能な小変更を 1 件実装する。
4. 再計測と判断
完了条件: 速度差分と精度影響を比較し、採用・見送りの判断を `README/src__sam3__docs__log.md` に残す。

## 検証戦略
- まずは `run_sam3_groceries.py` を Docker 内で実行し、段階別計測を入れる前後で挙動を比較する。
- 指標は総実行時間、推論区間時間、概算 FPS、検出数、保存画像の見た目を使う。
- 可視化保存は推論本体と分離して扱い、FPS 議論に混ぜない。
- 次段では `data/val2017` から小さな固定サブセットを使い、単一画像の偶然差ではなく複数画像平均で評価する。
- 学習を試す場合でも、16GB VRAM を超えないように小バッチ、低解像度、少数ステップで限定する。

## 進捗
- 2026-03-17: `AGENTS.md` を自律運用向けに再構成した。
- 2026-03-17: `piper-humble-dev` コンテナ内に `/ros2_ws/src/sam3` が存在することを確認した。
- 2026-03-17: `run_sam3_groceries.py` に段階別計測を追加し、Docker 内でベースラインを取得した。
- 2026-03-17: 同スクリプトに反復ベンチマークを追加し、ウォームアップ後の定常値を取得した。
- 2026-03-17: `Sam3Processor` にプロファイル機能を追加し、`scripts/benchmark_val2017.py` で複数画像平均ベンチを実行した。
- 2026-03-17: `compile_wrapper` を使った `forward_image` compile 実験を行い、不採用判断まで完了した。
- 2026-03-17: ベンチ結果を `result/benchmark_val2017/` 配下へ保存する仕組みを追加した。
- 2026-03-17: `autocast(bfloat16)` を推論経路へ導入し、現行ベースラインを大きく短縮した。
- 2026-03-17: ベンチにウォームアップ除外を導入し、比較の再現性を改善した。
- 2026-03-17: クエリ数削減とデコーダ層削減を比較し、不採用判断まで完了した。
- 2026-03-17: ベンチのランダムサンプリング、可視化既定保存、ボトルネック比率出力を追加した。
- 2026-03-17: RoPE の動的再計算を入れて可変解像度化を成立させ、`854` で 5FPS 超を確認した。
- 2026-03-17: ONNX export と ORT/TensorRT image encoder 経路を実装し、速度改善と精度崩れの両方を確認した。

## 発見と驚き
- リポジトリ直下の `AGENTS.md` は contributor guide よりも、自律実行のランブックとして使う方が実態に合っている。
- 既存の計画・改善・ログ文書は存在するが、内容はまだ骨組みだけで、計測結果が未記録である。
- 当初の想定どおりモデル構築は重いが、定常推論部だけ見てもまだ 1FPS 未満であり、初期化だけを削っても 5FPS には届かない。
- `torch.inference_mode()` は既に入っていたため、単純な no-grad 化では改善しない。
- 反復計測により、初回単発値だけを見るより定常性能はかなり良いことが分かったが、それでも目標には未達である。
- `set_image` の前処理コストはごく小さく、改善余地の中心は画像バックボーン本体であることが確認できた。
- 任意解像度化と `torch.compile` は、それぞれ形状制約と実行時エラーで直ちには使えなかった。
- `compile_wrapper` により完走自体は可能になったが、ウォームアップ込み・定常値ともに eager を上回れなかった。
- ONNX/TensorRT は 9FPS 近辺まで見えたが、検出数 0 件に崩れたため「速いが不正確」という別の失敗モードが出た。

## 判断履歴
- 2026-03-17: 最初の改善対象は設計変更ではなく、現行スクリプトの計測性向上に置く。
- 2026-03-17: Docker 実行先は `README/src__sam3__docs__architecture_rule.md` に従い `piper-humble-dev` を正とする。
- 2026-03-17: 次の改善対象は `set_image` 周辺の定常性能切り分けとし、`inference_mode` 追加は見送る。
- 2026-03-17: 次の実装候補は `set_image` 内の前処理と画像エンコーダ処理の分離計測とする。
- 2026-03-17: 次の実装候補は `forward_image` の内部最適化余地を探すことであり、少なくとも前処理削減では不十分と判断した。
- 2026-03-17: 低解像度化と compile 系は一旦見送り、次の候補はバックボーン構成やモデル設定の軽量化余地の調査とした。
- 2026-03-17: 次の候補は ONNX 出力の数値整合性検証であり、精度を維持できない場合は ToMe など PyTorch 内最適化へ優先度を戻す。

## リスクと未解決点
- コンテナ内依存関係や Hugging Face 認証状態により、モデルロードが失敗する可能性がある。
- 5FPS という目標は単発デモスクリプトではなく、連続推論モードの再設計を要する可能性がある。
- COOC 画像群には解像度ばらつきがあるため、平均 FPS を議論するにはサンプリング条件を固定する必要がある。
- ONNX/TensorRT 経路は export・provider・後処理のどこでも誤差を増幅し得るため、速度だけで採用すると精度崩壊を見逃すリスクがある。
