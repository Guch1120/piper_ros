"""上位層 (vlm_agent) と下位層 (vlm_skill_server) を起動する。

iphone_llm ブリッジ・move_group・SAM3 ブリッジ・Kobuki は別途起動しておく。
  ros2 launch vlm_agent vlm_agent.launch.py mode:=dry_run
  ros2 launch vlm_agent vlm_agent.launch.py with_bridge:=true   # iphone_llm ブリッジも起動
ブリッジはコンテナ内で動かし、USB 転送はホストで張る (docker/scripts/iphone-usb-forward.bash)。
コンテナ内で転送も張る場合は usb_forward:=true。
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
    cfg = os.path.join(get_package_share_directory('vlm_agent'), 'config', 'vlm_agent.yaml')
    config = LaunchConfiguration('config')
    return LaunchDescription([
        DeclareLaunchArgument('config', default_value=cfg),
        DeclareLaunchArgument('mode', default_value='confirm',
                              description='dry_run | confirm | auto'),
        DeclareLaunchArgument('image_topic', default_value='/camera/camera/color/image_raw'),
        DeclareLaunchArgument('with_skill_server', default_value='true'),
        DeclareLaunchArgument('with_bridge', default_value='false'),
        DeclareLaunchArgument('usb_forward', default_value='false'),
        Node(package='vlm_agent', executable='agent_node', name='vlm_agent', output='screen',
             parameters=[config, {'mode': LaunchConfiguration('mode'),
                                  'image_topic': LaunchConfiguration('image_topic')}]),
        Node(package='vlm_agent', executable='skill_server', name='vlm_skill_server',
             output='screen', parameters=[config],
             condition=IfCondition(LaunchConfiguration('with_skill_server'))),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(
                get_package_share_directory('iphone_llm'), 'launch', 'bridge.launch.py')),
            launch_arguments={'image_topic': LaunchConfiguration('image_topic'),
                              'manage_usb_forward': LaunchConfiguration('usb_forward')}.items(),
            condition=IfCondition(LaunchConfiguration('with_bridge'))),
    ])
