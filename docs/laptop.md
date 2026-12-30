# The laptop's Ansible

> **Moved here on 2026-11-29** from the `ansible-arch` repository, history kept (ADR 0017). The laptop is the host `laptop` in `ansible/inventory/hosts.yml`. It is in the group `workstations` and in the capability groups `arch`, `development`, `nvidia`, `laptop_hardware` and `winboat`; the `Workstations, …` plays at the end of `ansible/site.yml` give each group its roles, so the laptop gets the roles of every group it is in. Its roles are in `ansible/roles/` with the servers'; `#1982` recuts them into capabilities the machines share. A fleet update (`update.yml`) and the fleet health checks leave workstations out.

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
| `laptop` | Physical dev laptop (NVIDIA, Hyprland, DisplayLink) | local on itself, SSH from forge-station |

## Prerequisites

```bash
# Install Ansible
sudo pacman -S ansible

# Install required collections (shared with the rest of ansible/)
ansible-galaxy collection install -r ansible/requirements.yml
```

Since 2026-12-07 work runs on either workstation. A run that starts on the laptop configures it locally, as before; a run from forge-station reaches it over SSH at the first of its addresses that answers (docked Ethernet, home Wi-Fi, WireGuard), and leaves it out of the run when none does (`group_vars/workstations`, `roles/workstation-reach`). Both workstations get their access to the fleet (SSH aliases, pinned host keys, their key on every server) from `roles/control-node`; see `docs/runbooks/control-node.md`.

## Usage

From the repository root:

```bash
# Full run of the laptop
ansible-playbook ansible/site.yml --limit laptop --ask-become-pass --ask-vault-pass

# Single role
ansible-playbook ansible/site.yml --limit laptop --tags editor --ask-become-pass --ask-vault-pass

# Reduced-blast-radius run. NOT a dry run: four tasks set `check_mode: false`,
# so this really creates directories under $HOME and still prompts for sudo.
ansible-playbook ansible/site.yml --limit laptop --check --diff --ask-become-pass --ask-vault-pass

# List the laptop's tasks (needs neither password)
ansible-playbook ansible/site.yml --limit laptop --list-tasks
```

### Private values

Each host keeps its private values — the desktop user, and the DNS servers,
search domain and NetworkManager profile names for its home network — in
`../bezaforge-secrets/host_vars/<hostname>/vault.yml`, encrypted with `ansible-vault`.
That is the private inventory (`docs/private-inventory.md`).
`vault.yml.example` in `ansible/inventory/host_vars/<hostname>/` lists every name the file must define, with
placeholder values. Any run that applies changes needs `--ask-vault-pass`;
`--syntax-check` and `--list-tasks` do not.

On a new host:

```bash
cp ansible/inventory/host_vars/<hostname>/vault.yml.example ../bezaforge-secrets/host_vars/<hostname>/vault.yml
# edit the values, then:
ansible-vault encrypt ../bezaforge-secrets/host_vars/<hostname>/vault.yml
```

## Roles

The `Workstations, …` plays in `ansible/site.yml` are authoritative for which group brings which role and the execution order; this table is a description of what each one does.

