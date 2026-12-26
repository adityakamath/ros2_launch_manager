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

"""Find and signal a launch that somebody else started, for entries with stop_external."""

import os
import signal
import subprocess
import time


def matches(argv, base, namespace):
    """
    Tell whether a process command line is the launch of an entry, in this namespace.

    base is compared by file name, so /opt/ros/x/bin/ros2 is ros2.
    """
    names = [os.path.basename(a) for a in argv]
    wanted = [os.path.basename(b) for b in base]
    if not any(names[i:i + len(wanted)] == wanted for i in range(len(names))):
        return False
    if namespace:
        return any(a.endswith((f':={namespace}', f':=/{namespace}')) for a in argv)
    return not any(a.startswith('namespace:=') and a.split(':=')[1].strip('/') for a in argv)


def find(base, namespace):
    """Return the process ids that run this launch."""
    # ponytail: ps splits at spaces, so a path with spaces in base does not match.
    listing = subprocess.run(
        ['ps', '-axww', '-o', 'pid=,args='], capture_output=True, text=True).stdout
    found = []
    for line in listing.splitlines():
        pid, *argv = line.split() or ['0']
        # A launch manager's own watcher holds the same words: it is not the launch.
        if 'ros2_launch_manager.runner' not in argv and int(pid) not in (0, os.getpid()):
            if matches(argv, base, namespace):
                found.append(int(pid))
    return found


def tree(pids, groups=()):
    """Return these processes, the members of these process groups, and all their descendants."""
    listing = subprocess.run(
        ['ps', '-axo', 'pid=,ppid=,pgid='], capture_output=True, text=True).stdout
    children, found = {}, list(pids)
    for line in listing.splitlines():
        pid, parent, group = (int(part) for part in line.split())
        children.setdefault(parent, []).append(pid)
        if group in groups and pid not in found:
            found.append(pid)
    for pid in found:  # The list grows while it is read.
        found += [child for child in children.get(pid, []) if child not in found]
    return found


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # An ended process that nobody collected (a zombie) is not running.
    try:
        with open(f'/proc/{pid}/stat') as stream:
            return stream.read().rsplit(')', 1)[1].split()[0] != 'Z'
    except ProcessLookupError:
        return False
    except FileNotFoundError:
        return not os.path.isdir('/proc')  # macOS has no /proc.


def group_of(pid):
    try:
        return os.getpgid(pid)
    except ProcessLookupError:
        return None


def stop(pids, timeout):
    """
    End the launches with all their processes; return why that failed, or an empty text.

    The signals go to the launch and to everything below it, as Ctrl-C in a terminal does.
    The list only grows: a node that loses its parent is no longer below it, and a launch can
    start a node again while it stops. A launch that leads its process group, as one from a
    terminal does, also owns the whole group.
    """
    groups = {pid for pid in pids if group_of(pid) == pid and pid != os.getpgrp()}
    targets = set(tree(pids, groups))

    def running():
        targets.update(tree([pid for pid in targets if alive(pid)], groups))
        return [pid for pid in targets if alive(pid)]

    for sig, wait in ((signal.SIGINT, timeout), (signal.SIGTERM, 10.0), (signal.SIGKILL, 5.0)):
        for pid in running():
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
            except PermissionError:
                return f'process {pid} belongs to another user'
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if not running():
                return ''
            time.sleep(0.2)
    return 'the launch did not stop'
