# Pool reshape: the share to bezapool, the SSHD to backuppool, the Reds striped

Step 6 of the tower plan, #1972. Run on forge-hypervisor, by hand, before the
wipe. It leaves the layout forge-station takes over:

| Pool | Disks | Holds |
|---|---|---|
| `bezapool` | the two 4 TB WD Reds, **striped**, about 7.2 TiB | originals: `files` (the share), `vault`, `projects`, and later Insync's Drive folder |
| `backuppool` | the 2 TB Seagate SSHD | copies: `forge-ops-backup`, `forge-erp-backup`, `gdrive` (monthly) |

The order keeps two copies of every piece of data until the last step. The
stripe (part 8) is the only step that cannot be undone, and it comes last.

The pull request that repoints every job (branch `pool-reshape`) lands **in
part 5, not before**. Landed early, a fleet update would point the jobs at
datasets that do not exist yet.

## Before you start

- **SMART on the SSHD.** It is about to hold every backup. A long self-test
  takes about 4 hours (221 minutes), and the disk stays usable while it runs:

  ```bash
  ssh root@10.10.10.10 smartctl -t long /dev/disk/by-id/ata-ST2000DX002-2DV164_Z4ZCXJP4
  ```

  Read the result when it is done. The line wanted is
  `Completed without error`:

  ```bash
  ssh root@10.10.10.10 smartctl -l selftest /dev/disk/by-id/ata-ST2000DX002-2DV164_Z4ZCXJP4
  ```

- **Not while #1962 borrows the SSHD's SATA cable.**
- **Daytime.** The jobs that write to these datasets run between 02:30 and
  04:00. Start after 05:00 and finish the same day.
- **A fresh off-site copy.** The last restic run succeeded:
  `ssh root@10.10.10.10 systemctl status bezaforge-restic-backup.service`.

Everything below runs as root on forge-hypervisor (`ssh root@10.10.10.10`)
unless it says otherwise.

## 1. Pause the writers

```bash
systemctl stop sanoid.timer bezaforge-syncoid.timer gdrive-replica.timer bezaforge-restic-backup.timer bezaforge-restic-check.timer
ssh -t <you>@10.10.20.20 sudo systemctl stop bezaforge-db-dumps.timer bezaforge-backup-rsync.timer forge-erp-backup.timer
```

sanoid is paused so it cannot prune a snapshot that a `zfs send` below is
in the middle of sending.

## 2. Move the share onto bezapool

The share is 360 KB. Its Samba share, its live Drive mount and File Browser
go down until part 5.

Stop File Browser first, wherever it runs, since it holds the share open:

- **Still in CT 104** (its move to forge-ops, #1968, not yet run; this is
  how the reshape ran on 2026-12-03): `pct shutdown 104`. The container
  bind-mounts `/sharepool/files` and `/bezapool/gdrive`; part 4 points it at
  the new paths.
- **On forge-ops:** `ssh <admin>@10.10.20.20`, then
  `sudo docker stop filebrowser && sudo umount /mnt/filebrowser/files /mnt/filebrowser/gdrive`.

Then on the hypervisor:

```bash
systemctl stop smbd rclone-gdrive-mount
zfs snapshot sharepool/files@reshape
zfs send -R sharepool/files@reshape | zfs recv -u bezapool/files
zfs set mountpoint=/bezapool/files bezapool/files
diff -r /sharepool/files /bezapool/files && echo SAME
```

Setting the mountpoint mounts the dataset; a `zfs mount` after it fails
with "already mounted".

`SAME` is the line wanted. The GoogleDrive folder inside the share is an
empty mount point while the mount is stopped, so it compares equal.

## 3. Replace sharepool with backuppool

```bash
zpool export sharepool
systemctl disable zfs-import@sharepool.service
zpool labelclear -f /dev/disk/by-id/ata-ST2000DX002-2DV164_Z4ZCXJP4-part1
zpool create -o ashift=12 -O compression=lz4 -O atime=off -O xattr=sa backuppool /dev/disk/by-id/ata-ST2000DX002-2DV164_Z4ZCXJP4
systemctl enable zfs-import@backuppool.service
zpool status backuppool
```

The pool is exported, not destroyed, so `bezapool/files` is checked before
anything is lost. Its disk label is then cleared, which is what makes the
old pool unrecoverable. The new pool gets bezapool's settings: 4K sectors,
lz4, no access times, xattrs in the inode. `zpool create` may refuse the
disk's old partition table; add `-f` after `zpool create` if it does.

## 4. Copy the backup datasets to backuppool

About 710 GB, nearly all of it `gdrive`. Expect one to two hours. The
hypervisor has no tmux or screen, so the copy runs as its own unit, which
survives a dropped SSH session. Smallest first, so a mistake shows in
seconds:

```bash
systemd-run --unit=pool-reshape-copy --collect bash -c 'for ds in forge-erp-backup forge-ops-backup gdrive; do echo "== $ds start $(date +%T)"; zfs snapshot bezapool/$ds@reshape && zfs send -R bezapool/$ds@reshape | zfs recv -u backuppool/$ds && zfs set mountpoint=/backuppool/$ds backuppool/$ds && echo "== $ds done $(date +%T)" || { echo "STOPPED at $ds"; exit 1; }; done; zfs list -o name,used,compression,mountpoint -r backuppool'
journalctl -fu pool-reshape-copy
```

`-R` carries each dataset's snapshots and properties, `gdrive`'s zstd
compression included. sanoid prunes the snapshots to the new retention
once it runs again.

