# Cut-over: forge-hypervisor becomes forge-station

Step 7 of the tower plan, #1969. The tower stops being a Proxmox host and
becomes forge-station: Arch on bare metal, at the same address, 10.10.10.10,
serving the same two pools.

| Pool | Disks (by ID) | Holds |
|---|---|---|
| `bezapool` | `ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYY6U`, `ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYUXK`, striped | `files` (the share), `vault`, `projects`, `vzdump` |
| `backuppool` | `ata-ST2000DX002-2DV164_Z4ZCXJP4` | `forge-ops-backup`, `forge-erp-backup`, `gdrive` |

**Written so far:** the storage parts (*Before you start*, parts 1 to 3, and 6
to 9). They ran on a throwaway Arch VM standing in for forge-station on
2026-12-04 (#1967, PR #638). That VM had two pools created under
forge-hypervisor's host ID and then exported, and it used forge-station's own
host_vars.

**Still to write for #1969:**
- Part 4, the Arch install.
- Part 5, the inventory change.
- What the first full run of the workstation plays needs.

Each part lists what is already known.

**Undo:**
- **Until part 4,** `zpool import` on forge-hypervisor puts everything back
  (part 3 says how).
- **After part 4,** Proxmox is gone. The pools still import on any OpenZFS
  2.4 or later.

Commands marked forge-hypervisor run as root there (`ssh root@10.10.10.10`).

## Before you start

- **Steps 2, 3, 5 and 6 are done.**
  - Step 5, File Browser on forge-ops (#1968,
    `docs/runbooks/filebrowser-on-forge-ops.md`), is the one still open on
    2026-12-04. CT 104 (forge-files) still runs on the hypervisor until then.
- **PR #638 has landed.**
  - Without it the zfs role cannot trust the archzfs key and stops at its
    first task.
  - sanoid's install fails.
  - Every nightly restic backup on forge-station fails.
- **The guests are decided.**
  - VM 105 forge-arcade (running, 250 GB on `vm-fast`) and VM 101 forge-ai
    (stopped, on `vm-fast`) are lost with the install, unless their disks are
    copied off first.
  - The VM template 9002 is lost too.
  - Which of them to keep is decided before part 4.
- **forge-station's `vault.yml` carries the storage secrets.** Today they are
  in forge-hypervisor's `vault.yml`. Copy them across with
  `ansible-vault view` and `ansible-vault edit`; the names are:
  - `vault_restic_password`, `vault_gcs_credentials_json`,
    `vault_gcs_project_id`, `vault_gcs_bucket`
  - `vault_gdrive_replica_client_id`, `vault_gdrive_replica_client_secret`,
    `vault_gdrive_replica_token`
  - `vault_fileshare_drive_client_id`, `vault_fileshare_drive_client_secret`,
    `vault_fileshare_drive_token`
  - `vault_fileshare_smb_ro_password`

  `vault_fileshare_smb_password` is in `group_vars/all/vault.yml` already.
- **Daytime.** The jobs that write to the pools run between 02:00 and 04:00.
  Start after 05:00.
- **A fresh off-site copy.** The last restic run succeeded:

  ```bash
  ssh root@10.10.10.10 systemctl status bezaforge-restic-backup.service bezaforge-restic-check.service
  ```

## 1. Save what the wipe takes

The hypervisor's root disk holds things nothing else has:

- Proxmox's configuration.
- The two rclone configs, with the Drive tokens rclone has refreshed since the
  vault's copy was written.
- The vault copy's Syncthing identity (ADR 0012). #1974 needs it, and restic
  also has it.

Run on the laptop:

```bash
ssh root@10.10.10.10 'tar czf - /etc /var/lib/pve-cluster /home/vaultsync /home/bezashare /root' > ~/forge-hypervisor-final_$(date +%F).tgz
```

```bash
tar tzf ~/forge-hypervisor-final_$(date +%F).tgz | grep -E 'rclone.conf|syncthing/cert.pem|pve-cluster/config.db'
```

Three or more lines are wanted: both `rclone.conf` files, `cert.pem` and
`config.db`.

## 2. Stop everything that writes to the pools

On forge-ops, the nightly writers, and File Browser, which holds its three NFS
mounts open:

```bash
ssh -t <admin>@10.10.20.20 sudo systemctl stop bezaforge-db-dumps.timer bezaforge-backup-rsync.timer forge-erp-backup.timer
```

```bash
ssh <admin>@10.10.20.20 'docker compose --project-directory /opt/bezaforge/filebrowser stop'
```

On forge-hypervisor, the jobs, the services that serve the pools, the guests,
and Proxmox's own use of `bezapool`. Proxmox has two storages on it: the
`bezapool` zfspool and the `bezapool-vzdump` directory, which a nightly vzdump
job (02:00, CT 104) writes to. Disabling both keeps `pvestatd` and vzdump off
the pool.

```bash
systemctl stop sanoid.timer bezaforge-syncoid.timer gdrive-replica.timer bezaforge-restic-backup.timer bezaforge-restic-check.timer bezaforge-zpool-scrub-metric.timer bezaforge-syncthing-check.timer
systemctl stop rclone-gdrive-mount.service smbd.service nfs-server.service syncthing@vaultsync.service
qm shutdown 105; pct shutdown 104 2>/dev/null; true
pvesm set bezapool --disable 1
pvesm set bezapool-vzdump --disable 1
```

Check that the Drive mount and the exports are gone:

```bash
findmnt -t fuse.rclone; exportfs -v
```

Both should print nothing.

## 3. Snapshot and export the pools

A snapshot with a name sanoid does not manage, so it outlives sanoid's
pruning. It is the point to go back to if the first week goes wrong. Destroy it
after that week (part 9).

```bash
zfs snapshot -r bezapool@pre-cut-over backuppool@pre-cut-over
zpool export bezapool
zpool export backuppool
zpool list
```

`zpool list` should show no pools.

**Never** `zpool export -f`, and **never** `zpool upgrade`.

If an export says the pool is busy, something in part 2 is still running.
`fuser -vm <mountpoint>` names it: ignore the `kernel mount` lines, which are
always there. Do not force the export.

An exported pool imports on forge-station without force: that is what the VM
run showed. A pool that was not exported refuses: "pool was previously in use
from another system". The zfs role never forces an import, so the play stops
there. The way out is `zpool import -f` at forge-station's console, as a
deliberate decision.

**To undo before part 4:**

```bash
zpool import -d /dev/disk/by-id bezapool
zpool import -d /dev/disk/by-id backuppool
pvesm set bezapool --disable 0
pvesm set bezapool-vzdump --disable 0
```

Then reboot. Every unit stopped in part 2 is enabled, so the reboot starts
them all again.

## 4. Install Arch (to write for #1969)

Known so far:

- **The disk is not chosen yet.** The candidates are the Proxmox boot SSD
  (`sdb`, a CT250MX500, 233 GB) or one of the NVMe drives (WD_BLACK SN850X
  1 TB, SN770 500 GB).
- **The installer must not touch the three pool disks.** On 2026-12-04 they
  were `sda`, `sdc` and `sdd`. Device letters can change between boots, so
  check the serials in the table above with `lsblk -o NAME,SIZE,MODEL,SERIAL`
  before partitioning.
- **The layout:** btrfs with separate `@` and `@home` subvolumes, and `/boot`
  inside `@`, as on the laptop. The EFI partition is at `/efi`. This is set in
  forge-station's host_vars and `POST-INSTALL.md`.
- **The kernel:** `linux-lts` and its headers only. The zfs role's module is
  built for it, and the VM run booted it before the first run, so ZFS loaded on
  that first run without a reboot.
- **The address:** 10.10.10.10 on the management VLAN, which Proxmox set
  statically on `vmbr0` over `nic0` (MAC `d8:bb:c1:1b:32:af`).

## 5. Point the inventory at forge-station (to write for #1969)

One pull request, landed before the first run. Known so far:

- **forge-station gets `ansible_host: 10.10.10.10`, and forge-hypervisor
  leaves the inventory,** in the same change (forge-station's host_vars say
  why).
- **`health.yml` gains a play for the storage group,** next to the existing
  ones:

  ```yaml
  - name: Verify the storage hosts' health
    hosts: storage
    become: true
    gather_facts: false
    roles:
      - health-check
    tags: [health]
  ```

  forge-station's host_vars already list the pools and mounts it checks.
- **Prometheus:** the `node-exporter-forge-hypervisor` job in
  `roles/monitoring/files/prometheus.yml` keeps its target, 10.10.10.10:9100.
  Its job name and its `instance` and `role` labels become forge-station's.
- **The scrub alert:** its description in `alert-rules.yaml` names Debian's
  `/etc/cron.d/zfsutils-linux`. On forge-station the scrubs are the zfs role's
  `zfs-scrub-monthly@<pool>.timer`. The 40-day threshold still fits.
- **Terraform, NetBox and the rest** are #1971 and #1981.

## 6. Run the playbook

The first run of `site.yml` limited to forge-station runs every play for its
groups. The storage play comes after the workstation plays (base, networking,
the firewall) and runs its roles in this order:

1. **`sata-lpm`:** pins the SATA link power policy at `max_performance`, a
   udev rule plus the hosts present now (#1101). It comes before anything that
   reads the disks.
2. **`zfs`:**
   - Trusts the archzfs key (received from keyserver.ubuntu.com, fingerprint
     `3A9917BF…7BE9`) and adds the repository.
   - Installs `zfs-linux-lts` and `zfs-utils` (OpenZFS 2.4.5 on 2026-12-04,
     newer than Proxmox's 2.4.4, so backuppool's 2.4 features import).
   - Writes `/etc/hostid`, caps the ARC at 8 GiB, and loads the module at boot.
   - Enables `zfs-import@bezapool` and `zfs-import@backuppool`, and disables the
     stock scan and cache imports.
   - Imports both pools by ID, never forced, with no cachefile.
   - Schedules a monthly scrub of each pool.
3. **`nfs-server`:** exports `/backuppool/forge-ops-backup`, `/bezapool/files`,
   `/backuppool/gdrive` and `/bezapool/projects` to forge-ops' two addresses,
   with the same options forge-hypervisor uses.
4. **`sanoid`:**
   - Builds `perl-config-inifiles` and `sanoid` from the AUR through paru.
   - Writes the snapshot policy, the syncoid job (no replications) and the
     scrub metric.
5. **`restic-gcs`:**
   - The restic password, GCS credentials and scripts.
   - The 04:00 backup and the Sunday check.
   - `restic init` reports the existing repository and moves on.
   - Snapshots from here on carry the host name `forge-station`; retention
     treats the repository as one history.
6. **`gdrive-replica`:**
   - The `vaultsync` user, at uid 900, which `projects`, `vault` and `gdrive`
     are owned by.
   - rclone's read-only Drive config and the monthly timer.
7. **`fileshare`:**
   - The `bezashare` (uid 1500) and `bezashare-ro` logins.
   - The rclone live Drive mount at `/bezapool/files/GoogleDrive`.
   - Samba's `files` share.

   The rclone mount stays through the cut-over (decided 2026-12-04). Insync's
   own Drive folder, a dataset on `bezapool`, comes after.
8. **`deploy-stamp`:** stamps the roles that ran, for the Deploy Drift alert.

The rclone configs are seeded from the vault only when none exists
(`force: false`). If a Drive job fails on the token, copy the saved
`home/vaultsync/.config/rclone/rclone.conf` and
`home/bezashare/.config/rclone/rclone.conf` from part 1's archive into place,
with owner and mode as the role sets them.

## 7. Check each role

On forge-station:

```bash
zpool list -o name,size,health; zfs list -o name,mounted,mountpoint
```

Both pools should be ONLINE, and every dataset mounted.

```bash
systemctl is-enabled zfs-import@bezapool zfs-import@backuppool zfs-import-scan zfs-import-cache
```

Wanted: `enabled enabled disabled disabled`.

```bash
cat /sys/module/zfs/parameters/zfs_arc_max; cat /sys/class/scsi_host/host*/link_power_management_policy | sort | uniq -c
```

Wanted: `8589934592`, and `max_performance` on every host.

```bash
sudo exportfs -v; testparm -s 2>/dev/null | grep -A6 '^\[files\]'; findmnt /bezapool/files/GoogleDrive
```

Run each job once rather than waiting a night:

```bash
sudo systemctl start sanoid.service bezaforge-zpool-scrub-metric.service
sudo systemctl start bezaforge-restic-backup.service
sudo systemctl start bezaforge-restic-check.service
systemctl --failed
```

The restic backup sends the first `forge-station` snapshot to GCS. Expect it
to take minutes, not seconds: the data is unchanged, so it deduplicates.
`systemctl --failed` should list nothing.

The Drive replica is monthly, and a run lists the whole Drive. Run it once
and watch it:

```bash
sudo systemctl start gdrive-replica.service; journalctl -fu gdrive-replica.service
```

From elsewhere:

- **forge-ops:** `findmnt -t nfs4` shows its four NFS mounts. If `ls` on
  one says "Stale file handle", run `umount -l` on it and let roles/common's
  remount timer mount it again. Then start the writers and File Browser again:

  ```bash
  ssh -t <admin>@10.10.20.20 sudo systemctl start bezaforge-db-dumps.timer bezaforge-backup-rsync.timer forge-erp-backup.timer
  ```

  ```bash
  ssh <admin>@10.10.20.20 'docker compose --project-directory /opt/bezaforge/filebrowser start'
  ```

- **Samba** from the laptop and from TINY-WIN: open the `files` share, read
  `GoogleDrive/`, and write a file and delete it.
- **`health.yml`**, with part 5's play:

  ```bash
  ansible-playbook ansible/health.yml --limit forge-station --ask-become-pass --ask-vault-pass
  ```

- **Prometheus:** `up{instance="forge-station"}` is 1, and
  `node_systemd_unit_state` has series for forge-station.

## 8. Reboot once

The pools must come back by themselves. That they do not is how #552 hid for
a month on the hypervisor.

```bash
sudo systemctl reboot
```

Afterwards, run part 7's first three checks and `systemctl --failed` again.
Run `site.yml` limited to forge-station a second time: the storage play
should report `changed=0`.

## 9. After

- **The first night:** the next morning, every job ran: forge-ops' rsync and
  dumps landed, sanoid snapshotted, restic backed up, and nothing alerted.
- **The `bezapool/vault` copy stops changing.** Its Syncthing receiver
  (`syncthing@vaultsync`, ADR 0012) went with Proxmox's root disk. restic keeps
  sending the last state until #1974 gives forge-station the vault.
- **SMART and NVMe metrics stop.** forge-hypervisor had Debian's smartmon and
  nvme textfile collectors. No alert reads them, so only the graphs lose them.
- **After a quiet week,** destroy part 3's snapshot:

  ```bash
  sudo zfs destroy -r bezapool@pre-cut-over
  sudo zfs destroy -r backuppool@pre-cut-over
  ```

- **`bezapool/vzdump`** (101 GB of Proxmox backups) is #1971's to remove.
