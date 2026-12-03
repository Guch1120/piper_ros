from setuptools import setup

setup(
    name='moka_gateway',
    version='0.1.0',
    packages=['moka_gateway'],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/moka_gateway']),
        ('share/moka_gateway', ['package.xml']),
    ],
    install_requires=['setuptools'],
    description='モカ用 Piper・Kobuki ゲートウェイ',
    maintainer='Piper ROS maintainers',
    maintainer_email='root@todo.todo',
    license='Apache-2.0',
    entry_points={'console_scripts': ['moka_gateway = moka_gateway.moka_gateway:main']},
)
