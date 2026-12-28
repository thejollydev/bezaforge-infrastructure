#!/usr/bin/env python3
"""Set Plasma settings that differ, and tell the running session.

One argument: a JSON list of [file, group, key, value]. A key that ends in +
is a list, and the value is added to it. Prints what it set.
"""
import json
import subprocess
import sys

for file, group, key, value in json.loads(sys.argv[1]):
    more, key = key.endswith('+'), key.rstrip('+')
    place = ['--file', file, '--group', group, '--key', key]
    now = subprocess.run(['kreadconfig6', *place], capture_output=True,
                         text=True, check=True).stdout.removesuffix('\n')
    if more:
        have = [item for item in now.split(',') if item]
        value = ','.join(have if value in have else [*have, value])
    if now != value:
        subprocess.run(['kwriteconfig6', '--notify', *place, value], check=True)
        print(f'set {file} {key}')
