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

"""Read the flat parameter dictionary of the node into entries, hooks and guards."""

from dataclasses import dataclass
from dataclasses import field as _field  # Guard has an attribute called field
import os
import re

NAME = re.compile(r'[a-z][a-z0-9_]*')
# Names the node already uses for its own services and topics.
RESERVED = {
    'state', 'stop', 'set_parameters', 'set_parameters_atomically', 'get_parameters',
    'get_parameter_types', 'list_parameters', 'describe_parameters', 'get_type_description',
    'get_logger_levels', 'set_logger_levels', 'upload'}


class ConfigError(ValueError):
    """A parameter is missing or wrong."""


@dataclass
class Option:
    name: str
    arg: str
    choices: list = _field(default_factory=list)
    dirs_in: str = ''
    required_file: str = ''
    default: str = ''
    upload_files: list = _field(default_factory=list)
    upload_max_bytes: int = 2_000_000
    upload_check: list = _field(default_factory=list)

    def root(self):
        return os.path.expanduser(os.path.expandvars(self.dirs_in))

    def values(self):
        """Return what may be chosen now; folders come newest first."""
        if not self.dirs_in:
            return list(self.choices)
        try:
            found = [
                e for e in os.scandir(self.root())
                if e.is_dir() and not e.name.startswith('.')
                and os.path.exists(os.path.join(e.path, self.required_file))]
        except OSError:
            return []
        return [e.name for e in sorted(found, key=lambda e: e.stat().st_mtime, reverse=True)]


@dataclass
class Hook:
    name: str
    service: str
    type: str = 'trigger'  # noqa: A003
    value: bool = True
    command: list = _field(default_factory=list)
    timeout: float = 2.0
    options: dict = _field(default_factory=dict)


@dataclass
class Guard:
    name: str
    source: str
    topic: str = ''
    type: str = ''  # noqa: A003
    field: str = ''
    path: str = ''
    command: list = _field(default_factory=list)
    warn_below: float = None
    block_below: float = None
    warn_above: float = None
    block_above: float = None
    warn_values: list = _field(default_factory=list)
    block_values: list = _field(default_factory=list)
    ignore_field: str = ''
    ignore_values: list = _field(default_factory=list)
    report: list = _field(default_factory=list)
    data: dict = _field(default_factory=dict)  # the reported fields, from the last read
    max_age: float = 10.0
    on_unknown: str = 'warn'
    on_block: str = 'warn'
    timeout: float = 2.0
    options: dict = _field(default_factory=dict)


@dataclass
class Entry:
    name: str
    command: list
    options: list = _field(default_factory=list)
    ready_node: str = ''
    ready_after: float = 3.0
    before_start: list = _field(default_factory=list)
    before_stop: list = _field(default_factory=list)
    after_stop: list = _field(default_factory=list)
    guards: list = _field(default_factory=list)
    restart: str = 'never'
    max_restarts: int = 3
    autostart: bool = False
    start_topic: str = ''
    stop_topic: str = ''
    stop_timeout: float = 30.0
    group: str = 'default'
    stop_external: bool = False
    base: list = _field(default_factory=list)  # The command without arguments.


@dataclass
class Config:
    entries: dict
    hooks: dict
    guards: dict
    log_dir: str = ''
    log_keep: int = 10
    state_period: float = 1.0


class _Section:
    """Take the parameters below one prefix, and complain about what is left."""

    def __init__(self, params, prefix):
        self.prefix = prefix
        self.left = {k[len(prefix) + 1:]: v for k, v in params.items()
                     if k.startswith(prefix + '.')}

    def take(self, key, default=None, kind=None):
        value = self.left.pop(key, default)
        if kind is float and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if kind is list and value is not None:
            value = list(value)
        if value is not None and kind is not None and not isinstance(value, kind):
            raise ConfigError(f'{self.prefix}.{key} must be a {kind.__name__}')
        return value

    def done(self):
        if self.left:
            raise ConfigError(f'unknown parameter {self.prefix}.{sorted(self.left)[0]}')


def _names(params, key):
    names = list(params.get(key, []))
    for name in names:
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in RESERVED:
            raise ConfigError(f'{key}: {name!r} is not a usable name')
    return names


def _choice(where, value, allowed):
    if value not in allowed:
        raise ConfigError(f'{where} must be one of {", ".join(allowed)}')


def _hook(params, name, types):
    s = _Section(params, name)
    hook = Hook(name, s.take('service', '', str), s.take('type', 'trigger', str),
                s.take('value', True, bool), s.take('command', [], list),
                s.take('timeout', 2.0, float))
    _choice(f'{name}.type', hook.type, sorted(types))
    if hook.type in ('set_bool', 'trigger') and not hook.service:
        raise ConfigError(f'{name}.service is missing')
    if hook.type == 'command' and not hook.command:
        raise ConfigError(f'{name}.command is missing')
    if hook.type in ('set_bool', 'trigger', 'command'):
        s.done()
    else:
        hook.options = s.left  # A plug-in reads these itself.
    return hook


