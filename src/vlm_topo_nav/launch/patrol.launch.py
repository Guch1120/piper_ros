"""巡回走行: patrol (+ 必要なら SAM3 のブリッジは別に起動しておく)。

  ros2 launch vlm_topo_nav patrol.launch.py map_name:=lab3f scan_yaw_offset:=0.0 speed:=0.5
  別の端末で: ros2 run vlm_topo_nav patrol_cli      (go 3 10 22 ...)

前提: kobuki_node (/odom)、URG (/scan)、keyop (割り込み用)。目印の確認をするなら、RealSense、SAM3 のサーバとブリッジも。
map_builder とは同時に動かさない (どちらも /object_name_list を使う)。
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    cfg = os.path.join(get_package_share_directory('vlm_topo_nav'), 'config', 'patrol.yaml')
    args = ['map_name', 'map_path', 'speed', 'scan_yaw_offset', 'loop', 'check_landmarks',
            'require_scan_coverage']
    defaults = {'map_name': '', 'map_path': '', 'speed': '0.5', 'scan_yaw_offset': '0.0',
                'loop': 'false', 'check_landmarks': 'stopped+passive',
                'require_scan_coverage': 'true'}
    return LaunchDescription(
        [DeclareLaunchArgument('config', default_value=cfg)] +
        [DeclareLaunchArgument(a, default_value=defaults[a]) for a in args] +
        [Node(package='vlm_topo_nav', executable='patrol', name='vlm_topo_patrol', output='screen',
              parameters=[LaunchConfiguration('config'),
                          {a: LaunchConfiguration(a) for a in args}])])
