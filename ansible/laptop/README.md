# The laptop's Ansible

> **Moved here on 2026-11-29** from the `ansible-arch` repository, history kept (BezaForge ADR 0017). It is still self-contained in this folder while its roles are recut into capabilities shared with the rest of `ansible/` (#1982); until then, run it from here as below.

![Ansible](https://img.shields.io/badge/Ansible-EE0000?style=flat&logo=ansible&logoColor=white)
![Arch Linux](https://img.shields.io/badge/Arch_Linux-1793D1?style=flat&logo=arch-linux&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green?style=flat)

**Status:** ✅ Active, maintenance tempo.

Idempotent Ansible playbook for automated Arch Linux workstation provisioning and configuration management.

## Overview

A single playbook that fully configures an Arch Linux workstation from a minimal base install — packages, AUR helper, dotfiles, services, and system settings. Machine differences are handled via host variable feature flags, so one codebase can serve several machines — though today exactly one is managed.

**Targets:**
| Host | Role | Connection |
|------|------|------------|
| `jolly-LOQ-arch` | Physical dev laptop (NVIDIA, Hyprland, DisplayLink) | local |

## Prerequisites

```bash
# Install Ansible
sudo pacman -S ansible

# Install required collections (shared with the rest of ansible/)
ansible-galaxy collection install -r ../requirements.yml
```

The only managed host is local (`ansible_connection: local`). SSH key auth would be needed for a remote target; none exists today.

## Usage

```bash
cd ansible/laptop

# Full run against a single host
ansible-playbook site.yml -l jolly-LOQ-arch --ask-become-pass --ask-vault-pass

# Single role
ansible-playbook site.yml -l jolly-LOQ-arch --tags editor --ask-become-pass --ask-vault-pass

# Reduced-blast-radius run. NOT a dry run: four tasks set `check_mode: false`,
# so this really creates directories under $HOME and still prompts for sudo.
ansible-playbook site.yml -l jolly-LOQ-arch --check --diff --ask-become-pass --ask-vault-pass

# List all tasks (needs neither password)
ansible-playbook site.yml --list-tasks
```

### Private values

Each host keeps its private values — the desktop user, and the DNS servers,
search domain and NetworkManager profile names for its home network — in
`inventory/host_vars/<hostname>/vault.yml`, encrypted with `ansible-vault`.
`vault.yml.example` beside it lists every name the file must define, with
placeholder values. Any run that applies changes needs `--ask-vault-pass`;
`--syntax-check` and `--list-tasks` do not.

On a new host:

```bash
cp inventory/host_vars/<hostname>/vault.yml.example inventory/host_vars/<hostname>/vault.yml
# edit the values, then:
ansible-vault encrypt inventory/host_vars/<hostname>/vault.yml
```

## Roles

`site.yml` is authoritative for the role list and the execution order; this table is a description of what each one does.

| Role | Description | Conditional |
|------|-------------|-------------|
| `base` | Core packages, paru (AUR helper), locale, timezone, hostname, kernels, bootloader (GRUB with `grub-btrfs` snapshot entries), mkinitcpio presets, snapper, zram, reflector | — |
| `networking` | NetworkManager, wireguard-tools, avahi, nss-mdns, bind, systemd-resolvconf — **unconditional**. Only the Wi-Fi packages (iwd, iw, wireless_tools, wireless-regdb) and the regulatory domain (`networking_wifi_regdom`, role default `US`, written to `/etc/conf.d/wireless-regdom` and applied with `iw reg set` when a wireless device is present) gate on `wifi`; the per-profile DNS block gates on `networking_dns_manage` (role default `true`) and runs only for the profiles named in `networking_dns_connections` | per-flag |
| `bluetooth` | bluez, bluez-utils | `bluetooth` |
| `audio` | Full PipeWire stack | — |
| `gpu-nvidia` | nvidia-open-dkms, CUDA, cuDNN | `gpu_nvidia` |
| `desktop-kde` | KDE Plasma 6, SDDM, fonts | — |
| `desktop-hyprland` | Hyprland, uwsm, wofi, dunst, grim | `hyprland` |
| `shell` | zsh, plugins, starship, default shell | — |
| `terminal` | kitty, zellij, tmux | — |
| `editor` | Neovim | — |
| `dev-tools` | git, docker, languages, CLI utilities | — |
| `ai-tools` | Antigravity CLI (`agy`), Antigravity 2.0, Antigravity IDE, Codex CLI, ChatGPT desktop, OpenCode, Never4gA. Install-if-absent — the Antigravity tools update themselves, so their pinned versions are bootstrap only, and Never4gA is installed from its repository's `main` and moves forward with `uv tool upgrade never4ga`. Auth is never automated; see `~/POST-INSTALL.md` | `ai_tools` |
| `writing-check` | LanguageTool and writing-check, a local page that checks writing before it is submitted: grammar from LanguageTool, proofreading from Ollama, AI detection from Open Pangram on the GPU. Installed as a uv tool from its repository's `main`; the units are in the dotfiles `systemd` package and the gated model download is a manual step in `~/POST-INSTALL.md` | `writing_check` |
| `apps` | firefox, discord, thunderbird, obsidian, libreoffice, etc. | — |
| `apps-aur` | bitwarden, vscode, jetbrains-toolbox, slack, zoom, Claude Desktop, etc. | — |
| `aur-audit` | Weekly read-only AUR supply-chain audit — maintainer churn detection, user timer, `--self-test` | — |
| `winboat` | WinBoat host side for running Microsoft 365 in a Windows container: package and a fix for the executable bits its PKGBUILD strips, a `winboat` launcher, `iptable_nat`, a nodatacow `~/winboat` subvolume, and a 0600 compose file. The Windows VM itself is created by hand, through WinBoat's own setup wizard | `winboat` |
| `printing` | CUPS, sane-airscan, Canon PIXMA driver | `printing` |
| `hardware` | DisplayLink, iOS tools, Plymouth | per-flag |
| `insync` | Insync + Dolphin plugin | `insync` |
| `syncthing` | Peer-to-peer file sync | `syncthing` |
| `dotfiles` | Clone dotfiles repo, GNU Stow deploy | — |
| `services` | Enable all system + user systemd services | per-flag |

## Host Variables

Machine differences are controlled by feature flags in `inventory/host_vars/`. Each role checks its relevant flag before running:

```yaml
# inventory/host_vars/<hostname>/vars.yml (excerpt)
gpu_nvidia: false
hyprland: false
bluetooth: false
wifi: false
printing: true
insync: true
```

No duplicate roles, no separate playbooks — variables drive the differences.

Host flags have no default anywhere, and **a flag left out is a hard failure, not a skip** — Ansible treats an undefined variable in a `when:` as fatal, so the play aborts on that host part-way through. Every flag must appear in every host_vars file, including the ones set to `false`.

Role-internal tunables are different and *do* have defaults, in that role's `defaults/main.yml` (`ai-tools`, `networking`, `winboat`).

## Structure

```
ansible/laptop/
├── inventory/
│   ├── hosts.yml
│   └── host_vars/
│       └── jolly-LOQ-arch/
│           ├── vars.yml          # feature flags and settings
│           ├── vault.yml         # private values, ansible-vault encrypted
│           └── vault.yml.example # the names vault.yml must define
├── roles/
│   └── <role>/
│       ├── tasks/main.yml        # every role
│       ├── defaults/main.yml     # role-internal tunables, where needed
│       ├── templates/            # base, ai-tools, networking
│       ├── files/                # aur-audit
│       └── handlers/             # networking
├── site.yml
└── ansible.cfg
```

## Stack

- **Ansible** — configuration management
- **community.general** — `pacman` module for native packages
- **kewlfft.aur** — `aur` module wrapping `paru` for AUR packages
- **GNU Stow** — dotfiles symlink management

## Notes

**Applying is a manual step.** A merged change to this repository has not
changed any machine until `ansible-playbook` is run against it. Apply, then
apply again — the second run should report `changed=0`.

**AUR builds are not reviewed during an apply.** The `aur` module runs paru
with `--noconfirm`. paru run by hand presents PKGBUILDs for review; that
guarantee is the *absence* of a `SkipReview` setting, asserted in
`roles/base`.

**Checks run on every pull request.** The repository's `.github/workflows/ci.yml`
runs `yamllint` and `ansible-lint` over all of `ansible/`, this folder included;
`ansible-lint` runs the syntax check of this `site.yml` too. It never applies
anything and needs no vault password.
