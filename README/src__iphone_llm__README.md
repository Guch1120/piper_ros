> このファイルは `src/iphone_llm/`(ROS 2 パッケージ iphone_llm) の README です(元の場所: `src/iphone_llm/README.md`)。

# iphone_llm

USB 接続した iPhone(`Local_LLM_by_using_MobilePhone` アプリ、OpenAI 互換サーバ)を
推論サーバとして使う ROS 2 ブリッジ。トピックで投げたプロンプトを iPhone で推論し、結果をトピックで返す。

## 準備
1. iPhone をUSB接続・信頼、アプリをフォアグラウンドで起動しモデルをロード。
2. `pymobiledevice3`(または `iproxy`)をインストール。ブリッジが `127.0.0.1:8080 -> iPhone:8080` の転送を自動で張る(`manage_usb_forward:=false` で無効化)。
3. API キー(アプリの Settings 画面)を次のいずれかで渡す:
   `api_key` パラメータ / 環境変数 `IPHONE_LLM_API_KEY` / ファイル `~/.config/iphone-local-ai/api-key`(chmod 600)。
   キーはリポジトリにコミットしないこと。

## 起動
```bash
colcon build --packages-select iphone_llm && source install/setup.bash
ros2 launch iphone_llm bridge.launch.py                       # テキストのみ
ros2 launch iphone_llm bridge.launch.py image_topic:=/camera/color/image_raw max_tokens:=512
```
コンテナ内で動かす場合は USB/usbmuxd がコンテナから見えること(または `manage_usb_forward:=false` +
ホストで転送し `base_url` を指定。`--network host` 推奨)。

## 画像推論
画像トピックが設定されていれば、リクエストには既定で最新フレームが添付される(JPEG 化・縮小は `max_width`/`jpeg_quality`)。
raw(`sensor_msgs/Image`)と compressed(`CompressedImage`)の両方に対応し、型は `auto` で自動判定。

画像トピック・最大トークン数は 3 通りで変えられる:
1. 起動時: `ros2 launch iphone_llm bridge.launch.py image_topic:=/my/image max_tokens:=1024`(または yaml)
2. 実行時: `ros2 param set /iphone_llm_bridge image_topic /other/image` / `... max_tokens 2048`
3. リクエストごと: JSON の `image_topic` / `max_tokens` / `max_width` / `use_image:false`(その場だけテキストのみ)

```bash
ros2 topic pub --once /iphone_llm/request std_msgs/msg/String \
  "{data: '{\"prompt\": \"何が写っていますか?\", \"image_topic\": \"/camera/color/image_raw\", \"max_tokens\": 256}'}"
```
未購読のトピックは初回リクエスト時に購読し、最初のフレームを `image_wait_timeout` 秒待つ。
注意: 画像入力は llama.cpp 側(`.gguf` + `mmproj`)のモデルをアプリでロードしている場合のみ使える。

## トピック
| トピック | 型 | 方向 | 内容 |
|---|---|---|---|
| `/iphone_llm/request` | std_msgs/String | 入力 | プレーンテキスト、または JSON `{"prompt","system","image_topic","use_image","max_tokens","max_width","temperature","id"}` |
| `/iphone_llm/response` | std_msgs/String | 出力 | JSON `{ok, id, prompt, content, model, finish_reason, usage, elapsed_sec}`(失敗時 `ok:false, error`) |
| `/iphone_llm/content` | std_msgs/String | 出力 | 応答テキストのみ |
| `/iphone_llm/status` | std_msgs/String | 出力(latched) | iPhone への接続状態(変化時のみ) |

推論中に届いた要求は破棄され `ok:false, error:"busy..."` が返る。

```bash
ros2 topic pub --once /iphone_llm/request std_msgs/msg/String "{data: 'こんにちは'}"
ros2 topic echo /iphone_llm/content
```