| Role | Description | Conditional |
|------|-------------|-------------|
| `base` | Core packages, paru (AUR helper), locale, timezone, hostname, kernels, bootloader (GRUB with `grub-btrfs` snapshot entries), mkinitcpio presets, snapper, zram, reflector | — |
| `networking` | NetworkManager, wireguard-tools, avahi, nss-mdns, bind, systemd-resolvconf — **unconditional**. Only the Wi-Fi packages (iwd, iw, wireless_tools, wireless-regdb) and the regulatory domain (`networking_wifi_regdom`, role default `US`, written to `/etc/conf.d/wireless-regdom` and applied with `iw reg set` when a wireless device is present) gate on `wifi`; the per-profile DNS block gates on `networking_dns_manage` (role default `true`) and runs only for the profiles named in `networking_dns_connections`; the WireGuard profile, switched from the tray icon, is written from `networking_wireguard` when a host sets it (the laptop does; its keys are in the vault) | per-flag |
| `bluetooth` | bluez, bluez-utils | `bluetooth` |
| `audio` | Full PipeWire stack | — |
| `gpu-nvidia` | nvidia-open-dkms, CUDA, cuDNN | `gpu_nvidia` |
| `desktop-kde` | KDE Plasma 6, SDDM, fonts. NumLock on at the login screen (`/etc/sddm.conf.d/numlock.conf`) and in Plasma (`~/.config/kcminputrc`). Obsidian and Betterbird start at login (`plasma_start_apps`: `~/.config/autostart` and a KWin window rule each) and open on the third desktop in every activity | — |
| `desktop-hyprland` | Hyprland, uwsm, wofi, dunst, grim | `hyprland` |
| `shell` | zsh, plugins, starship, default shell | — |
| `terminal` | kitty, zellij, tmux | — |
| `editor` | Neovim | — |
| `dev-tools` | git, docker, languages, CLI utilities | — |
| `ai-tools` | Antigravity CLI (`agy`), Antigravity 2.0, Antigravity IDE, Codex CLI, ChatGPT desktop, OpenCode, Never4gA, and Goose and Cherry Studio for the local models on forge-station's Lemonade. Install-if-absent — Antigravity 2.0 is Google's AppImage, which updates itself, the IDE is an AUR package that updates with the system through paru, `agy` lives in `~/.gemini/bin`, where the IDE runs it as its backend, and is updated by both the IDE and itself, and Never4gA is installed from its repository's `main` and moves forward with `uv tool upgrade never4ga`. Claude, ChatGPT and Antigravity 2.0 start at login from `~/.config/autostart` (`ai_tools_autostart`); all three start in the tray without their windows: Claude through its own `--startup`, ChatGPT and Antigravity through `~/.local/bin/start-in-tray`, which closes their windows once their tray icons are up. Antigravity stays running only with its "Run in background" setting on. Auth is never automated; see `~/POST-INSTALL.md` | `ai_tools` |
| `writing-check` | LanguageTool and writing-check, a local page that checks writing before it is submitted: grammar from LanguageTool, proofreading from Ollama, AI detection from Open Pangram on the GPU. Installed as a uv tool from its repository's `main`; the units are in the dotfiles `systemd` package and the gated model download is a manual step in `~/POST-INSTALL.md` | `writing_check` |
| `apps` | firefox, discord, obsidian, libreoffice, etc. | — |
| `apps-aur` | bitwarden, vscode, jetbrains-toolbox, slack, zoom, Claude Desktop, Betterbird (which replaced Thunderbird, and removes it), etc. | — |
| `aur-audit` | Weekly read-only AUR supply-chain audit — maintainer churn detection, user timer, `--self-test` | — |
| `winboat` | WinBoat host side for running Microsoft 365 in a Windows container: package and a fix for the executable bits its PKGBUILD strips, a `winboat` launcher, `iptable_nat`, a nodatacow `~/winboat` subvolume, and a 0600 compose file. The Windows VM itself is created by hand, through WinBoat's own setup wizard | `winboat` |
| `printing` | CUPS, sane-airscan, Canon PIXMA driver | `printing` |
| `hardware` | DisplayLink, iOS tools, Plymouth | per-flag |
| `insync` | Insync + Dolphin plugin | `insync` |
| `drive-rclone` | The read-write Drive remote `gdrive-rw` in `~/.config/rclone/rclone.conf`, for pipelines that need a folder's Drive link or a checked upload. Written from `group_vars/workstations/vault.yml` only where no config exists, then left to rclone, which refreshes its token in place. The token is made by hand with `rclone config` and copied into the vault by `scripts/drive-rclone-vault-setup.py` | — |
| `syncthing` | Peer-to-peer file sync: the same role the servers use, as the user's own service, with the vault and the one-way Projects folder from host_vars | `syncthing` |
| `dotfiles` | Clone dotfiles repo, GNU Stow deploy | — |
| `workstation-firewall` | UFW, default deny incoming: everything from the admin laptop and the management VLAN, SSH from every WireGuard device, then per service (Lemonade, NFS, Samba, Sunshine, KRdp, node_exporter) from its own sources, each only on a host that runs it. Allow rules go in before UFW is enabled, so a run over SSH keeps its session. Docker-published ports bypass it (see the role's defaults). On forge-station; the laptop has none | `firewall` |
| `workstation-services` | Enable all system + user systemd services (renamed from `services`) | per-flag |

## Host Variables

Machine differences are controlled by feature flags in `ansible/inventory/host_vars/`. Each role checks its relevant flag before running:

```yaml
# inventory/host_vars/<hostname>/vars.yml (excerpt)
gpu_nvidia: false
hyprland: false
bluetooth: false
wifi: false
printing: true
insync: true
firewall: false
```

No duplicate roles, no separate playbooks — variables drive the differences.

Host flags have no default anywhere, and **a flag left out is a hard failure, not a skip** — Ansible treats an undefined variable in a `when:` as fatal, so the play aborts on that host part-way through. Every flag must appear in every host_vars file, including the ones set to `false`.

Role-internal tunables are different and *do* have defaults, in that role's `defaults/main.yml` (`ai-tools`, `networking`, `winboat`).

## Structure

The laptop's files are spread through `ansible/` like any other host's:
`inventory/hosts.yml` (group `workstations` and its capability groups), `inventory/host_vars/laptop/`
(`vars.yml`, `vault.yml.example`), its roles in
`roles/`, and the `Workstations, …` plays at the end of `site.yml`.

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
