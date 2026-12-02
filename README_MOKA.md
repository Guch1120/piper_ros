# モカ用 Piper ゲートウェイ

## モカへ渡す接続情報

- 開発ホストの接続先は `http://100.80.84.47:8765`。Tailscale 経由の TCP 8765 を HTTP CONNECT プロキシで接続する。ホストを変更したら接続先を更新する。
- すべての要求に `X-Moka-Token` を付ける。値は運用者から別経路で受け取り、Vault に保管する。
- 最初に `GET /skills` と `GET /state` を呼ぶ。`motion_available` と `recognition_available` が、現在バックエンドに到達できるかを示す。
- 一件ずつ動かす。`POST /motion/enable` 後に動作を送ると、HTTP 202 と操作 ID が返る。`GET /results/{id}` を1〜2秒おきに呼び、HTTP 200 の `result.reason` と `result.joint_positions` を確認する。結果の HTTP 200 は操作成功と別で、成功は `result.reason == "succeeded"`。
- 停止が必要なら直ちに `POST /arm/stop`。応答の `active_id` があれば、その ID の結果が確定するまで確認する。停止操作で許可が解除される。
- 動作中は8秒間、成功した認証済み要求が無ければゲートウェイがキャンセルを要求し、許可を解除する。動作は最大30秒でキャンセルを要求する。通常の許可は60秒で失効する。監査ログへの書き込みに失敗した場合もキャンセルを要求する。
- `reason`、監査 ID、実測値、受信時刻を判断材料にする。実測値が古い場合には `null` が返る。画像や状態に異常があれば動作を続けない。

| 操作 | 要求と結果 |
| --- | --- |
| `GET /skills` | 操作と引数の一覧 |
| `GET /state` | 実測 `joint1`〜`joint6`（rad）、`joint7`（m）、ドライバとゲートウェイの許可状態、サーバー時刻 |
| `GET /camera/color` | カラー JPEG。画像の ROS 時刻とサーバー受信時刻をヘッダーで返す。未取得または2秒以上更新がなければ 503 |
| `POST /arm/move` | `{"joints_rad":[0,0,0,0,0,0]}`。6軸の絶対角度。値は例であり、原点への移動指示として実行される |
| `POST /arm/pose` | `{"translation_m":[0,0,0.01],"rotation_xyzw":[0,0,0,1]}`。現在の `link6` 座標系の相対移動・相対回転。回転を省略すると姿勢維持 |
| `POST /arm/gripper` | `{"opening":0.5}`。0 が閉、1 が開 |
| `POST /arm/stop` | モカの実行中の動作をキャンセルし許可を解除 |
| `POST /motion/enable`・`/motion/disable` | ゲートウェイの動作許可。起動時は OFF |
| `POST /vision/recognize` | `{"model":"sam3","labels":["box","bottle"]}`。新鮮なカラー JPEG で物体を検出し、操作 ID を返す。モデルは `sam3` または `yoloe`（既定は `sam3`） |
| `GET /results/{id}` | 処理中は 202。完了時は結果と監査記録を返す |

## 起動済みゲートウェイの管理

開発ホストでは `piper-moka-gateway` コンテナが ROS ドメイン 12 で待ち受ける。永続ボリューム `piper-moka-state` 内の `/var/lib/moka/token` と `/var/lib/moka/audit.jsonl` にトークンと監査が残る。モカへのトークン登録は、運用者が Vault で行う。ゲートウェイのイメージ定義は `docker/dockerfile.moka`。

## CPU 版 Docker での起動

既存の ROS ワークスペースで `start_single_moveit_piper_action.launch.py` の更新版ドライバと MoveIt の `move_group` を起動する。同じ ROS ドメインの `/move_action` と `/joint_states` をゲートウェイが使う。ゲートウェイの起動はドライバや MoveIt の起動を伴わない。

認識サーバーは CPU モードで動かし、ホストのループバックに公開する。ゲートウェイは既存の `segment_overlay.SegmentService/SegmentImage` を呼ぶ。SAM3 の既定接続先は `127.0.0.1:50051`。YOLOE は同じ gRPC 契約を提供するサーバーまたはアダプタを起動し、実際の `127.0.0.1:ポート` を `MOKA_YOLOE_ENDPOINT` に指定する。`GET /state` の `recognition_models` は設定済みモデルごとの接続状況を示す。

認識結果には検出件数、推論時間、画像サイズ、対象ラベル、矩形と中心のピクセル座標、信頼度を含む。監査には使用モデル、対象ラベル、フレーム時刻、結果を残す。質問応答などの Gemma 利用は iPhone または PC 側で行う。

リポジトリのルートからゲートウェイイメージをビルドする。

```bash
context="$(mktemp -d -t moka-image.XXXXXX)"
mkdir -p "$context/src/sam3_bridge/scripts"
cp -a src/piper "$context/src/piper"
cp src/sam3_bridge/scripts/segment_overlay.proto "$context/src/sam3_bridge/scripts/"
docker build -f docker/dockerfile.moka -t piper-moka-gateway:humble "$context"
rm -r -- "$context"
```

起動時はホストネットワークを使い、永続ボリュームを `/var/lib/moka` にマウントする。トークンファイルは作成済みの32文字以上の ASCII 文字列を使う。`MOKA_BIND` の既定は `127.0.0.1`。モカと接続するホストでは実際の Tailscale IPv4 を指定する。

```bash
docker run -d --name piper-moka-gateway --restart unless-stopped \
  --network host --ipc host -e "MOKA_BIND=$(tailscale ip -4)" \
  -e ROS_DOMAIN_ID=12 -e RMW_IMPLEMENTATION=rmw_fastrtps_cpp \
  -v piper-moka-state:/var/lib/moka piper-moka-gateway:humble
```

監査ファイルは JSON Lines 形式。JPEG は `X-Moka-Audit-Id` で照合できる。結果の HTTP 取得は直近128件まで。

モカは単発の MoveIt 目標を送る。iPhone の有線 USB・SSH・ブラウザ側はそれぞれの入口を使う。停止は MoveIt のキャンセルとドライバの実測位置保持を使うため、Piper 側の保持が実機で確認できるまでは実動作を監督下で検証する。
