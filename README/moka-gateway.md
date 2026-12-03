# モカ用ゲートウェイ

ROS 2 パッケージは `src/moka_gateway/`、NUC での起動とブラウザ画面はリポジトリ直下の `moka-gateway/` にある。

## NUC での起動

CPU 版 Piper コンテナとワークスペースを準備した上で、リポジトリ直下で実行する。Piper ドライバをこのブランチで更新した初回は、Piper コンテナ内で `install/setup.bash` を読み込んで `piper` パッケージを再ビルドする。

```bash
bash moka-gateway/run.bash build
PIPER_START_MOKA=1 bash RUN-DOCKER-CONTAINER-NUC.bash
```

すでに NUC を起動している場合は `bash moka-gateway/run.bash` でゲートウェイだけ起動できる。旧イメージの `piper-moka-gateway` コンテナがある場合、動作を停止してからそのコンテナを削除し、起動し直す。永続ボリューム `piper-moka-state` のトークンと監査は引き続き使われる。

Terminator でアクション内蔵 Piper、MoveIt、Kobuki、RealSense、SAM3・YOLOE CPU サーバーを起動する。CPU 認識サーバーには NUC レイアウトから使う `HSR/sam3` の `feature/try_cpu` 構成が必要。ゲートウェイは Piper・Kobuki と同じ ROS ドメイン 12 を使う。NAS や別室の PC から ROS を張る必要はない。Kobuki の手動運転や VLM エージェントによる運転とは同時に操作しない。

## モカからの接続

NUC の Tailscale IPv4 の TCP 8765 に、HTTP CONNECT 経由で接続する。開発ホストでの例は `http://100.80.84.47:8765`。API 要求には毎回 `X-Moka-Token` を付ける。トークンはコンテナ内の `/var/lib/moka/token` にあり、運用者が別経路でモカの Vault に登録する。監査は同じボリュームの `/var/lib/moka/audit.jsonl` に保存する。

初回は `GET /skills` と `GET /state` を呼び、`motion_available`、`base_available`、`recognition_available` を確認する。古い実測値は `null`。動作は `POST /motion/enable` 後に一件ずつ行う。HTTP 202 の操作 ID を使って `GET /results/{id}` を1〜2秒おきに呼び、結果の `reason`、関節実測値、オドメトリを確認する。

| 操作 | JSON 本文と意味 |
|---|---|
| `POST /arm/move` | `{"delta_rad":[0.05,0,0,0,0,0]}`。最新の実測角に加える6軸分の差分。速度・加速度の MoveIt スケーリングはともに1.0 |
| `POST /arm/pose` | `{"translation_m":[0,0,0.01],"rotation_xyzw":[0,0,0,1]}`。現在の `link6` 基準の相対移動・回転 |
| `POST /arm/gripper` | `{"opening":0.5}`。0 が閉、1 が開 |
| `POST /base/velocity` | `{"linear_mps":0.10,"angular_radps":0,"duration_sec":2}`。`/commands/velocity` に `Twist` を配信し、期限後にゼロを送る。継続時間は0超5秒以下 |
| `POST /arm/stop`・`/base/stop`・`/motion/disable` | 動作を中断し、許可を解除。空の本文で呼ぶ |
| `GET /camera/color` | 新鮮な JPEG と撮影時刻。画像が古いと503 |
| `POST /vision/recognize` | `{"labels":["box","bottle"]}`。既定の `hybrid` は NUC の SAM3＋YOLOE CPU サーバーを使用。座標と推論時間は結果 API で取得 |

動作許可は起動時に OFF。動作中は認証済み API 通信が8秒途切れると停止を要求する。Kobuki はオドメトリ鮮度も監視する。ブラウザのプレゼンスポーリングで動作許可を延長することはない。ハイブリッド認識の既定ポートはホストの `127.0.0.1:50051`。`MOKA_SAM3_ENDPOINT`・`MOKA_YOLOE_ENDPOINT` に専用の互換 gRPC サーバーを指定した場合は、API の `model` を個別指定できる。

## ディスプレイ、スピーカー、マイク

NUC のブラウザで `http://127.0.0.1:8765/presence` を開き、トークンを入力する。モカは Tailscale 側から同じプレゼンス API を使う。画面とスピーカーはブラウザが開いている間に動作する。自動再生がブラウザに止められた場合は画面の再生ボタンを押す。

| API | 本文と動作 |
|---|---|
| `POST /display/image` | JPEG または PNG のバイナリ。表示をその画像に切り替える |
| `POST /display/avatar/files/{state}` | MP4 を状態ごとに登録。状態名は `idle`、`working`、`creating`、`thinking`、`listening`、`speaking`、`error` |
| `POST /display/avatar` | `{"state":"idle"}` など。登録した動画を無音でループ表示 |
| `POST /speaker/say` | モカ側で生成した音声ファイル。本文は `audio/wav` または `audio/mpeg` |
| `GET /microphone/transcripts` | ローカル認識後のテキストと ID を返す。取得済み ID をモカ側で除外する |

マイクは対応ブラウザで「マイクを有効化」を押すと使える。日本語の端末内 Speech Recognition を利用し、「モカ」の発話に続く一発話を最大15秒待つ。音声は NUC のブラウザで処理し、テキストだけを送る。再生中は認識を停止し、画面でミュート状態を表示する。端末内の日本語音声認識とマイク許可を使えるブラウザが必要で、非対応時はマイクを開始しない。音声認識用のクラウドへのフォールバックはない。動画・画像・音声と直近32件の文字起こしはゲートウェイのメモリー上に置かれ、再起動すると消える。
