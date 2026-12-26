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
Install the manager as a service that starts with the computer, or stop what it runs.

Linux writes a systemd unit (needs root). macOS writes a LaunchAgent (starts at login).
"""

import argparse
import getpass
import os
import plistlib
import shlex
import subprocess
import sys

NAME = 'ros2-launch-manager'
# Settings of ROS and of the common middlewares that a service does not inherit.
ENVIRONMENT = (
    'RMW_IMPLEMENTATION', 'ROS_DOMAIN_ID', 'ROS_LOG_DIR', 'ROS_AUTOMATIC_DISCOVERY_RANGE',
    'ROS_STATIC_PEERS', 'ROS_LOCALHOST_ONLY', 'CYCLONEDDS_URI',
    'FASTRTPS_DEFAULT_PROFILES_FILE', 'FASTDDS_DEFAULT_PROFILES_FILE',
    'ZENOH_ROUTER_CONFIG_URI', 'ZENOH_SESSION_CONFIG_URI', 'ZENOH_CONFIG_OVERRIDE')


def unit_path(name):
    return f'/etc/systemd/system/{name}.service'


def agent_path(name):
    return os.path.expanduser(f'~/Library/LaunchAgents/{name}.plist')


def _manager(config, node, namespace):
    command = ['ros2', 'run', 'ros2_launch_manager', 'manager', '--ros-args',
               '--params-file', config]
    if node != 'launch_manager':
        command += ['-r', f'__node:={node}']
    if namespace:
        command += ['-r', f'__ns:=/{namespace.strip("/")}']
    return command


def systemd_unit(config, user, setups, env, node='launch_manager', namespace=''):
    """Build the text of the systemd unit."""
    source = ''.join(f'source {shlex.quote(s)} && ' for s in setups)
    run = shlex.join(_manager(config, node, namespace))
    stop = ['ros2', 'run', 'ros2_launch_manager', 'cli', 'stop-all', '--node', node]
    cli = shlex.join(stop + (['--namespace', namespace] if namespace else []))

    def quoted(command):
        # systemd reads the line before bash does: it expands $ and %.
        text = command.replace('\\', '\\\\').replace('"', '\\"')
        return '"' + text.replace('$', '$$').replace('%', '%%') + '"'

    def value(text):
        return str(text).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%')

    environment = ''.join(f'Environment="{k}={value(v)}"\n' for k, v in env.items())
    return f"""[Unit]
Description=ROS 2 launch manager
After=network-online.target
Wants=network-online.target

[Service]
User={user}
{environment}ExecStart=/bin/bash -c {quoted(source + 'exec ' + run)}
ExecStop=-/bin/bash -c {quoted(source + cli)}
KillSignal=SIGINT
TimeoutStopSec=90
LimitRTPRIO=99
LimitMEMLOCK=infinity
Restart=on-failure

