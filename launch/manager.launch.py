# Copyright 2026 Aditya Kamath
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Run the manager: ros2 launch ros2_launch_manager manager.launch.py config_file:=my.yaml."""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('config_file', description='Parameter file of the manager'),
        DeclareLaunchArgument(
            'namespace', default_value='', description='Namespace of the manager'),
        Node(
            package='ros2_launch_manager',
            executable='manager',
            name='launch_manager',
            namespace=LaunchConfiguration('namespace'),
            parameters=[LaunchConfiguration('config_file')],
            output='screen',
            emulate_tty=True,
            # The manager needs time to run its hooks and to stop its launches.
            sigterm_timeout='60',
            sigkill_timeout='15',
        ),
    ])
