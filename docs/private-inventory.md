# The private inventory

This repository is public, so it holds no secret, not even an encrypted one. The secrets and the values that are private without being secret live in a second, private repository, which Ansible reads as a second inventory.

```text
<projects>/
├── bezaforge-infrastructure/     public: roles, playbooks, inventory, *.example
└── bezaforge-secrets/            private
    ├── hosts.yml                 holds no hosts; makes the folder an inventory
    ├── group_vars/<group>/vault.yml
    └── host_vars/<host>/
        ├── vault.yml             encrypted with ansible-vault
        └── private.yml           plain text: private, not secret
```

`ansible.cfg` names both inventories, so every command here works as it would with one. Every playbook starts with `private-inventory.yml`, which stops the run if the private half was not read.

## What goes where

| Kind of value | Where |
|---|---|
| Passwords, tokens, keys | `vault.yml`, encrypted |
| Private, but no secret: a place, a private project's name | `private.yml` |
| Everything else | `ansible/inventory/` here |

The `vault.yml.example` files here list the names each `vault.yml` must define, with placeholder values. Add a new name to both. `.gitignore` keeps a real `vault.yml` or `private.yml` from being committed here.

## Editing

From this repository's root, where Ansible finds the password by itself:

```bash
ansible-vault edit ../bezaforge-secrets/host_vars/forge-ops/vault.yml
```

Then commit in `bezaforge-secrets`.

## A new control machine

Clone both repositories into the same folder, and store the two passwords in the keyring (`scripts/ansible-keyring`).
