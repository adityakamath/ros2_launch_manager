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

"""Build the real node; skipped without ROS."""

import pytest

rclpy = pytest.importorskip('rclpy')


def test_node_builds_with_guards_hooks_and_upload(tmp_path):
    from ros2_launch_manager.node import LaunchManagerNode

    values = {'entries': ['a'], 'a.command': ['true'], 'a.options': ['m'],
              'a.m.dirs_in': str(tmp_path), 'a.m.upload.files': ['f'], 'a.guards': ['g'],
              'a.before_stop': ['h'], 'hooks': ['h'], 'h.service': '/x', 'guards': ['g'],
              'g.source': 'command', 'g.command': ['true']}
    args = ['--ros-args']
    for name, value in values.items():
        args += ['-p', f'{name}:={value}']
    rclpy.init(args=args)
    try:
        node = LaunchManagerNode()
        node.publish()
        assert node.read_guard('g') == ('ok', 0)
        node.destroy_node()
    finally:
        rclpy.shutdown()


def test_relative_names_follow_the_namespace():
    from ros2_launch_manager.node import LaunchManagerNode

    rclpy.init(args=['--ros-args', '-r', '__ns:=/robot1', '-p', "entries:=['a', 'b']",
                     '-p', "a.command:=['true']", '-p', 'a.ready_node:=controller_manager',
                     '-p', "b.command:=['true']", '-p', 'b.ready_node:=/shared/driver'])
    try:
        node = LaunchManagerNode()
        entries = node.config.entries
        assert entries['a'].ready_node == '/robot1/controller_manager'
        assert entries['b'].ready_node == '/shared/driver'
        assert node.manager.namespace == 'robot1'
        assert node.manager.log_dir.endswith('robot1/launch_manager')
        node.destroy_node()
    finally:
        rclpy.shutdown()
