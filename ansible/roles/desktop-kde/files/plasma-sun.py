#!/usr/bin/env python3
"""Give KDE's day and night a place: the city of this host's time zone.

Does nothing when a place is already set. Prints that it set one, not where.
"""
import os
import re
import subprocess

TABLE = '/usr/share/zoneinfo/zone.tab'
FILE = ['--file', 'knighttimerc', '--group']


def degrees(text, whole):
    """+DDMM, +DDMMSS, +DDDMM or +DDDMMSS as degrees."""
    parts = text[1:whole + 1], text[whole + 1:whole + 3], text[whole + 3:]
    value = sum(int(p or 0) / 60 ** n for n, p in enumerate(parts))
    return round(-value if text[0] == '-' else value, 2)


source = subprocess.run(
    ['kreadconfig6', *FILE, 'General', '--key', 'Source'],
    capture_output=True, text=True, check=True).stdout.strip()
if source != 'Location':
    zone = os.path.realpath('/etc/localtime').split('/zoneinfo/')[1]
    rows = [line.split('\t') for line in open(TABLE) if line[0] != '#']
    place = next(r[1] for r in rows if r[2].strip() == zone)
    north, east = re.fullmatch(r'([+-]\d+)([+-]\d+)', place).groups()
    for group, key, value in (
            ('Location', 'Latitude', degrees(north, 2)),
            ('Location', 'Longitude', degrees(east, 3)),
            ('Location', 'Automatic', 'false'),
            ('General', 'Source', 'Location')):
        subprocess.run(['kwriteconfig6', '--notify', *FILE, group, '--key',
                        key, '--', str(value)], check=True)
    print('set the place')
