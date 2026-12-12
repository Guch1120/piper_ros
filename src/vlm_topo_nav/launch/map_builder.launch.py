"""地図作り: map_builder (+ 必要なら iphone_llm ブリッジ)。

  ros2 launch vlm_topo_nav map_builder.launch.py with_bridge:=true map_name:=lab3f
  別の端末で: ros2 run vlm_topo_nav builder_cli   (Enter で記録)

前提: kobuki_node (/odom)、RealSense、SAM3 CPU サーバ + sam3_bridge_node.py が動いていること。
vlm_agent を with_bridge:=true で起動中なら、ここでは with_bridge:=false (ブリッジは 1 つでよい)。
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    cfg = os.path.join(get_package_share_directory('vlm_topo_nav'), 'config', 'map_builder.yaml')
    return LaunchDescription([
        DeclareLaunchArgument('config', default_value=cfg),
        DeclareLaunchArgument('map_name', default_value=''),
        DeclareLaunchArgument('resume', default_value='false'),
        DeclareLaunchArgument('auto_capture', default_value='true'),
        DeclareLaunchArgument('odom_mode', default_value='topic'),   # manual: 人力 odom (台車で運び、距離を builder_cli に入れる)
        DeclareLaunchArgument('image_topic', default_value='/camera/camera/color/image_raw'),
        DeclareLaunchArgument('with_bridge', default_value='false'),
        DeclareLaunchArgument('usb_forward', default_value='false'),
        Node(package='vlm_topo_nav', executable='map_builder', name='vlm_topo_map_builder',
             output='screen',
             parameters=[LaunchConfiguration('config'),
                         {'map_name': LaunchConfiguration('map_name'),
                          'resume': LaunchConfiguration('resume'),
                          'auto_capture': LaunchConfiguration('auto_capture'),
                          'odom_mode': LaunchConfiguration('odom_mode'),
                          'image_topic': LaunchConfiguration('image_topic')}]),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(
                get_package_share_directory('iphone_llm'), 'launch', 'bridge.launch.py')),
            launch_arguments={'image_topic': LaunchConfiguration('image_topic'),
                              'manage_usb_forward': LaunchConfiguration('usb_forward')}.items(),
            condition=IfCondition(LaunchConfiguration('with_bridge'))),
    ])
