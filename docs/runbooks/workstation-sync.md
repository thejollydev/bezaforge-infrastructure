# Runbook — Workstation sync between the laptop and forge-station

> **Placeholders:** `<user>` is the workstation user (`workstation_user`),
> and `<vault>` is the knowledge vault's folder name (`knowledge_vault_name`).
> Both values are in the encrypted vars. `<gitea-user>` is your account on
> the self-hosted Gitea.

The laptop and forge-station keep the same home folders, both ways, by
Syncthing (ADR 0015, ADR 0016, #1974). This replaces what the hypervisor did
before the cut-over: a third copy of the vault on `bezapool/vault`, and a
one-way, secret-free copy of the laptop's `~/Projects` on `bezapool/projects`.
Both of those stopped at the cut-over (#1969) and are frozen as they were on
2026-12-05.

| Folder | Path in each home | Notes |
|---|---|---|
| the vault | `Vaults/<vault>` | `.git`, `/.trash` and Obsidian's window layout and cache stay out |
| `projects` | `Projects` | `.git` included; build output stays out |
| `life`, `documents`, `pictures`, `videos`, `music`, `desktop`, `downloads` | `Life`, `Documents`, … | |
| `calibre-library` | `Calibre Library` | |
| `dotfiles` | `dotfiles` | `.git` included, so both machines run the same checkout |
| `claude-projects` | `.claude/projects` | each project's `memory/` stays out |
| `codex-sessions` | `.codex/sessions` | |
| `antigravity-conversations` | `.gemini/antigravity-cli/conversations` | |

The list is `syncthing_home_folders` in `group_vars/all`. Build output is
`syncthing_build_ignore_patterns`, marked `(?d)` so Syncthing may delete
an ignored directory that blocks a deletion. Folders named `build` and
`dist` are not in it: they sync, because some hold tracked source.

What else this changes:

- **forge-station commits the vault** (ADR 0015, point 3). It is the only
  machine with `never4ga-vault-commit.timer` enabled (`vault_committer`,
  `roles/dotfiles`). The laptop's timer is stopped and disabled.
- **forge-station commits `~/dotfiles` too**, straight to `main` every
  15 minutes (`dotfiles-commit.timer`), for the same reason: Syncthing
  carries the repository's `.git`, so only one machine may commit it.
- **forge-station runs the sync check** for the vault and every folder above.
  It names a folder when the same version of a file has waited 15 minutes to
  reach either machine, and any conflict copy, `.git` included.
- **A container that writes into a shared folder must write as the
  workstation user.** Syncthing runs as that user, so files a container owns
  as its own uid (WordPress's `www-data` is 33) stop syncing. Give the
  image's user the uid 1000, as petoskey-coc's `docker/wordpress/Dockerfile`
  does.
- **File Browser's `projects` source is forge-station's real `~/Projects`**,
  read-only, with whatever secrets the project trees hold (chosen
  2026-12-06). forge-station exports it through a bind mount at
  `/srv/nfs/projects`, so the home keeps its 0700. File Browser reads as
  1500:1500, so a file only its owner may read (mode 0600) does not open
  there.
- **The off-site backup takes the same folders from a btrfs snapshot**
  (ADR 0016). Each night `bezaforge-restic-backup.sh` snapshots `/home`
  read-only to `/home/.restic-snapshot`, backs up the vault, every shared
  folder and Syncthing's identity from it, then deletes the snapshot.
  Build output and Claude Code's `memory/` folders are left out.
  `bezapool/vault` is no longer a source.

Every `ansible-playbook` command below prompts for the vault password, so it
needs your own terminal.

---

## 1. Land the pull request

`git land` on the branch, as usual.

## 2. Give forge-station the hypervisor's Syncthing identity

forge-station takes forge-hypervisor's device ID, which the laptop already
trusts, so the laptop needs no new pairing. The identity is in the
cut-over's archive. From the laptop:

```bash
mkdir -m 0700 /tmp/st-identity
```

```bash
tar -xzf ~/GoogleDrive/Backups/Homelab/forge-hypervisor-final_2026-12-05.tgz -C /tmp/st-identity home/vaultsync/.local/state/syncthing/cert.pem home/vaultsync/.local/state/syncthing/key.pem
```

```bash
ssh 10.10.10.10 'install -d -m 0700 ~/.local/state/syncthing'
```

```bash
scp -p /tmp/st-identity/home/vaultsync/.local/state/syncthing/cert.pem /tmp/st-identity/home/vaultsync/.local/state/syncthing/key.pem 10.10.10.10:.local/state/syncthing/
```

```bash
ssh 10.10.10.10 'chmod 0600 ~/.local/state/syncthing/key.pem'
```

```bash
rm -r /tmp/st-identity
```

The role keeps these files: `syncthing generate` writes `config.xml` next
to an existing key and leaves the key alone. It then checks the device ID
against `syncthing_device_id` in host_vars and stops if they differ.

## 3. Clear the way on forge-station

### The `~/.claude` link

stow folded `~/.claude` into one link to the dotfiles repository on
2026-12-05, before `claude` was stowed with `--no-folding`. Syncthing would
write `.claude/projects` through that link into the repository, so the
syncthing role refuses any folder whose path runs through a symlink. The
link holds nothing of its own (the repository's tree was clean on
2026-12-06). On forge-station:

```bash
readlink ~/.claude
```

It should print `dotfiles/claude/.claude`. If so, remove the link (the
link only, not what it points to):

```bash
rm ~/.claude
```

Part 6 stows the files back into a real directory.

### The old dotfiles checkout

forge-station's `~/dotfiles` is the clone the dotfiles role made on
2026-12-05, still at #70, while the laptop's has moved on. If both trees
met in Syncthing, every file that differs, `.git`'s own included, would
end as a conflict. Move forge-station's aside **right before part 4**, so
Syncthing fills an empty folder from the laptop. Until it does, the links
stow made into `~/dotfiles` (`.zshrc` among them) point at nothing, so do
it from a shell that is already open, and keep that shell until part 4 is
done. On forge-station:

```bash
git -C ~/dotfiles status --short
```

It should print nothing; commit and push anything it lists first. Then:

```bash
mv ~/dotfiles ~/dotfiles.pre-sync
```

The links come back by themselves once Syncthing has sent the folder,
because they are relative (`dotfiles/zsh/.zshrc`). Delete
`~/dotfiles.pre-sync` once part 9 has passed.

## 4. Apply forge-station, then the laptop

```bash
ansible-playbook ansible/site.yml --limit forge-station --tags syncthing,nfs-server,restic-gcs --ask-become-pass --ask-vault-pass
```

This installs Syncthing, adds the laptop and every shared folder, bind-mounts
`~/Projects` at `/srv/nfs/projects` and exports it, and deploys the new
backup script. `dotfiles` is left for part 6, because it refuses to enable
the vault commit until the vault has its history.

```bash
ansible-playbook ansible/site.yml --limit laptop --tags syncthing,dotfiles --ask-become-pass --ask-vault-pass
```

This replaces forge-hypervisor with forge-station as the peer, shares every
folder, and stops and disables the laptop's vault commit timer. What the
laptop changed after its last commit reaches forge-station as files, and
forge-station commits it in part 6.

**The first sync is long.** forge-station's folders are empty, so it only
receives, and nothing on the laptop changes. `Projects` alone is about
62 GB without build output; on Wi-Fi at about 4 MB/s that is four hours or
more. Dock the laptop or plug it in for this. Watch it on the laptop at
<http://127.0.0.1:8384>.

## 5. Give forge-station's vault its history

Syncthing never carries `.git`. Once the vault folder shows "Up to Date" on
both machines, put the history under the synced files without touching
them. On forge-station:

```bash
git clone --no-checkout git@github.com:thejollydev/<vault>.git /tmp/vault-history
```

```bash
mv /tmp/vault-history/.git ~/Vaults/<vault>/.git && rmdir /tmp/vault-history
```

```bash
git -C ~/Vaults/<vault> reset
```

`reset` (mixed, the default) rebuilds the index from `HEAD` and leaves the
files as Syncthing wrote them. `git status` then shows only what the laptop
changed since its last commit.

Add the other two push URLs, as every repository has:

```bash
git -C ~/Vaults/<vault> remote set-url --add --push origin git@github.com:thejollydev/<vault>.git
```

```bash
git -C ~/Vaults/<vault> remote set-url --add --push origin git@gitlab.com:thejollydev/<vault>.git
```

```bash
git -C ~/Vaults/<vault> remote set-url --add --push origin ssh://git@git.bezaforge.dev:2222/<gitea-user>/<vault>.git
```

forge-station's SSH key must be able to push to all three. Check with
`git -C ~/Vaults/<vault> push --dry-run origin`.

## 6. Turn on forge-station's vault commit

First make sure forge-station's vault holds everything its history does.
The vault's git tracks Obsidian's settings and plugins, and until
2026-12-06 Syncthing left `.obsidian` out, so a commit from a copy without
it would delete them from the history. On forge-station:

```bash
git -C ~/Vaults/<vault> status --short
```

Only what the laptop changed since its last commit belongs here. A line
starting ` D .obsidian/` means `.obsidian` has not arrived yet: apply both
machines with `--tags syncthing` (the vault's ignore patterns now let it
through) and look again once the vault is Up to Date. Then:

```bash
ansible-playbook ansible/site.yml --limit forge-station --tags dotfiles --ask-become-pass --ask-vault-pass
```

This stows `claude` file by file into the new `~/.claude`, and every package
again from the synced `~/dotfiles`, checks the vault
has its `.git`, and enables `never4ga-vault-commit.timer`.

## 7. Point File Browser at the real Projects

forge-ops still mounts the frozen `/bezapool/projects`. A mount's source
cannot change while it is mounted, so stop File Browser and unmount it
first. On forge-ops:

```bash
sudo docker stop filebrowser
```

```bash
sudo umount /mnt/filebrowser/projects
```

Then, from the laptop:

```bash
ansible-playbook ansible/site.yml --limit forge-ops --tags common,filebrowser --ask-become-pass --ask-vault-pass
```

`common` mounts `10.10.10.10:/srv/nfs/projects` and `filebrowser` starts the
container again. Check with `findmnt /mnt/filebrowser/projects` on forge-ops.

## 8. Run the backup once

On forge-station:

```bash
sudo systemctl start bezaforge-restic-backup.service
```

```bash
journalctl -u bezaforge-restic-backup.service -e
```

The log should show the snapshot, the backup, the prune, and no
`/home/.restic-snapshot` left afterwards (`sudo btrfs subvolume list /home`).
The first run uploads everything new and takes a while.

## 9. Check it

- On both machines, every folder is "Up to Date" in Syncthing's page, with
  the other machine connected.
- Change a file in the vault on the laptop. Within 15 minutes it is a commit
  on GitHub, made by forge-station.
- `systemctl --user is-enabled never4ga-vault-commit.timer dotfiles-commit.timer`
  says `disabled` twice on the laptop and `enabled` twice on forge-station.
- File Browser's `projects` source shows today's files, `.git` folders
  included.
- `restic snapshots --latest 1` (as root, with `/etc/bezaforge/restic.env`
  sourced) lists paths under `/home/.restic-snapshot/<user>/`.

## 10. Give the sync check somewhere to report

The check runs on forge-station and logs to the journal. To have it push
Uptime Kuma's "in sync" and "conflict copies" monitors again, copy
`vault_syncthing_insync_push_url` and `vault_syncthing_conflicts_push_url`
from forge-hypervisor's old encrypted vars into forge-station's
`vault.yml`, then apply forge-station with `--tags syncthing`.

## 11. Turn on Syncthing Tray

The syncthing role installs Syncthing Tray on both workstations, writes
its settings (`~/.config/syncthingtray.ini`, one connection to the local
Syncthing) where it has none, and starts it at login. Nothing to do by
hand: after the apply it is in the tray from the next login, or at once
if started from the application menu. In Plasma, the **Syncthing** applet can stand in for the icon:
System Tray Settings, Entries. The icon is plain when every folder is up
to date on this machine; the other machine's progress is under its
device in the tray's window. Dolphin shows each folder's state as an
emblem.

---

## Afterwards

- `bezapool/vault` and `bezapool/projects` keep their frozen copies and
  snapshots until they are destroyed (a separate, permanent step). Once
  they are, remove them from sanoid's list and from forge-station's
  `health_expected_mounts`.
- The laptop's vault `.git` stops moving once it no longer commits. Never4gA
  only reads it to find the repository.
