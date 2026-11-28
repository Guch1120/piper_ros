from glob import glob

from setuptools import setup

package_name = 'vlm_agent'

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
    description='VLM (upper layer) + primitive skills (lower layer)',
    license='Apache-2.0',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'agent_node = vlm_agent.agent_node:main',
            'skill_server = vlm_agent.skill_server:main',
            'operator_cli = vlm_agent.operator_cli:main',
        ],
    },
)