**If File Browser is still in CT 104,** point its two bind mounts at the new
paths and start it. The CT is not managed by Ansible any more, so this is by
hand:

```bash
sed -i -e 's#^lxc.mount.entry: /sharepool/files #lxc.mount.entry: /bezapool/files #' -e 's#^lxc.mount.entry: /bezapool/gdrive #lxc.mount.entry: /backuppool/gdrive #' /etc/pve/lxc/104.conf
grep lxc.mount.entry /etc/pve/lxc/104.conf
pct start 104 && pct status 104
```

## 5. Land and deploy the repointing PR

Land the `pool-reshape` pull request (`git land <number>`), then, from the
repository on the laptop:

```bash
git pull -q
ansible-playbook ansible/site.yml --limit forge-hypervisor --tags fileshare,sanoid,restic-gcs,gdrive-replica,nfs-server --ask-vault-pass
ansible-playbook ansible/site.yml --limit forge-ops --tags common,docker,backups,forge-erp --ask-become-pass --ask-vault-pass
```

Add `filebrowser` to the forge-ops tags only if File Browser already runs on
forge-ops. While it is still in CT 104, the tag would start a second one with
no database and no logins; its move has its own runbook
(`filebrowser-on-forge-ops.md`).

`docker` is in the list because Docker's drop-in on forge-ops holds a
`RequiresMountsFor=` on the old backup mount, which `common` unmounts. The
docker role rewrites the drop-in from `nfs_mounts` and restarts Docker once:
every container on forge-ops restarts, AdGuard included, and for that minute
the fleet resolves through forge-edge.

The hypervisor run:

- brings the share up on `/bezapool/files` and the Drive mount inside it
- points sanoid, restic and the Drive copy at the new paths, with the Drive
  copy monthly
- exports `/backuppool/forge-ops-backup` and File Browser's three sources,
  at their new paths, from `/etc/exports.d`

The forge-ops run unmounts `/mnt/bezapool/forge-ops-backup`, mounts the new
export at `/mnt/backuppool/forge-ops-backup`, and points the dumps, the
rsync and the ERPNext push at backuppool. It also mounts File Browser's
sources from their new paths (`/bezapool/files`, `/backuppool/gdrive`),
whether or not File Browser runs there yet.

Then remove the old hand-kept export, the `/bezapool/forge-ops-backup` line
in `/etc/exports`, and reload:

```bash
sed -i '\#^/bezapool/forge-ops-backup #d' /etc/exports
exportfs -ra && exportfs -v
```

`exportfs -v` should list only `/backuppool/forge-ops-backup`, for both
forge-ops addresses.

Pause the Uptime Kuma push monitor "Google Drive replica — nightly". The copy
is monthly now, and the monitor's 26-hour interval would mark it down.

## 6. Run each job once, against the new layout

```bash
systemctl start sanoid.timer bezaforge-syncoid.timer gdrive-replica.timer bezaforge-restic-backup.timer bezaforge-restic-check.timer
ssh -t <you>@10.10.20.20 sudo systemctl start bezaforge-db-dumps.timer bezaforge-backup-rsync.timer forge-erp-backup.timer
ssh -t <you>@10.10.20.20 sudo systemctl start bezaforge-db-dumps.service bezaforge-backup-rsync.service forge-erp-backup.service
systemctl start sanoid.service gdrive-replica.service
systemctl start bezaforge-restic-backup.service
```

Each `start` of a service waits for it to finish. All of them should end
without an error; `systemctl status <unit>` shows the result. Then check:

```bash
ls -la /backuppool/forge-ops-backup /backuppool/forge-erp-backup/backups | tail
zfs list -t snapshot -o name,creation -r backuppool bezapool/files | tail
smbclient -L localhost -N | grep files
```

- The newest files in both backup folders are from today.
- Each dataset has a fresh `autosnap` snapshot.
- The share is listed.

Also open File Browser once to see that the share and the Drive copy show up.

## 7. Destroy the old copies

Only after every job in part 6 succeeded.

```bash
zfs destroy -r bezapool/forge-ops-backup
zfs destroy -r bezapool/forge-erp-backup
zfs destroy -r bezapool/gdrive
zfs destroy -r bezapool/sharepool-backup
for s in backuppool/forge-ops-backup backuppool/forge-erp-backup backuppool/gdrive bezapool/files; do zfs destroy $s@reshape; done
zfs list -o name,used
```

`bezapool/sharepool-backup` was the share's nightly replica, and the share
lives on bezapool itself now. `bezapool/vzdump` stays until the Proxmox
leftovers go (#1971).

## 8. Stripe the Reds

**This is the one step that cannot be undone.** A disk added as a top-level
vdev stays one. After it, losing either Red loses all of `bezapool` (the
plan's "What is accepted"), and GCS holds its only other copy.

```bash
zpool detach bezapool /dev/disk/by-id/ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYUXK-part1
zpool labelclear -f /dev/disk/by-id/ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYUXK-part1
zpool add bezapool /dev/disk/by-id/ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYUXK
zpool status bezapool
zpool list bezapool
```

`zpool status` shows two disks directly under `bezapool`, with no `mirror-0`.
`zpool list` shows about 7.2 TiB. Do not run `zpool upgrade`. Proxmox's ZFS
and forge-station's will both import the pool as it is, and an upgraded
pool may not import on the older of the two.

## 9. Record it

- Comment the result on #1972 and close it.
- Tick step 6 in the tower plan.
- The health check (`ansible-playbook ansible/health.yml --limit forge-hypervisor`)
  now expects `bezapool` and `backuppool`, and this layout's mounts.
