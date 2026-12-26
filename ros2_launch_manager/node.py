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

"""
The ROS interface, with standard types only.

~/<entry>   std_srvs/SetBool            true starts, false stops
~/stop      std_srvs/Trigger            stops whatever runs
~/state     diagnostic_msgs/DiagnosticArray: one status per entry and per guard
~/upload    std_msgs/UInt8MultiArray, only when an option takes uploads
Options are the parameters <entry>.<option>.value.
"""

import os
import signal
import sys
import time

from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from rcl_interfaces.msg import ParameterDescriptor, ParameterType, SetParametersResult
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
from std_msgs.msg import Bool, UInt8MultiArray
from std_srvs.srv import SetBool, Trigger

from . import plugins
from .config import ConfigError, load
from .manager import Manager
from .upload import Uploads

LEVELS = {'ok': DiagnosticStatus.OK, 'warn': DiagnosticStatus.WARN,
          'block': DiagnosticStatus.ERROR, 'unknown': DiagnosticStatus.STALE}


class LaunchManagerNode(Node):

    def __init__(self):
        super().__init__('launch_manager', automatically_declare_parameters_from_overrides=True)
        params = {name: p.value for name, p in self.get_parameters_by_prefix('').items()}
        self.config = load(params, plugins.names('guards'), plugins.names('hooks'))
        # One log folder for each manager, so managers in two namespaces keep apart.
        log_dir = os.path.expanduser(os.path.expandvars(self.config.log_dir)) or os.path.join(
            os.environ.get('ROS_LOG_DIR') or os.path.expanduser('~/.ros/log'),
            *self.get_fully_qualified_name().strip('/').split('/'))
        for entry in self.config.entries.values():
            if entry.ready_node:  # A relative name is in the namespace of the manager.
                entry.ready_node = self.full_name(entry.ready_node)
        self.manager = Manager(
            self.config, log_dir, self.read_guard, self.run_hook, self.graph_names,
            self.get_namespace())

        for entry in self.config.entries.values():
            for option in entry.options:
                name = f'{entry.name}.{option.name}.value'
                if not self.has_parameter(name):
                    self.declare_parameter(name, option.default)
                self.set_descriptor(name, ParameterDescriptor(
                    name=name, type=ParameterType.PARAMETER_STRING,
                    description=f'Chosen {option.name} of {entry.name}: a choice, or empty'))
        self.add_on_set_parameters_callback(self.check_parameters)

        self.hook_calls = {
            h.name: plugins.factory('hooks', h.type)(h, self)
            for h in self.config.hooks.values()}
        self.guard_reads = {
            g.name: plugins.factory('guards', g.source)(g, self)
            for g in self.config.guards.values()}
        self.upload_message = ''
        if any(o.upload_files for e in self.config.entries.values() for o in e.options):
            self.uploads = Uploads(self.config)
            self.create_subscription(UInt8MultiArray, '~/upload', self.receive, 10)

        self.edges = {}
        for entry in self.config.entries.values():
            self.create_service(
                SetBool, f'~/{entry.name}',
                lambda req, res, n=entry.name: self.switch(n, req, res))
            for topic, on in ((entry.start_topic, True), (entry.stop_topic, False)):
                if topic:
                    self.create_subscription(
                        Bool, topic,
                        lambda m, n=entry.name, o=on, t=topic: self.trigger(n, o, t, m.data), 10)
        self.create_service(Trigger, '~/stop', self.stop_all)
        self.state = self.create_publisher(DiagnosticArray, '~/state', 1)
        self.last_tick = 0.0
        self.autostart = [e.name for e in self.config.entries.values() if e.autostart]
        self.born = time.monotonic()

    def check_parameters(self, parameters):
        """Only option values may change, and only to a listed choice."""
        for p in parameters:
            parts = p.name.split('.')
            entry = self.config.entries.get(parts[0])
            option = next((o for o in entry.options if o.name == parts[1]), None) \
                if entry and len(parts) == 3 and parts[2] == 'value' else None
            if not option:
                return SetParametersResult(successful=False, reason=f'{p.name} is read only')
            if p.value != '' and p.value not in option.values():
                return SetParametersResult(
                    successful=False, reason=f'{p.value!r} is not a choice for {p.name}')
        return SetParametersResult(successful=True)

    def chosen(self, name):
        return {o.name: self.get_parameter(f'{name}.{o.name}.value').value
                for o in self.config.entries[name].options}

    def full_name(self, name):
        return name if name.startswith('/') else f'{self.get_namespace().rstrip("/")}/{name}'

    def graph_names(self):
        """Full names of the nodes on the graph."""
        return {f'{namespace.rstrip("/")}/{name}'
                for name, namespace in self.get_node_names_and_namespaces()}

    def read_guard(self, name):
        try:
            return self.guard_reads[name]()
        except Exception as error:  # A faulty plug-in must not stop the manager.
            self.get_logger().error(f'guard {name}: {error}', throttle_duration_sec=60.0)
            return 'unknown', None

    def run_hook(self, name):
        """Run a hook. Runs outside the spinning thread."""
        try:
            ok = self.hook_calls[name]()
        except Exception as error:
            self.get_logger().error(f'hook {name}: {error}')
            return False
        if not ok:
            self.get_logger().warning(f'hook {name} failed')
        return ok

    def receive(self, message):
        label = message.layout.dim[0].label if message.layout.dim else ''
        ok, self.upload_message = self.uploads.receive(label, bytes(message.data))
        self.get_logger().info(f'upload: {self.upload_message}')
        self.publish()

    def switch(self, name, request, response):
        if request.data:
            response.success, response.message = self.manager.start(name, self.chosen(name))
        else:
            response.success, response.message = self.manager.stop(name)
        self.get_logger().info(f'{name} {request.data}: {response.message}')
        self.publish()
        return response

    def stop_all(self, _, response):
        response.success, response.message = self.manager.stop()
        self.publish()
        return response

    def trigger(self, name, on, topic, value):
        """Start or stop when a Bool topic changes from false to true."""
        rising = value and self.edges.get(topic) is False
        self.edges[topic] = value
        if not rising:
            return
        ok, message = (self.manager.start(name, self.chosen(name)) if on
                       else self.manager.stop(name))
        self.get_logger().info(f'trigger {topic}: {message}')

    def step(self):
        """Run from the main loop: once a second, look and report."""
        now = time.monotonic()
        if now - self.last_tick < self.config.state_period:
            return
        self.last_tick = now
        if self.autostart and now - self.born > 3.0:  # Let the ROS graph fill first.
            name = self.autostart.pop(0)
            self.get_logger().info(f'autostart: {self.manager.start(name, self.chosen(name))[1]}')
        self.manager.tick()
        self.publish()

    def publish(self):
        message = DiagnosticArray()
        message.header.stamp = self.get_clock().now().to_msg()
        if self.upload_message:
            message.status.append(DiagnosticStatus(
                name='upload', hardware_id='upload', message=self.upload_message))
        for name, entry in self.config.entries.items():
            state = self.manager.state(name)
            why = self.manager.failed.get(name, '')
            values = [KeyValue(key='state', value=state)]
            for option in entry.options:
                chosen = self.chosen(name)[option.name]
                values.append(KeyValue(key=f'value:{option.name}', value=chosen))
                values += [KeyValue(key=f'choice:{option.name}', value=v) for v in option.values()]
            values.append(KeyValue(key='group', value=entry.group))
            if state == 'external' and entry.stop_external:
                values.append(KeyValue(key='stoppable', value='true'))
            active = self.manager.active.get(name)
            if active:
                values.append(KeyValue(key='log', value=active.log))
                values += [KeyValue(key=f'running:{k}', value=v) for k, v in active.values.items()]
            message.status.append(DiagnosticStatus(
                level=DiagnosticStatus.ERROR if why else DiagnosticStatus.OK,
                name=name, hardware_id='entry', message=why or state, values=values))
        for name, rule in self.config.guards.items():
            rule.data.clear()  # A read that fails must not leave old fields.
            level, value = self.read_guard(name)
            message.status.append(DiagnosticStatus(
                level=LEVELS[level], name=name, hardware_id='guard', message=level,
                values=[KeyValue(key='value', value='' if value is None else str(value)),
                        KeyValue(key='on_unknown', value=rule.on_unknown)]
                + [KeyValue(key=f'data:{k}', value=str(v)) for k, v in rule.data.items()]))
        self.state.publish(message)


def main():
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    try:
        node = LaunchManagerNode()
    except ConfigError as error:
        sys.exit(f'launch_manager: config error: {error}')
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    quit_asked = []
    # Handle the signals here, so that the stop hooks can still call services.
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: quit_asked.append(True))
    try:
        while not quit_asked:
            executor.spin_once(timeout_sec=0.1)
            node.step()
        node.manager.stop()
        end = time.monotonic() + 60
        while node.manager.active and time.monotonic() < end:
            executor.spin_once(timeout_sec=0.1)
            node.step()
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
