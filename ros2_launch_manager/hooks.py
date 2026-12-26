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
Hook types. A type is factory(rule, node) -> call, and call() -> True when it worked.

call() runs outside the spinning thread, so it may wait for a service.
rule.options holds the parameters that only a plug-in knows.
"""

import subprocess
import time


def _service(rule, node, kind, request):
    client = node.create_client(kind, rule.service)

    def call():
        end = time.monotonic() + rule.timeout
        if not client.wait_for_service(rule.timeout):
            node.get_logger().warning(f'hook {rule.name}: {rule.service} is not there')
            return False
        future = client.call_async(request)
        while not future.done() and time.monotonic() < end:
            time.sleep(0.02)
        return future.done() and future.result().success

    return call


def set_bool(rule, node):
    from std_srvs.srv import SetBool
    return _service(rule, node, SetBool, SetBool.Request(data=rule.value))


def trigger(rule, node):
    from std_srvs.srv import Trigger
    return _service(rule, node, Trigger, Trigger.Request())


def command(rule, node):
    def call():
        try:
            return subprocess.run(rule.command, capture_output=True,
                                  timeout=rule.timeout).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    return call


TYPES = {'set_bool': set_bool, 'trigger': trigger, 'command': command}
