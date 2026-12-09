# Google Drive on forge-station: a bezapool dataset at ~/GoogleDrive

Drive syncs two ways through Insync on both workstations. On the laptop the folder is an ordinary one in the home directory. On forge-station it is the ZFS dataset `bezapool/googledrive`, mounted straight at `~/GoogleDrive`: the Drive is too big for the NVMe home, and the path is the laptop's, so a path written into a document on one machine is right on the other. `roles/insync` creates the dataset when a host sets `insync_drive_dataset` (#2031).

Insync cannot tell a dataset that failed to mount from a folder somebody emptied, so three things keep it from ever looking at the folder underneath:

- The folder under the mount belongs to root, has mode `0000` and is immutable, so nothing can be read from it or written into it.
- Insync's autostart unit (`app-insync@autostart.service`) has `ConditionPathIsMountPoint=` on the folder, in `/etc/systemd/user/`.
- `zfs-mount.service` waits for the home directory's filesystem (`WantsMountsFor=`), so `/home` is never mounted over the dataset at boot.

The condition covers the start at login. Insync started by hand from the menu is not that unit, and there the closed folder is the only guard: if the folder looks empty or unreadable, quit Insync and check the mount (part 4) before anything else.

## 1. Apply

```bash
cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure && ansible-playbook ansible/site.yml --limit forge-station --tags insync
```

The run stops, changing nothing, if `~/GoogleDrive` already holds files or is some other mount.

## 2. Check

```bash
ssh forge-station 'findmnt -no SOURCE,FSTYPE ~/GoogleDrive; stat -c "%U:%G %a" ~/GoogleDrive; zfs get -H -o property,value mountpoint,mounted bezapool/googledrive; systemctl cat zfs-mount.service | grep -A1 "10-after-home"; cat /etc/systemd/user/app-insync@autostart.service.d/10-drive-mounted.conf'
```

`bezapool/googledrive zfs`, the admin user as owner with `755`, `mounted yes`.

## 3. Sign in to Insync, once

This is done at forge-station's own desktop, signed in as `<admin>`; Insync keeps the account in its own database and nothing in the repository holds it.

Open Insync from the application menu, sign in with the Google account, and set the folder it syncs to as `~/GoogleDrive`, the same answer as on the laptop, before the first sync starts. Insync's command line can add the account too (`insync account add --help`: `-c gd` for Google Drive, `-p` for the path, `-e` for how Google's own Docs, Sheets and Slides are kept: `LINK`, `MS_OFFICE` or `OPEN_DOCUMENT`). The laptop keeps them as links (`.gdsheet` and the like).

Insync writes `~/.config/autostart/insync.desktop` on its first run, which is what makes it start at login as `app-insync@autostart.service`. After the sign-in, check the condition is attached to it:

```bash
systemctl --user show app-insync@autostart.service -p DropInPaths -p ConditionResult
```

The first sync downloads the whole Drive. `insync status` says where it is.

## 4. If the folder looks wrong

```bash
findmnt ~/GoogleDrive || echo "not mounted"
```

Not mounted means the pool did not import or the dataset did not mount; Insync's autostart will have been skipped by its condition. Quit Insync if it was started by hand (`insync quit`), fix the pool (`zpool status bezapool`, `systemctl status zfs-import@bezapool zfs-mount`), then `sudo zfs mount bezapool/googledrive` and start Insync again.

## Where Drive and the share are, from each device

| | Google Drive | The share (`bezapool/files`) |
|---|---|---|
| forge-station | `~/GoogleDrive` (Insync, this runbook) | `/bezapool/files`; read-only for the admin user, who is not in the `bezashare` group |
| Laptop | `~/GoogleDrive` (Insync) | `/mnt/bezashare` (SMB `//10.10.10.10/files`) |
| Phone | the Drive app | File Browser, `files.bezaforge.dev`, read-only, over WireGuard away from home |

The monthly one-way copy on `backuppool/gdrive` (`roles/gdrive-replica`) is separate from all of these and is the undo for a mistake made in Drive, since a deletion reaches every synced copy. It is the current copy plus what changed each month, kept for twelve months, not a full copy a month. `bezapool/googledrive` is not snapshotted.

## The share's live Drive mount, retired

Until 2026-12-07 the share had a `GoogleDrive` folder: a live read-write rclone mount of Drive, built in June 2026 so the agent VMs could reach Drive without each keeping a copy. Those VMs are gone, File Browser never showed it over NFS, and every machine now syncs Drive itself, so `roles/fileshare` removes it: the mount unit, its cache at `/bezapool/rclone-cache`, its rclone configuration with the read-write Drive token, and the empty folder. Deploy `fileshare` before `restic-gcs`, which drops the exclude that kept the mount out of the off-site backup:

```bash
cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure && ansible-playbook ansible/site.yml --limit forge-station --tags fileshare
```

```bash
ssh forge-station 'findmnt /bezapool/files/GoogleDrive; ls -d /bezapool/files/GoogleDrive /bezapool/rclone-cache /home/bezashare/.config/rclone; systemctl is-enabled rclone-gdrive-mount.service'
```

Nothing mounted, three "No such file", and `not-found`. Then:

```bash
cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure && ansible-playbook ansible/site.yml --limit forge-station --tags restic-gcs
```

```bash
cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure && ansible-playbook ansible/site.yml --limit forge-ops --tags filebrowser
```

The mount's own values (`vault_fileshare_drive_*`) were removed from forge-station's encrypted vars on 2026-12-08. Its OAuth client is the one the monthly Drive replica uses (`vault_gdrive_replica_*`), so it stays at Google. The mount's token was not revoked: Google revokes a grant, not one token, and that would have cut off the replica too. It lapses after six months unused.
