# 仮想ディスプレイ (Alienware から NUC の GUI を使う)

NUC の仮想画面 `:100` を、Xpra と SSH で Alienware のウィンドウに表示する。物理画面 `:0` とは独立していて、
ウィンドウを閉じたり通信が切れたりしても、NUC 側の GUI と ROS は動き続ける。

表示方式は 2 つあり、別々の仮想画面で動く (起動済みのウィンドウを互いに移すことはできない)。

| | デスクトップ表示 (既定、`:100`) | Seamless (`:101`) |
|---|---|---|
| 見え方 | 1 つの大きな窓の中に XFCE | アプリごとに別ウィンドウ |
| ウィンドウの移動 | 約 50 ms 遅れる | Alienware 側で処理し、ほぼ遅れなし |
| 窓の × | 切断だけ | **そのアプリを終了する** |
| 切断のしかた | 窓の × | 接続に使った端末で Ctrl+C |

## 毎日の使い方

Alienware で:

```bash
bash ~/cotyaka-display/scripts/connect-display.bash            # 有線
bash ~/cotyaka-display/scripts/connect-display.bash --remote   # Tailscale
bash ~/cotyaka-display/scripts/connect-display.bash --seamless # アプリごとのウィンドウ (--remote も併用可)
```

「NUC host」という Terminator は NUC ホストの端末で、`docker` や既存スクリプトをそのまま使える。
メニューや下のバーの端末ボタンからも、同じ NUC ホストの端末が開く。

Seamless では NUC host の端末が 1 つ開き、そこから起動した RViz や FlexBE も別ウィンドウで現れる。
端末を増やすには Terminator で Ctrl+Shift+I。すべて閉じたときは、Ctrl+C で切断して接続し直すと新しく開く。

スクリーンショット (Alienware の `~/Pictures` に保存。別の端末で実行し、接続中でも使える):

```bash
bash ~/cotyaka-display/scripts/connect-display.bash screenshot
```

Xpra のウィンドウを選んだ状態の PrtSc キーは NUC 側に送られるため、Alienware のスクリーンショットにはならない。

## 表示先の選択

| 実行方法 | 表示先 |
|---|---|
| `bash RUN-DOCKER-CONTAINER-NUC.bash` (NUC の物理画面の端末) | 物理画面。従来どおり |
| `bash RUN-DOCKER-CONTAINER-NUC.bash` (仮想画面の「NUC host」端末) | 仮想画面 (自動) |
| `bash RUN-DOCKER-CONTAINER-NUC.bash --virtual` | 仮想画面 (デスクトップ表示) |
| `bash RUN-DOCKER-CONTAINER-NUC.bash --seamless` | 仮想画面 (Seamless) |
| `bash RUN-DOCKER-CONTAINER-NUC.bash --physical` | 物理画面 |

- GUI を 1 つだけ仮想画面に出す: `PIPER_GPU=0 bash docker/display/scripts/display-exec.bash -- rviz2`
  (Kobuki は `--service oit-kobuki-ws-ros2`)。停止中のコンテナは起動しない。
- 物理・デスクトップ表示・Seamless のどれも同じコンテナを使う。片方の Terminator を閉じると、従来どおり
  **そのコンテナの ROS プロセスがすべて止まる**ので、同時には使わない。

## デスクトップ表示の見た目

GNOME 50 (Ubuntu 26.04) は Wayland 専用で Xpra では動かないため、XFCE に Ubuntu の壁紙・Yaru テーマ・左の Dock を付けている。
設定は `docker/display/xfce/`。変えたら `display-server.bash build` と `restart` で反映する。

## 初回の準備

NUC:

```bash
bash docker/display/scripts/display-server.bash build
bash docker/display/scripts/display-server.bash start
sudo cp systemd/cotyaka-display.service /etc/systemd/system/   # 自動起動
sudo systemctl daemon-reload && sudo systemctl enable --now cotyaka-display.service
```

Alienware:

```bash
scp -r cotyaka:guch1/piper_ros/docker/display ~/cotyaka-display
bash ~/cotyaka-display/scripts/connect-display.bash build
```

## 操作と診断 (NUC)

`display-server.bash` の `start` / `stop` / `restart` / `status` / `logs` / `screenshot` / `terminal`。
`stop` と `restart` では仮想画面上の GUI が終了する。非 GUI の ROS ノードと他のコンテナには影響しない。

- Seamless 側は `display-server.bash --seamless <コマンド>`。初めて接続したときに自動で起動し、`stop` するまで動き続ける。
- 仮想画面の中の端末から `stop` / `restart` を実行しない (その端末ごと止まるため)。SSH から実行する。
- 自動起動をやめる: `sudo systemctl disable --now cotyaka-display.service`
- パスワード: NUC の `~/.config/cotyaka/display/password` (自動生成。接続時に SSH で取得する)
- ポート: 14600 (`127.0.0.1` のみ)

## メモリの記録

普段の開発を長期試験とし、NUC の仮想画面のメモリを 10 分ごとに記録する (cron。読み取りだけで負荷はほぼない)。

```bash
bash docker/display/scripts/measure-display.bash report      # 集計 (24 時間以上の記録で判定)
bash docker/display/scripts/measure-display.bash install     # 記録を始める
bash docker/display/scripts/measure-display.bash uninstall   # 記録を止める (記録は残る)
```

## 遅いと感じるとき

Xpra が画面の更新をまとめて送る待ち時間を、次の 2 つで短くしている。変えるときは
`XPRA_BATCH_MAX_DELAY=40 bash docker/display/scripts/display-server.bash restart` のように指定する。

| 設定 | 値 | 大きく / 小さくすると |
|---|---|---|
| `XPRA_REFRESH_RATE` | 60 | 小さくすると通信量と CPU 使用率が減る |
| `XPRA_BATCH_MAX_DELAY` | 20 (ms) | 大きくすると通信量と CPU 使用率が減り、動きは粗くなる |

カーソルは Alienware 側で描かれるため、ウィンドウの移動ではカーソルとのずれが少し残る (Desktop モードの性質)。

## Xpra の更新

Xpra 7.0.3 を使っている。7.0 には既知の脆弱性があるが、公式の apt には 7.0 までしかない (2026-12-26 時点) ため、
`docker/display/Dockerfile` で公式のソースからパッケージを作っている (初回の build は数分かかる)。
`entrypoint.bash` の `--rfb-upgrade=no` などの無効化は、修正版でも外さないこと。

更新するとき:

1. https://xpra.org/src/ から新しい版の `.tar.xz` と `.gpg` を取り、https://xpra.org/xpra.asc の鍵で署名を確認する。
2. `Dockerfile` の `XPRA_VERSION` と `XPRA_SHA256`、`compose.server.yml` と `scripts/connect-display.bash` のイメージのタグを変える。
3. NUC で両方のイメージを build し、クライアントは Alienware に送る。

```bash
bash docker/display/scripts/display-server.bash build
bash docker/display/scripts/connect-display.bash build
docker save cotyaka-display-client:7.0.3 | gzip -1 | ssh alienware 'gunzip | docker load'
scp docker/display/scripts/connect-display.bash alienware:cotyaka-display/scripts/
bash docker/display/scripts/display-server.bash restart
bash docker/display/scripts/display-server.bash --seamless restart
```