def _guard(params, name, sources):
    s = _Section(params, name)
    guard = Guard(name, s.take('source', '', str))
    for key, kind in (
            ('topic', str), ('type', str), ('field', str), ('path', str), ('command', list),
            ('warn_below', float), ('block_below', float), ('warn_above', float),
            ('block_above', float), ('warn_values', list), ('block_values', list),
            ('report', list),
            ('max_age', float), ('on_unknown', str), ('on_block', str), ('timeout', float)):
        setattr(guard, key, s.take(key, getattr(guard, key), kind))
    guard.ignore_field = s.take('ignore_if.field', '', str)
    guard.ignore_values = s.take('ignore_if.values', [], list)
    _choice(f'{name}.source', guard.source, sorted(sources))
    _choice(f'{name}.on_unknown', guard.on_unknown, ('ignore', 'warn', 'block'))
    _choice(f'{name}.on_block', guard.on_block, ('warn', 'stop'))
    needed = {'topic': ('topic', 'type', 'field'), 'file': ('path', 'field'),
              'command': ('command',)}.get(guard.source)
    if needed is None:
        guard.options = s.left
        return guard
    s.done()
    for key in needed:
        if not getattr(guard, key):
            raise ConfigError(f'{name}.{key} is missing')
    return guard


def _entry(params, name, hooks, guards):
    s = _Section(params, name)
    launch = s.take('launch', [], list)
    command = s.take('command', [], list)
    args = s.take('args', [], list)
    if bool(launch) == bool(command) or (launch and len(launch) != 2):
        raise ConfigError(f'{name}: set launch: [package, file], or command')
    if launch:
        command = ['ros2', 'launch', *launch]
    entry = Entry(name, [str(part) for part in [*command, *args]])
    entry.base = [str(part) for part in command]
    for option in s.take('options', [], list):
        if not NAME.fullmatch(option):
            raise ConfigError(f'{name}.options: {option!r} is not a usable name')
        item = Option(
            option, s.take(f'{option}.arg', option, str), s.take(f'{option}.choices', [], list),
            s.take(f'{option}.dirs_in', '', str), s.take(f'{option}.required_file', '', str),
            s.take(f'{option}.default', '', str),
            s.take(f'{option}.upload.files', [], list),
            s.take(f'{option}.upload.max_bytes', 2_000_000, int),
            s.take(f'{option}.upload.check', [], list))
        if item.upload_files and (not item.dirs_in or any(
                os.path.basename(f) != f or f.startswith('.') for f in item.upload_files)):
            raise ConfigError(f'{name}.{option}.upload.files: plain file names, with dirs_in')
        s.left.pop(f'{option}.value', None)
        if bool(item.choices) == bool(item.dirs_in):
            raise ConfigError(f'{name}.{option}: set choices or dirs_in')
        entry.options.append(item)
    for key, kind in (
            ('ready_node', str), ('ready_after', float), ('restart', str),
            ('max_restarts', int), ('autostart', bool), ('start_topic', str),
            ('stop_topic', str), ('stop_timeout', float), ('group', str),
            ('stop_external', bool)):
        setattr(entry, key, s.take(key, getattr(entry, key), kind))
    for key in ('before_start', 'before_stop', 'after_stop'):
        used = s.take(key, [], list)
        for hook in used:
            if hook not in hooks:
                raise ConfigError(f'{name}.{key}: no hook called {hook}')
        setattr(entry, key, used)
    entry.guards = s.take('guards', list(guards), list)
    for guard in entry.guards:
        if guard not in guards:
            raise ConfigError(f'{name}.guards: no guard called {guard}')
    s.done()
    _choice(f'{name}.restart', entry.restart, ('never', 'on_failure'))
    return entry


def load(params, sources=('topic', 'file', 'command'), types=('trigger', 'set_bool', 'command')):
    """Build the configuration from {parameter name: value}; plug-ins add sources and types."""
    hooks = {n: _hook(params, n, types) for n in _names(params, 'hooks')}
    guards = {n: _guard(params, n, sources) for n in _names(params, 'guards')}
    entries = {n: _entry(params, n, hooks, guards) for n in _names(params, 'entries')}
    if not entries:
        raise ConfigError('entries is empty (in a namespace, start the file with /**:)')
    return Config(entries, hooks, guards, str(params.get('log_dir', '')),
                  int(params.get('log_keep', 10)), float(params.get('state_period', 1.0)))
