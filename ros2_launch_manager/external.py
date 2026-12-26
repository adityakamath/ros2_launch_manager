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


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stop(pids, timeout):
    """
    Interrupt the launches, then terminate them; return why that failed, or an empty text.

    Never SIGKILL: that would leave the nodes of a launch running without their parent.
    """
    for sig, wait in ((signal.SIGINT, timeout), (signal.SIGTERM, 10.0)):
        for pid in pids:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
            except PermissionError:
                return f'process {pid} belongs to another user'
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if not any(alive(pid) for pid in pids):
                return ''
            time.sleep(0.1)
    return 'the launch did not stop'
