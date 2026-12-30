#!/usr/bin/env python3
"""Copy the workstations' Drive remote from an rclone config into the vault.

The remote is made once by hand with `rclone config`, on a workstation
with a browser, against the Drive owner's own OAuth client (roles/
drive-rclone says why). This script then copies its client id, client
secret and token from that rclone.conf into the workstations' encrypted
vars, as the editor of `ansible-vault`:

    export DRIVE_RCLONE_SOURCE=~/.config/rclone/rclone.conf && \\
    EDITOR="python3 -I scripts/drive-rclone-vault-setup.py" \\
    ansible-vault edit ../bezaforge-secrets/group_vars/workstations/vault.yml

(The first time, with no vault yet, run it on an empty file and encrypt
that with `ansible-vault encrypt --output`.) ansible-vault decrypts the file
to a temporary copy, runs this on it, and encrypts the result. Keys
already in the file are replaced, so running it again after a new
`rclone config` updates them. Only key names are printed, never a value.
"""

import configparser
import json
import os
import re
import sys

REMOTE = os.environ.get("DRIVE_RCLONE_REMOTE", "gdrive-rw")
KEYS = {
    "vault_drive_rclone_client_id": "client_id",
    "vault_drive_rclone_client_secret": "client_secret",
    "vault_drive_rclone_token": "token",
}


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: run as EDITOR for `ansible-vault edit` (see the docstring)", file=sys.stderr)
        return 2
    vault_path = sys.argv[1]

    source = os.path.expanduser(os.environ.get("DRIVE_RCLONE_SOURCE", ""))
    if not source or not os.path.isfile(source):
        print("DRIVE_RCLONE_SOURCE is unset or not a file. Nothing was written.", file=sys.stderr)
        return 2
    config = configparser.ConfigParser(interpolation=None)
    config.read(source, encoding="utf-8")
    if REMOTE not in config:
        print(f"{source} has no [{REMOTE}] remote. Nothing was written.", file=sys.stderr)
        return 2
    remote = config[REMOTE]
    if remote.get("type") != "drive":
        print(f"[{REMOTE}] is not a Drive remote. Nothing was written.", file=sys.stderr)
        return 2
    values = {}
    for key, field in KEYS.items():
        value = remote.get(field, "").strip()
        if not value:
            print(f"[{REMOTE}] has no {field}. Nothing was written.", file=sys.stderr)
            return 2
        values[key] = value
    json.loads(values["vault_drive_rclone_token"])  # a token rclone wrote is JSON

    with open(vault_path, encoding="utf-8") as handle:
        text = handle.read()

    for key, value in values.items():
        # json.dumps gives a double-quoted string, which is also valid YAML.
        line = f"{key}: {json.dumps(value)}"
        pattern = re.compile(rf"^{re.escape(key)}\s*:.*$", re.MULTILINE)
        if pattern.search(text):
            text = pattern.sub(lambda _: line, text, count=1)
            print(f"replaced {key}")
        else:
            if text and not text.endswith("\n"):
                text += "\n"
            if "roles/drive-rclone" not in text:
                text += (
                    "\n# The workstations' read-write Drive remote (roles/drive-rclone).\n"
                    "# Written by scripts/drive-rclone-vault-setup.py.\n"
                )
            text += f"{line}\n"
            print(f"added {key}")

    with open(vault_path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
