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

"""The state of the launches, without ROS. One entry of each group runs at a time."""

import os
import subprocess
import sys
import threading
import time

from . import external

FORGET = 5.0  # seconds the ROS graph may still show the nodes of a launch that ended


class _Active:

    def __init__(self, entry, values):
        self.entry = entry
        self.values = values
        self.phase = 'starting'
        self.proc = None
        self.since = time.monotonic()
        self.restarts = 0
        self.log = ''
        self.cancel = False


class Manager:

    def __init__(self, config, log_dir, read_guard, run_hook, node_names, namespace=''):
        """
        Set up the callbacks of the manager.

        read_guard(name) returns (level, value); run_hook(name) returns True when it worked;
        node_names() returns the names on the ROS graph.
        """
        self.config = config
        self.log_dir = log_dir
        self.read_guard = read_guard
        self.run_hook = run_hook
        self.node_names = node_names
        self.namespace = namespace.strip('/')
        self.lock = threading.RLock()
        self.active = {}  # entry name: _Active
        self.ended = {}  # group: when its last launch ended
        self.failed = {}  # entry name: why its last launch ended by itself

    def command(self, entry, values):
        """
        Build the command of an entry.

        {namespace} becomes the namespace of the manager, without slashes. A `name:=`
        argument that is empty because there is no namespace is left out.
        """
        parts = [*entry.command, *(f'{o.arg}:={values[o.name]}' for o in entry.options)]
        filled = ((p, p.replace('{namespace}', self.namespace)) for p in parts)
        return [new for old, new in filled
                if not ('{namespace}' in old and new.endswith(':='))]

    def busy(self, group):
        """Return the launch of a group that runs, if any."""
        with self.lock:
            return next((a for a in self.active.values() if a.entry.group == group), None)

    def state(self, name):
        with self.lock:
            if name in self.active:
                return self.active[name].phase
            entry = self.config.entries[name]
            node = entry.ready_node
            ours = self.busy(entry.group) or any(
                a.entry.ready_node == node for a in self.active.values())
            if (not ours and node and node in self.node_names()
                    and time.monotonic() - self.ended.get(entry.group, -FORGET) > FORGET):
                return 'external'
            return 'stopped'

    def refusal(self, name):
        """Return why a guard forbids a start, or an empty text."""
        for guard in self.config.entries[name].guards:
            level, _ = self.read_guard(guard)
            rule = self.config.guards[guard]
            if level == 'block' or (level == 'unknown' and rule.on_unknown == 'block'):
                return f'{guard}: {level}'
        return ''

    def start(self, name, chosen):
        """Check and start an entry; chosen holds {option name: value}."""
        entry = self.config.entries[name]
        with self.lock:
            other = self.busy(entry.group)
            if other:
                return False, f'{other.entry.name} is {other.phase}'
            if self.state(name) == 'external' or (
                    entry.stop_external and external.find(entry.base, self.namespace)):
                return False, 'started outside the launch manager'
            values = {}
            for option in entry.options:
                value = chosen.get(option.name, '')
                if value not in option.values():
                    return False, (f'choose {option.name}' if not value
                                   else f'{option.name}: {value!r} is not a choice')
                values[option.name] = value
            reason = self.refusal(name)
            if reason:
                return False, reason
            self.failed.pop(name, None)
            self.active[name] = active = _Active(entry, values)
        threading.Thread(target=self._start, args=(active,), daemon=True).start()
        used = ', '.join(f'{k}={v}' for k, v in values.items())
        return True, f'starting {name}' + (f' ({used})' if used else '')

    def _start(self, active):
        for hook in active.entry.before_start:
            if not self.run_hook(hook):
                self._end(active, f'start cancelled: hook {hook} failed')
                return
        with self.lock:
            if active.cancel:
                self._end(active, '')
                return
            self._spawn(active)

    def _spawn(self, active):
        entry = active.entry
        os.makedirs(self.log_dir, exist_ok=True)
        stamp = time.strftime('%Y%m%d-%H%M%S')
        active.log = os.path.join(self.log_dir, f'{entry.name}.{stamp}.log')
        old = sorted(f for f in os.listdir(self.log_dir) if f.startswith(f'{entry.name}.'))
        for name in old[:max(0, len(old) - self.config.log_keep + 1)]:
            os.unlink(os.path.join(self.log_dir, name))
        active.since = time.monotonic()
        active.proc = subprocess.Popen(
            [sys.executable, '-m', 'ros2_launch_manager.runner', str(entry.stop_timeout),
             active.log, '--', *self.command(entry, active.values)],
            stdin=subprocess.PIPE, start_new_session=True)

    def stop(self, name=''):
        """Stop one entry, or all that run."""
        if not name:
            with self.lock:
                names = list(self.active)
            done = [self.stop(n)[1] for n in names]
            return True, ', '.join(done) or 'already stopped'
        with self.lock:
            active = self.active.get(name)
            if not active:
                if self.state(name) == 'external':
                    return self._stop_other(self.config.entries[name])
                return True, 'already stopped'
            if active.phase == 'stopping':
                return True, f'stopping {name}'
            active.phase = 'stopping'
            active.cancel = True
        threading.Thread(target=self._stop, args=(active,), daemon=True).start()
        return True, f'stopping {name}'

    def _stop_other(self, entry):
        """Stop a launch that was started outside the manager. The lock is held."""
        if not entry.stop_external:
            return False, 'started outside the launch manager: stop it there'
        pids = external.find(entry.base, self.namespace)
        if not pids:
            return False, 'started outside the launch manager: no matching process found'
        self.failed.pop(entry.name, None)
        self.active[entry.name] = active = _Active(entry, {})
        active.phase = 'stopping'

        def run():
            for hook in entry.before_stop:
                self.run_hook(hook)
            why = external.stop(pids, entry.stop_timeout)
            self._end(active, why)

        threading.Thread(target=run, daemon=True).start()
        return True, f'stopping {entry.name}, which was started outside the manager'

    def _stop(self, active):
        for hook in active.entry.before_stop:
            self.run_hook(hook)  # A failed hook never keeps a launch running.
        with self.lock:
            proc = active.proc
        if proc:
            try:
                proc.stdin.write(b'stop\n')
                proc.stdin.close()
            except (OSError, ValueError):
                pass

    def _end(self, active, why):
        with self.lock:
            if self.active.get(active.entry.name) is not active:
                return
            del self.active[active.entry.name]
            self.ended[active.entry.group] = time.monotonic()
            if why:
                self.failed[active.entry.name] = why
        for hook in active.entry.after_stop:
            threading.Thread(target=self.run_hook, args=(hook,), daemon=True).start()

    def tick(self):
        """Notice ready and ended launches, and stop one when a guard demands that."""
        with self.lock:
            running = list(self.active.values())
        for active in running:
            self._tick(active)

    def _tick(self, active):
        with self.lock:
            if not active.proc:
                return
            entry = active.entry
            code = active.proc.poll()
            if code is not None:
                if active.phase == 'stopping':
                    self._end(active, '')
                elif (entry.restart == 'on_failure' and code != 0
                        and active.restarts < entry.max_restarts):
                    active.restarts += 1
                    active.phase = 'starting'
                    self._spawn(active)
                else:
                    self._end(active, f'ended by itself with code {code}. Log: {active.log}')
                return
            if active.phase == 'starting':
                if entry.ready_node:
                    ready = entry.ready_node in self.node_names()
                else:
                    ready = time.monotonic() - active.since >= entry.ready_after
                if ready:
                    active.phase = 'running'
        if active.phase != 'stopping':
            for guard in entry.guards:
                rule = self.config.guards[guard]
                if rule.on_block == 'stop' and self.read_guard(guard)[0] == 'block':
                    self.stop(entry.name)
                    return
