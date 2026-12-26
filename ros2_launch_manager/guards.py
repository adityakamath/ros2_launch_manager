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
Guard sources. A source is factory(rule, node) -> read, and read() -> (level, value).

Levels are ok, warn, block and unknown. judge() applies the thresholds of a rule to any data.
rule.options holds the parameters that only a plug-in knows.
"""

import json
import os
import subprocess
import time


def pick(data, path):
    """Read a dotted field from a dictionary or a message."""
    for part in path.split('.'):
        data = data[part] if isinstance(data, dict) else getattr(data, part)
    return data


def judge(rule, data):
    """Return (level, value) for a message or a parsed file, and keep the fields to report."""
    for path in rule.report:
        try:
            rule.data[path] = pick(data, path)
        except (KeyError, AttributeError, TypeError):
            pass
    try:
        value = pick(data, rule.field)
        if rule.ignore_field and pick(data, rule.ignore_field) in rule.ignore_values:
            return 'ok', value
        if value in rule.block_values:
            return 'block', value
        if value in rule.warn_values:
            return 'warn', value
        for level, below, above in (('block', rule.block_below, rule.block_above),
                                    ('warn', rule.warn_below, rule.warn_above)):
            if (below is not None and value <= below) or (above is not None and value >= above):
                return level, value
        return 'ok', value
    except (KeyError, AttributeError, TypeError):
        return 'unknown', None


def read_file(rule):
    path = os.path.expanduser(os.path.expandvars(rule.path))
    try:
        if time.time() - os.path.getmtime(path) > rule.max_age:
            return 'unknown', None
        with open(path) as stream:
            return judge(rule, json.load(stream))
    except (OSError, ValueError):
        return 'unknown', None


def run_command(rule):
    """Exit code 0 is ok, 1 is warn, anything else blocks."""
    # ponytail: runs in the node's thread, bounded by rule.timeout; use a thread for slow checks.
    try:
        code = subprocess.run(rule.command, capture_output=True, timeout=rule.timeout).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown', None
    return {0: 'ok', 1: 'warn'}.get(code, 'block'), code


def file_source(rule, node):
    return lambda: read_file(rule)


def command_source(rule, node):
    return lambda: run_command(rule)


def topic_source(rule, node):
    from rclpy.qos import qos_profile_sensor_data
    from rosidl_runtime_py.utilities import get_message
    last = []
    node.create_subscription(
        get_message(rule.type), rule.topic,
        lambda message: last.__setitem__(slice(None), [(message, time.monotonic())]),
        qos_profile_sensor_data)

    def read():
        if not last or time.monotonic() - last[0][1] > rule.max_age:
            return 'unknown', None
        return judge(rule, last[0][0])

    return read


SOURCES = {'file': file_source, 'command': command_source, 'topic': topic_source}
