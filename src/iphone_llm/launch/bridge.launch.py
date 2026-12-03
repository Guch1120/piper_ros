import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    default_cfg = os.path.join(
        get_package_share_directory('iphone_llm'), 'config', 'iphone_llm.yaml')
    return LaunchDescription([
        DeclareLaunchArgument('config', default_value=default_cfg),
        DeclareLaunchArgument('image_topic', default_value=''),
        DeclareLaunchArgument('image_topic_type', default_value='auto'),
        DeclareLaunchArgument('max_tokens', default_value='512'),
        # コンテナ内で動かし、USB 転送はホストで張る場合は false
        # (docker/scripts/iphone-usb-forward.bash)
        DeclareLaunchArgument('manage_usb_forward', default_value='true'),
        Node(
            package='iphone_llm', executable='bridge_node',
            name='iphone_llm_bridge', output='screen',
            parameters=[LaunchConfiguration('config'),
                        {'image_topic': LaunchConfiguration('image_topic'),
                         'image_topic_type': LaunchConfiguration('image_topic_type'),
                         'max_tokens': ParameterValue(LaunchConfiguration('max_tokens'), value_type=int),
                         'manage_usb_forward': ParameterValue(
                             LaunchConfiguration('manage_usb_forward'), value_type=bool)}],
        ),
    ])
