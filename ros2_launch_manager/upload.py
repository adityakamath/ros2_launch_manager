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
Receive the files of a new choice, for options whose choices are folders.

One std_msgs/UInt8MultiArray per file, with the label "<entry>/<option>/<folder>/<file>".
The folder appears as a choice when all the files of upload.files have arrived.
"""

import os
import re
import shutil
import subprocess
import time

FOLDER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')


class Uploads:

    def __init__(self, config):
        self.config = config

    def receive(self, label, data):
        """Store one file; return (ok, message)."""
        parts = label.split('/')
        if len(parts) != 4:
            return False, 'label must be entry/option/folder/file'
        entry_name, option_name, folder, name = parts
        entry = self.config.entries.get(entry_name)
        option = next((o for o in entry.options if o.name == option_name), None) if entry else None
        if not option or not option.upload_files:
            return False, f'{entry_name}/{option_name} takes no upload'
        if not FOLDER.fullmatch(folder):
            return False, 'folder: use letters, digits, _ and -'
        if name not in option.upload_files:
            return False, f'file must be one of {", ".join(option.upload_files)}'
        if len(data) > option.upload_max_bytes:
            return False, f'{name} is larger than {option.upload_max_bytes} bytes'
        root = option.root()
        final, staging = os.path.join(root, folder), os.path.join(root, f'.upload-{folder}')
        if os.path.exists(final):
            return False, f'{folder} exists already'
        try:
            # An upload that never finished is dropped after ten minutes.
            if os.path.isdir(staging) and time.time() - os.path.getmtime(staging) > 600:
                shutil.rmtree(staging)
            os.makedirs(staging, exist_ok=True)
            with open(os.path.join(staging, name), 'wb') as stream:
                stream.write(data)
            if any(not os.path.exists(os.path.join(staging, f)) for f in option.upload_files):
                return True, f'{folder}: received {name}'
            if option.upload_check and subprocess.run(
                    [*option.upload_check, staging], timeout=30).returncode != 0:
                shutil.rmtree(staging)
                return False, f'{folder} was rejected by the check'
            os.rename(staging, final)
        except (OSError, subprocess.TimeoutExpired) as error:
            return False, f'{folder}: {error}'
        return True, f'{folder} is ready'
