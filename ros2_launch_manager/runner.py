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
Run one launch and end it with all its processes.

Usage: runner GRACE_SECONDS LOG_FILE -- COMMAND...

It stops the command on a line or end of file on standard input. The manager holds that pipe,
so the launch also stops when the manager crashes.
"""

import os
import signal
import subprocess
import sys
import threading
import time


def group_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def send(pgid, sig):
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def main():
    grace, log_path, command = float(sys.argv[1]), sys.argv[2], sys.argv[4:]
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: stop.set())
    with open(log_path, 'ab') as log:
        try:
            child = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                env={**os.environ, 'PYTHONUNBUFFERED': '1'},  # Complete logs.
                start_new_session=True)
        except OSError as error:
            log.write(f'cannot run {command[0]}: {error}\n'.encode())
            return 127

    def listen():
        sys.stdin.readline()
        stop.set()

    threading.Thread(target=listen, daemon=True).start()
    while child.poll() is None and not stop.is_set():
        stop.wait(0.2)
    for sig, wait in ((signal.SIGINT, grace), (signal.SIGTERM, 10.0), (signal.SIGKILL, 5.0)):
        if child.poll() is not None and not group_alive(child.pid):
            break
        # A launch that ended by itself may leave nodes behind: interrupt those too.
        send(child.pid, sig)
        end = time.monotonic() + wait
        while time.monotonic() < end and (child.poll() is None or group_alive(child.pid)):
            time.sleep(0.1)
    code = child.poll()
    return 1 if code is None else code if code >= 0 else 128 - code


if __name__ == '__main__':
    sys.exit(main())
