#!/bin/bash
# vlm_agent (VLM 上位層 + プリミティブ動作の下位層) と iphone_llm ブリッジのセットアップ。
# piper-humble-dev コンテナ内で、ワークスペースのルート (/ros2_ws) から実行する
# (setup_all.bash から呼ばれる。単体でも可: bash setup/vlm_agent.bash)。
#
# MoveIt (moveit_msgs) と sam3_bridge は setup/piper.bash 側で入る/ビルドされる前提。
# GPU の有無に関係なく動く (画像処理は Pillow のみ。cv2 / torch は使わない)。
set -e
cd "$(dirname "${BASH_SOURCE[0]}")/.."

echo "vlm_agent / iphone_llm の依存関係をインストールします..."
apt-get update
apt-get install -y python3-pil python3-requests
# SAM3 CPU 版の ROS ブリッジ (sam3/grpc_sam3/ros2/sam3_bridge_node.py、detect が使う) 用。
# apt の python3-grpcio 1.30 は rclpy と同じプロセスで insecure_channel() を作ると固まるため、
# pip の新しい grpcio を入れる (GPU 機では setup/sam3.bash が同じことをしている)。
# grpcio は protobuf に依存しないので、ROS 側の protobuf 3.12 はそのまま。
python3 -m pip install --no-cache-dir "grpcio>=1.60,<2"
# 新しいコンテナで単体実行された場合 (setup/piper.bash 未実行) に備える
if [ ! -f /etc/ros/rosdep/sources.list.d/20-default.list ]; then
    rosdep init
fi
if [ ! -d "$HOME/.ros/rosdep/sources.cache" ]; then
    rosdep update
fi
# --ignore-src は --from-paths に含めたソースだけを除外するので、
# vlm_agent が依存するワークスペース内の sam3_bridge も列挙する
rosdep install -i --from-paths \
    src/sam3_bridge \
    src/vlm_agent_interfaces \
    src/vlm_agent \
    src/iphone_llm \
    src/vlm_topo_nav \
    --rosdistro humble -y --ignore-src

echo "vlm_agent と vlm_topo_nav をビルドします (依存する sam3_bridge / iphone_llm / vlm_agent_interfaces も含む)..."
source /opt/ros/humble/setup.bash
colcon build --symlink-install --packages-up-to vlm_agent vlm_topo_nav

echo "確認..."
source install/setup.bash
python3 - <<'PY'
import PIL, requests
from vlm_agent import core
from vlm_agent_interfaces.action import ExecuteSkill
from iphone_llm.bridge_node import _to_jpeg
from vlm_topo_nav import graph, labeling
print("[OK] Pillow", PIL.__version__, "/ requests", requests.__version__)
print("[OK] vlm_agent, vlm_agent_interfaces, iphone_llm, vlm_topo_nav import")
PY
echo "vlm_agent のセットアップ完了"
