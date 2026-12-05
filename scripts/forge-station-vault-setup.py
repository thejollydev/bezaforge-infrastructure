#!/usr/bin/env python3
"""Write forge-station's vault.yml from the two vaults that hold its values.

forge-station needs a vault before its first run (the cut-over, #1969;
docs/runbooks/forge-station-cut-over.md). Every name it must define is in
host_vars/forge-station/vault.yml.example, and almost every value already
exists in another host's vault:

- **The storage secrets** are forge-hypervisor's today: restic, GCS, the two
  Google Drive clients and tokens, and the phone's read-only Samba login.
  forge-station takes over those jobs, so it takes the same values.
- **The desktop user and the home network's DNS** are the laptop's: the same
  person on the same network.
- **The DNS connection profile** is forge-station's own: the NetworkManager
  profile the install creates (the runbook's part 4). Its name is given with
  --profile.

From the repository's root, on the laptop:

    python3 -I scripts/forge-station-vault-setup.py --profile <name>

It asks for the vault password once, decrypts both source files in memory,
writes the new file encrypted with the same password, then decrypts what it
wrote and compares it with what it meant to write. Nothing is decrypted to
disk. It refuses to overwrite an existing vault.yml, and it writes nothing if
either source lacks a value or the result would not define exactly the
example's names. Only key names are printed, never values.

`ansible-vault view` is not used because the values are copied, not typed:
reading them through a terminal would put every secret on the screen.
"""

import argparse
import getpass
import pathlib
import sys

import yaml
from ansible.constants import DEFAULT_VAULT_ID_MATCH
from ansible.errors import AnsibleError
from ansible.parsing.vault import VaultLib, VaultSecret

HOST_VARS = pathlib.Path("ansible/inventory/host_vars")
TARGET = HOST_VARS / "forge-station" / "vault.yml"
EXAMPLE = HOST_VARS / "forge-station" / "vault.yml.example"

# (source host, keys copied from it), in the order and groups of the example.
COPIED = [
    ("laptop", [
        "vault_workstation_user",
        "vault_networking_dns_servers",
        "vault_networking_dns_search",
    ]),
    ("forge-hypervisor", [
        "vault_gcs_project_id",
        "vault_gcs_bucket",
        "vault_restic_password",
        "vault_gcs_credentials_json",
        "vault_gdrive_replica_client_id",
        "vault_gdrive_replica_client_secret",
        "vault_gdrive_replica_token",
        "vault_fileshare_drive_client_id",
        "vault_fileshare_drive_client_secret",
        "vault_fileshare_drive_token",
        "vault_fileshare_smb_ro_password",
    ]),
]

COMMENTS = {
    "vault_workstation_user": "The desktop user the playbook configures, the laptop's.",
    "vault_networking_dns_servers": "The home network's resolvers, the laptop's.",
    "vault_networking_dns_search": "The home network's search domain, the laptop's.",
    "vault_networking_dns_connections": "forge-station's wired profile, made at the install (cut-over runbook, part 4).",
    "vault_gcs_project_id": "--- storage (roles/restic-gcs), forge-hypervisor's until the cut-over ---",
    "vault_gdrive_replica_client_id": "--- storage (roles/gdrive-replica), forge-hypervisor's until the cut-over ---",
    "vault_fileshare_drive_client_id": "--- storage (roles/fileshare), forge-hypervisor's until the cut-over ---",
}


def fail(message: str) -> int:
    print(f"{message} Nothing was written.", file=sys.stderr)
    return 1


def decrypt(vault: VaultLib, path: pathlib.Path) -> dict:
    data = vault.decrypt(path.read_bytes())
    loaded = yaml.safe_load(data) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} does not hold a mapping")
    return loaded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", required=True,
                        help="the NetworkManager profile name the install created")
    args = parser.parse_args()

    if not EXAMPLE.is_file():
        return fail(f"{EXAMPLE} not found: run this from the repository's root.")
    if TARGET.exists():
        return fail(f"{TARGET} already exists. Change it with `ansible-vault edit`.")
    profile = args.profile.strip()
    if not profile or "\n" in profile:
        return fail("--profile is empty or contains a newline.")

    password = getpass.getpass("Vault password: ")
    if not password:
        return fail("No password given.")
    vault = VaultLib([(DEFAULT_VAULT_ID_MATCH, VaultSecret(password.encode()))])

    values: dict = {}
    for host, keys in COPIED:
        path = HOST_VARS / host / "vault.yml"
        try:
            source = decrypt(vault, path)
        except AnsibleError:
            return fail(f"{path} did not decrypt with that password.")
        except (OSError, ValueError, yaml.YAMLError) as error:
            return fail(f"{path} could not be read: {error}.")
        missing = [key for key in keys if source.get(key) in (None, "")]
        if missing:
            return fail(f"{path} has no value for {', '.join(missing)}.")
        for key in keys:
            values[key] = source[key]
    values["vault_networking_dns_connections"] = [
        {"name": profile, "ignore_auto_dns": True},
    ]

    wanted = set(yaml.safe_load(EXAMPLE.read_text(encoding="utf-8")))
    if set(values) != wanted:
        extra = sorted(set(values) - wanted)
        absent = sorted(wanted - set(values))
        return fail(f"The result would not match the example (extra: {extra}, missing: {absent}).")

    order = [key for _, keys in COPIED for key in keys]
    order.insert(3, "vault_networking_dns_connections")
    lines = [
        "---",
        "# forge-station's private values, written by scripts/forge-station-vault-setup.py",
        "# for the cut-over (#1969). The names are vault.yml.example's.",
    ]
    for key in order:
        if key in COMMENTS:
            lines += ["", f"# {COMMENTS[key]}"]
        lines.append(yaml.safe_dump({key: values[key]}, default_flow_style=False,
                                    sort_keys=False, width=4096).rstrip("\n"))
    plaintext = "\n".join(lines) + "\n"

    if yaml.safe_load(plaintext) != values:
        return fail("The file built does not read back as the values copied.")

    encrypted = vault.encrypt(plaintext.encode())
    TARGET.write_bytes(encrypted)
    TARGET.chmod(0o600)

    if decrypt(vault, TARGET) != values:
        TARGET.unlink()
        return fail(f"{TARGET} did not decrypt to the values copied, so it was removed.")

    for key in order:
        print(f"wrote {key}")
    print(f"{TARGET}: {len(values)} keys, encrypted, checked by decrypting it again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