[Install]
WantedBy=multi-user.target
"""


def launch_agent(config, environ, name=NAME, env=None, node='launch_manager', namespace=''):
    """Build the property list of the macOS LaunchAgent."""
    manifest = environ.get('PIXI_PROJECT_MANIFEST')
    pixi = environ.get('PIXI_EXE')
    if not manifest or not pixi:
        sys.exit('Run this inside the Pixi environment (pixi run or pixi shell).')
    # No shell in this chain: macOS drops library path variables in system shells.
    command = [pixi, 'run', '--manifest-path', manifest]
    if environ.get('PIXI_ENVIRONMENT_NAME', 'default') != 'default':
        command += ['-e', environ['PIXI_ENVIRONMENT_NAME']]
    log = os.path.expanduser(f'~/Library/Logs/{name}.log')
    return plistlib.dumps({
        'Label': name, 'ProgramArguments': command + _manager(config, node, namespace),
        'EnvironmentVariables': env or {},
        'RunAtLoad': True, 'KeepAlive': {'SuccessfulExit': False}, 'ExitTimeOut': 90,
        'StandardOutPath': log, 'StandardErrorPath': log}).decode()


def install(args):
    config = os.path.abspath(os.path.expanduser(args.config))
    if not os.path.exists(config):
        sys.exit(f'No such file: {config}')
    if args.namespace and args.name == NAME:  # One service for each namespace.
        args.name = f'{NAME}-{args.namespace.strip("/").replace("/", "-")}'
    env = {k: os.environ[k] for k in ENVIRONMENT if k in os.environ}
    env.update(pair.split('=', 1) for pair in args.env or [])
    if sys.platform == 'darwin':
        path = agent_path(args.name)
        text = launch_agent(config, os.environ, args.name, env, args.node, args.namespace)
        commands = [['launchctl', 'bootstrap', f'gui/{os.getuid()}', path]]
    elif sys.platform.startswith('linux'):
        from ament_index_python.packages import get_package_prefix
        workspace = os.path.join(
            os.path.dirname(get_package_prefix('ros2_launch_manager')), 'setup.bash')
        setups = args.setup or [f'/opt/ros/{os.environ["ROS_DISTRO"]}/setup.bash', workspace]
        path = unit_path(args.name)
        user = args.user or os.environ.get('SUDO_USER') or getpass.getuser()
        text = systemd_unit(config, user, setups, env, args.node, args.namespace)
        commands = [['systemctl', 'daemon-reload'],
                    ['systemctl', 'enable', '--now', f'{args.name}.service']]
    else:
        sys.exit('Boot install supports Linux and macOS. Run the manager directly.')
    if args.dry_run:
        print(f'# {path}\n{text}')
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as stream:
            stream.write(text)
    except PermissionError:
        sys.exit(f'No permission to write {path}. Run again with sudo -E, or use --dry-run.')
    for command in commands:
        subprocess.run(command, check=True)
    print(f'Installed {path}')


def uninstall(args):
    if args.namespace and args.name == NAME:
        args.name = f'{NAME}-{args.namespace.strip("/").replace("/", "-")}'
    if sys.platform == 'darwin':
        path = agent_path(args.name)
        subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{args.name}'], check=False)
    else:
        path = unit_path(args.name)
        subprocess.run(['systemctl', 'disable', '--now', f'{args.name}.service'], check=False)
    if os.path.exists(path):
        os.unlink(path)
        print(f'Removed {path}')


def stop_all(args):
    """Ask the running manager to stop, hooks first, and wait for it."""
    import rclpy
    from diagnostic_msgs.msg import DiagnosticArray
    from std_srvs.srv import Trigger

    rclpy.init()
    node = rclpy.create_node('launch_manager_cli', namespace=args.namespace)
    states = []
    node.create_subscription(DiagnosticArray, f'{args.node}/state', states.append, 1)
    client = node.create_client(Trigger, f'{args.node}/stop')
    if client.wait_for_service(timeout_sec=5):
        rclpy.spin_until_future_complete(node, client.call_async(Trigger.Request()), None, 5)
        end = node.get_clock().now().nanoseconds + int(75e9)
        states.clear()
        while node.get_clock().now().nanoseconds < end:
            rclpy.spin_once(node, timeout_sec=0.5)
            if states and not any(s.message in ('starting', 'running', 'stopping')
                                  for s in states[-1].status if s.hardware_id == 'entry'):
                break
    node.destroy_node()
    rclpy.shutdown()


def flatten(data, prefix=''):
    """Turn a nested parameter section into {dotted name: value}."""
    flat = {}
    for key, value in data.items():
        name = f'{prefix}{key}'
        if isinstance(value, dict):
            flat.update(flatten(value, f'{name}.'))
        else:
            flat[name] = value
    return flat


def check(args):
    """Read a parameter file as the manager does, without starting anything."""
    import yaml

    from . import plugins
    from .config import ConfigError, load

    with open(args.config) as stream:
        data = yaml.safe_load(stream) or {}
    section = next((v['ros__parameters'] for v in data.values()
                    if isinstance(v, dict) and 'ros__parameters' in v), None)
    if section is None:
        sys.exit('No ros__parameters section in the file')
    try:
        config = load(flatten(section), plugins.names('guards'), plugins.names('hooks'))
    except ConfigError as error:
        sys.exit(f'config error: {error}')
    print(f'ok: {", ".join(config.entries)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    commands = parser.add_subparsers(required=True)
    add = commands.add_parser('install', help='start the manager with the computer')
    add.add_argument('--config', required=True, help='parameter file of the manager')
    add.add_argument('--user', help='Linux: the user the service runs as')
    add.add_argument('--setup', action='append', help='Linux: setup.bash to source, in order')
    add.add_argument('--env', action='append', help='KEY=VALUE for the service, repeatable')
    add.add_argument('--dry-run', action='store_true', help='show the file, change nothing')
    add.set_defaults(run=install)
    test = commands.add_parser('check', help='check a parameter file, start nothing')
    test.add_argument('--config', required=True, help='parameter file of the manager')
    test.set_defaults(run=check)
    remove = commands.add_parser('uninstall', help='remove the service')
    remove.set_defaults(run=uninstall)
    stop = commands.add_parser('stop-all', help='stop whatever the manager runs')
    stop.set_defaults(run=stop_all)
    for command in (add, remove):
        command.add_argument('--name', default=NAME, help='name of the service')
    remove.add_argument('--namespace', default='', help='namespace of the manager')
    for command in (add, stop):
        command.add_argument('--node', default='launch_manager', help='node name of the manager')
        command.add_argument('--namespace', default='', help='namespace of the manager')
    args = parser.parse_args()
    args.run(args)


if __name__ == '__main__':
    main()
