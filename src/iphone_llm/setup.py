from glob import glob

from setuptools import find_packages, setup

package_name = 'iphone_llm'

setup(
    name=package_name,
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='root',
    maintainer_email='root@todo.todo',
    description='ROS 2 bridge to the iPhone local LLM server over USB.',
    license='Apache-2.0',
    entry_points={
        'console_scripts': [
            'bridge_node = iphone_llm.bridge_node:main',
        ],
    },
)
