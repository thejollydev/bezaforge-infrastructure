#!/usr/bin/env python3
"""Write the names AdGuard allows for forge-ops alone into forge-ops's encrypted vars.

Run as the editor of `ansible-vault edit`, so the list goes into the
encrypted file without the file being opened by hand:

    ADGUARD_ALLOW_HOSTS="<host name> <host name> ..." \\
    EDITOR="python3 -I scripts/adguard-allow-vault-setup.py" \\
    ansible-vault edit ../bezaforge-secrets/host_vars/forge-ops/vault.yml

ansible-vault decrypts the file to a temporary copy, runs this on it, and
encrypts the result. The names are given on the command line and never
written into this repository, which is public.

Unlike a secret, this list is meant to change, so a second run REPLACES
`adguard_allow_hosts` with the new list. Nothing else in the file is
touched. Only the count is printed, never a name.

The adguard role turns each name into a custom rule that allows it for
forge-ops and no other device (`--tags adguard`). It never removes a rule:
a name taken off this list keeps its rule until it is deleted in AdGuard
(Filters -> Custom filtering rules).
"""

import json
import os
import re
import sys

KEY = "adguard_allow_hosts"
COMMENT = [
    "# Names AdGuard allows for forge-ops alone (roles/adguard).",
    "# Written by scripts/adguard-allow-vault-setup.py.",
]
# The key, with either an inline value or the indented list lines under it,
# and the two comment lines above it when this script wrote them.
BLOCK = re.compile(
    r"(?:^" + re.escape(COMMENT[0]) + r"\n^" + re.escape(COMMENT[1]) + r"\n)?"
    r"^" + re.escape(KEY) + r"\s*:[^\n]*\n(?:^[ \t]+[^\n]*\n)*",
    re.MULTILINE,
)
# The same shape the role asserts: a plain lower-case host name.
HOST = re.compile(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?")


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: run as EDITOR for `ansible-vault edit` (see the docstring)", file=sys.stderr)
        return 2
    vault_path = sys.argv[1]

    hosts = os.environ.get("ADGUARD_ALLOW_HOSTS", "").split()
    if not hosts:
        print("Set ADGUARD_ALLOW_HOSTS to one or more host names. Nothing was written.", file=sys.stderr)
        return 2
    bad = [index + 1 for index, host in enumerate(hosts) if not HOST.fullmatch(host) or "." not in host]
    if bad:
        print(f"Not a plain host name: item {', '.join(map(str, bad))} of the list. Nothing was written.", file=sys.stderr)
        return 2
    if len(set(hosts)) != len(hosts):
        print("The list repeats a name. Nothing was written.", file=sys.stderr)
        return 2

    with open(vault_path, encoding="utf-8") as handle:
        text = handle.read()
    if text and not text.endswith("\n"):
        text += "\n"

    found = len(BLOCK.findall(text))
    text = BLOCK.sub("", text).rstrip("\n")

    # json.dumps gives a double-quoted string, which is also valid YAML.
    lines = ["", *COMMENT, f"{KEY}:", *[f"  - {json.dumps(host)}" for host in hosts]]
    with open(vault_path, "w", encoding="utf-8") as handle:
        handle.write((text + "\n" if text else "") + "\n".join(lines) + "\n")

    print(f"{'replaced' if found else 'added   '} {KEY} ({len(hosts)} names)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
