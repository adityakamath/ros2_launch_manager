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

import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from ros2_launch_manager import cli, external, guards
from ros2_launch_manager.config import ConfigError, load
from ros2_launch_manager.manager import Manager
from ros2_launch_manager.upload import Uploads

alive = external.alive
SLEEP = [sys.executable, '-c', 'import time; time.sleep(60)']


def params(**extra):
    base = {'entries': ['demo'], 'demo.command': SLEEP, 'demo.ready_after': 0.1,
            'demo.stop_timeout': 1.0}
    base.update({k.replace('__', '.'): v for k, v in extra.items()})
    return base


def manager(tmp_path, run_hook=lambda name: True, /, **extra):
    config = load(params(**extra))
    return Manager(config, str(tmp_path), lambda n: guards.read_file(config.guards[n]),
                   run_hook, lambda: [])


def until(m, state, timeout=40.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        m.tick()
        if m.state('demo') == state:
            return True
        time.sleep(0.05)
    return False


def test_start_and_stop(tmp_path):
    ran = []
    m = manager(tmp_path, lambda n: ran.append(n) or True,
                hooks=['estop'], estop__service='/estop', demo__before_stop=['estop'])
    assert m.start('demo', {})[0]
    assert until(m, 'running')
    assert m.start('demo', {}) == (False, 'demo is running')
    assert m.stop('demo')[0]
    assert until(m, 'stopped')
    assert ran == ['estop'] and not m.failed


def test_stop_ends_a_child_that_ignores_sigint_and_its_grandchild(tmp_path):
    marker = tmp_path / 'pid'
    stubborn = (
        'import signal, subprocess, sys, time, pathlib\n'
        'signal.signal(signal.SIGINT, signal.SIG_IGN)\n'
        'p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
        f'pathlib.Path({str(marker)!r}).write_text(str(p.pid))\n'
        'time.sleep(60)\n')
    m = manager(tmp_path, demo__command=[sys.executable, '-c', stubborn])
    assert m.start('demo', {})[0]
    assert until(m, 'running')
    while not marker.exists() or not marker.read_text():
        time.sleep(0.05)
    m.stop('demo')
    assert until(m, 'stopped')
    time.sleep(0.2)
    assert not alive(int(marker.read_text()))


def test_the_launch_ends_when_the_manager_is_killed(tmp_path):
    marker = tmp_path / 'pid'
    child = (f'import os, pathlib, time; pathlib.Path({str(marker)!r})'
             '.write_text(str(os.getpid())); time.sleep(60)')
    crash = (
        'from ros2_launch_manager.config import load\n'
        'from ros2_launch_manager.manager import Manager\n'
        'import time\n'
        f'command = [{sys.executable!r}, "-c", {child!r}]\n'
        'c = load({"entries": ["demo"], "demo.command": command})\n'
        f'Manager(c, {str(tmp_path)!r}, None, None, lambda: []).start("demo", {{}})\n'
        'time.sleep(60)\n')
    boss = subprocess.Popen([sys.executable, '-c', crash])
    while not marker.exists() or not marker.read_text():
        time.sleep(0.05)
    boss.send_signal(signal.SIGKILL)
    boss.wait()
    pid = int(marker.read_text())
    end = time.monotonic() + 10
    while alive(pid) and time.monotonic() < end:
        time.sleep(0.1)
    assert not alive(pid)


def test_a_launch_that_ends_by_itself_is_reported(tmp_path):
    m = manager(tmp_path, demo__command=[sys.executable, '-c', 'raise SystemExit(3)'])
    m.start('demo', {})
    assert until(m, 'stopped')
    assert 'code 3' in m.failed['demo']


def test_a_failed_start_hook_cancels(tmp_path):
    m = manager(tmp_path, lambda n: False,
                hooks=['h'], h__service='/x', demo__before_start=['h'])
    m.start('demo', {})
    assert until(m, 'stopped')
    assert 'hook h failed' in m.failed['demo']


def test_only_a_listed_choice_starts(tmp_path):
    (tmp_path / 'maps' / 'studio').mkdir(parents=True)
    (tmp_path / 'maps' / 'studio' / 'map.yaml').write_text('')
    (tmp_path / 'maps' / 'empty').mkdir()
    m = manager(tmp_path, demo__options=['map'], demo__map__dirs_in=str(tmp_path / 'maps'),
                demo__map__required_file='map.yaml')
    assert m.config.entries['demo'].options[0].values() == ['studio']
    assert m.start('demo', {}) == (False, 'choose map')
    assert not m.start('demo', {'map': '../etc'})[0]
    assert m.start('demo', {'map': 'studio'})[0]
    m.stop()
    assert until(m, 'stopped')


def test_a_guard_blocks_warns_ignores_and_goes_unknown(tmp_path):
    state = tmp_path / 'battery.json'
    extra = {'guards': ['battery'], 'battery__source': 'file', 'battery__path': str(state),
             'battery__field': 'level', 'battery__warn_below': 0.25,
             'battery__block_below': 0.1, 'battery__ignore_if__field': 'status',
             'battery__ignore_if__values': [1]}
    m = manager(tmp_path, **extra)
    rule = m.config.guards['battery']
    assert guards.read_file(rule)[0] == 'unknown'
    for text, level in (('0.5', 'ok'), ('0.2', 'warn'), ('0.05', 'block')):
        state.write_text(f'{{"level": {text}, "status": 2}}')
        assert guards.read_file(rule)[0] == level
    assert m.start('demo', {}) == (False, 'battery: block')
    state.write_text('{"level": 0.05, "status": 1}')
    assert guards.read_file(rule)[0] == 'ok'
    os.utime(state, (time.time() - 60, time.time() - 60))
    assert guards.read_file(rule)[0] == 'unknown'


def test_a_guard_reports_the_fields_it_is_asked_for(tmp_path):
    state = tmp_path / 'battery.json'
    state.write_text('{"level": 0.5, "status": 1}')
    extra = {'guards': ['battery'], 'battery__source': 'file', 'battery__path': str(state),
             'battery__field': 'level', 'battery__report': ['status', 'missing']}
    rule = manager(tmp_path, **extra).config.guards['battery']
    guards.read_file(rule)
    assert rule.data == {'status': 1}


def test_config_errors_name_the_parameter():
    with pytest.raises(ConfigError, match='demo.typo'):
        load(params(demo__typo=1))
    with pytest.raises(ConfigError, match='not a usable name'):
        load({'entries': ['stop'], 'stop.command': SLEEP})
    with pytest.raises(ConfigError, match='launch'):
        load({'entries': ['demo']})


def test_the_unit_escapes_what_systemd_would_expand():
    unit = cli.systemd_unit('/c/100%.yaml', 'me', ['/opt/a.bash'], {'ROS_DOMAIN_ID': '0'})
    assert '100%%.yaml' in unit and 'Environment="ROS_DOMAIN_ID=0"' in unit
    assert 'cli stop-all' in unit and 'KillSignal=SIGINT' in unit


def test_groups_run_side_by_side(tmp_path):
    config = load({'entries': ['a', 'b', 'c'], 'a.command': SLEEP, 'b.command': SLEEP,
                   'b.group': 'other', 'c.command': SLEEP, 'a.ready_after': 0.1,
                   'b.ready_after': 0.1, 'a.stop_timeout': 1.0, 'b.stop_timeout': 1.0})
    m = Manager(config, str(tmp_path), None, lambda n: True, lambda: set())
    assert m.start('a', {})[0] and m.start('b', {})[0]
    assert m.start('c', {}) == (False, 'a is starting')
    m.stop()
    end = time.monotonic() + 15
    while m.active and time.monotonic() < end:
        m.tick()
        time.sleep(0.05)
    assert not m.active


def test_a_plugin_source_keeps_its_own_parameters():
    config = load(params(guards=['disk'], disk__source='disk', disk__mount='/data'),
                  sources={'disk'})
    assert config.guards['disk'].options == {'mount': '/data'}
    with pytest.raises(ConfigError, match='disk.source'):
        load(params(guards=['disk'], disk__source='disk'))


def test_upload_takes_only_listed_files_into_a_new_folder(tmp_path):
    config = load(params(demo__options=['map'], demo__map__dirs_in=str(tmp_path),
                         demo__map__required_file='map.yaml',
                         demo__map__upload__files=['map.yaml', 'map.pgm'],
                         demo__map__upload__max_bytes=10))
    uploads = Uploads(config)
    for label, data in (('demo/map/../x/map.yaml', b'a'), ('demo/map/..x/map.yaml', b'a'),
                        ('demo/map/new/evil.sh', b'a'), ('demo/map/new/map.pgm', b'x' * 11),
                        ('demo/nothing/new/map.yaml', b'a')):
        assert not uploads.receive(label, data)[0], label
    assert uploads.receive('demo/map/new/map.yaml', b'a')[0]
    assert config.entries['demo'].options[0].values() == []
    assert uploads.receive('demo/map/new/map.pgm', b'b') == (True, 'new is ready')
    assert config.entries['demo'].options[0].values() == ['new']
    assert not uploads.receive('demo/map/new/map.pgm', b'c')[0]


def test_namespace_goes_into_the_command(tmp_path):
    config = load(params(demo__args=['namespace:={namespace}', '__ns:=/{namespace}']))
    entry = config.entries['demo']
    rest = entry.command[:-2]
    named = Manager(config, str(tmp_path), None, None, None, '/robot1')
    assert named.command(entry, {}) == rest + ['namespace:=robot1', '__ns:=/robot1']
    plain = Manager(config, str(tmp_path), None, None, None, '/')
    assert plain.command(entry, {}) == rest + ['__ns:=/']


def test_a_launch_started_outside_is_matched_by_namespace():
    base = ['ros2', 'launch', 'pkg', 'x.launch.py']
    argv = ['/usr/bin/python3', '/opt/ros/a/bin/ros2', 'launch', 'pkg', 'x.launch.py', 'm:=amcl']
    assert external.matches(argv, base, '')
    assert not external.matches(argv, base, 'robot1')
    assert external.matches(argv + ['namespace:=robot1'], base, 'robot1')
    assert not external.matches(argv + ['namespace:=robot1'], base, '')
    assert not external.matches(argv[:4] + ['other.launch.py'], base, '')


def test_stop_external_ends_a_process_the_manager_did_not_start(tmp_path):
    script = tmp_path / 'fake_launch.sh'
    script.write_text("#!/bin/sh\ntrap 'kill $!; exit 0' INT TERM\nsleep 600 & wait\n")
    script.chmod(0o755)
    other = subprocess.Popen([str(script)], start_new_session=True)
    threading.Thread(target=other.wait, daemon=True).start()
    config = load({'entries': ['a'], 'a.command': [str(script)], 'a.ready_node': '/n',
                   'a.stop_external': True, 'a.stop_timeout': 5.0})
    m = Manager(config, str(tmp_path), None, lambda n: True, lambda: {'/n'})
    try:
        time.sleep(0.5)
        assert m.state('a') == 'external'
        assert m.start('a', {}) == (False, 'started outside the launch manager')
        assert m.stop() == (True, 'already stopped')
        assert m.stop('a')[0]
        end = time.monotonic() + 15
        while m.active and time.monotonic() < end:
            time.sleep(0.05)
        assert other.poll() is not None and not m.failed
    finally:
        if other.poll() is None:
            other.kill()


def test_stop_external_leaves_no_child_when_the_launch_ignores_the_signal(tmp_path):
    script = tmp_path / 'deaf_launch.sh'
    pid_file = tmp_path / 'child'
    script.write_text("#!/bin/sh\ntrap '' INT\n"
                      f'sleep 600 & echo $! > {pid_file}\nwait\n')
    script.chmod(0o755)
    other = subprocess.Popen([str(script)], start_new_session=True)
    threading.Thread(target=other.wait, daemon=True).start()
    time.sleep(0.5)
    assert external.stop([other.pid], 1.0) == ''
    assert not alive(int(pid_file.read_text()))


def test_stop_external_ends_a_child_that_the_launch_starts_again(tmp_path):
    script = tmp_path / 'respawn_launch.sh'
    pid_file = tmp_path / 'children'
    # The child ends on SIGINT, as a node does; the launcher ignores it and starts it again.
    child = ('import signal, time; signal.signal(signal.SIGINT, signal.SIG_DFL); '
             'time.sleep(600)')
    script.write_text("#!/bin/sh\ntrap '' INT\n"
                      f'while true; do "{sys.executable}" -c "{child}" & '
                      f'echo $! >> {pid_file}; wait; done\n')
    script.chmod(0o755)
    other = subprocess.Popen([str(script)], start_new_session=True)
    threading.Thread(target=other.wait, daemon=True).start()
    time.sleep(0.5)
    assert external.stop([other.pid], 2.0) == ''
    children = [int(pid) for pid in pid_file.read_text().split()]
    assert len(children) > 1 and not any(alive(pid) for pid in children)
