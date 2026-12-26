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
Find built-in and installed plug-ins.

Another package adds a guard source or a hook type through an entry point:

    entry_points={'ros2_launch_manager.guards': ['disk = my_pkg.disk:source']}
    entry_points={'ros2_launch_manager.hooks': ['relay = my_pkg.relay:hook']}
"""

from importlib.metadata import entry_points

from . import guards, hooks

BUILT_IN = {'guards': guards.SOURCES, 'hooks': hooks.TYPES}


def installed(kind):
    """Return {name: entry point} of the plug-ins of one kind."""
    return {e.name: e for e in entry_points(group=f'ros2_launch_manager.{kind}')}


def names(kind):
    return set(BUILT_IN[kind]) | set(installed(kind))


def factory(kind, name):
    return BUILT_IN[kind][name] if name in BUILT_IN[kind] else installed(kind)[name].load()
