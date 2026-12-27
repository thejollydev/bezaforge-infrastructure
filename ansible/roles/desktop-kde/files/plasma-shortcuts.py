"""Give Plasma's own actions the keys in the JSON list passed as argument 1.

Prints `set <action>` for each one it changes. It fails when an action does
not exist, or when a key still belongs to another action.
"""
import json
import string
import subprocess
import sys

# Qt's numbers for the modifiers and for the keys that are not characters.
CODES = {'Shift': 0x02000000, 'Ctrl': 0x04000000, 'Alt': 0x08000000,
         'Meta': 0x10000000, 'Esc': 0x01000000, 'Tab': 0x01000001,
         'Backspace': 0x01000003, 'Return': 0x01000004, 'Home': 0x01000010,
         'End': 0x01000011, 'Left': 0x01000012, 'Up': 0x01000013,
         'Right': 0x01000014, 'Down': 0x01000015, 'PgUp': 0x01000016,
         'PgDown': 0x01000017, 'Space': 0x20}
CODES.update({f'F{n}': 0x0100002F + n for n in range(1, 13)})
CODES.update({c: ord(c) for c in string.ascii_uppercase + string.digits})


def call(method, *args):
    run = subprocess.run(
        ['busctl', '--user', '--json=short', 'call', 'org.kde.kglobalaccel',
         '/kglobalaccel', 'org.kde.KGlobalAccel', method, *map(str, args)],
        capture_output=True, text=True, timeout=20, check=True)
    return json.loads(run.stdout)['data'] if run.stdout.strip() else None


def keys(action):
    # A set: Plasma gives the keys back in an order of its own.
    return {k for k in call('shortcut', 'as', 4, *action)[0] if k}


def main():
    try:
        call('allMainComponents')
    except (subprocess.SubprocessError, OSError):
        print('skipped: no desktop session')
        return
    for item in json.loads(sys.argv[1]):
        action = (item['component'], item['action'], '', '')
        known = call('allActionsForComponent', 'as', 4, item['component'], '', '', '')[0]
        if item['action'] not in [a[1] for a in known]:
            sys.exit(f'no action "{item["action"]}" in {item["component"]}')
        wanted = [sum(CODES[k] for k in key.split('+')) for key in item['keys']]
        if keys(action) == set(wanted):
            continue
        for key, code in zip(item['keys'], wanted):
            for owner in call('getGlobalShortcutsByKey', 'i', code)[0]:
                if (owner[2], owner[0]) != action[:2]:
                    sys.exit(f'{key} belongs to {owner[2]}, {owner[0]}')
        call('setForeignShortcut', 'asai', 4, *action, len(wanted), *wanted)
        if keys(action) != set(wanted):
            sys.exit(f'{item["action"]} did not take {item["keys"]}')
        print(f'set {item["action"]}')


if __name__ == '__main__':
    main()
