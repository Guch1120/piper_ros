from glob import glob

from setuptools import setup

package_name = 'vlm_topo_nav'

setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
        ('share/' + package_name + '/launch', glob('launch/*.py')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='Guch1120',
    maintainer_email='e1x22089@oit.ac.jp',
    description='Topological navigation with a VLM and SAM3',
    license='Apache-2.0',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'map_builder = vlm_topo_nav.map_builder:main',
            'builder_cli = vlm_topo_nav.builder_cli:main',
            'patrol = vlm_topo_nav.patrol:main',
            'patrol_cli = vlm_topo_nav.patrol_cli:main',
        ],
    },
)
