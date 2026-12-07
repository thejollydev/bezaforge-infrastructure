# Cut-over: forge-hypervisor becomes forge-station

Step 7 of the tower plan, #1969. The tower stops being a Proxmox host and
becomes forge-station: Arch on bare metal, at the same address, 10.10.10.10,
serving the same two pools.

> Done on 2026-12-05. forge-hypervisor's settings and vault, and
> `scripts/forge-station-vault-setup.py`, were removed from the repository
> afterwards, so this runbook is a record of how the cut-over went rather
> than steps that can be run again as written.

| Pool | Disks (by ID) | Holds |
|---|---|---|
| `bezapool` | `ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYY6U`, `ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYUXK`, striped | `files` (the share), `vault`, `projects`, `vzdump` |
| `backuppool` | `ata-ST2000DX002-2DV164_Z4ZCXJP4` | `forge-ops-backup`, `forge-erp-backup`, `gdrive` |

**What has been tested:** the storage parts (*Before you start*, parts 1 to
3, and 6 to 9) ran on a throwaway Arch VM standing in for forge-station on
2026-12-04 (#1967, PR #638). That VM had two pools created under
forge-hypervisor's host ID and then exported, and it used forge-station's own
host_vars. Its playbook runs were limited to the storage play.

**Parts 1 to 4 ran on the tower on 2026-12-05** (#1969). What that run found
is written into them: part 3's snapshot takes one command per pool, and part
4 needs Secure Boot off, the firmware's own disk order, and forge-hypervisor's
host ID. A first run of the workstation plays on forge-station has not
happened yet: the laptop is the only machine they have configured (part 6).

**Undo:**
- **Until part 4,** `zpool import` on forge-hypervisor puts everything back
  (part 3 says how).
- **After part 4,** there is no Proxmox to go back to: it is retired at the
  end of part 4 and its disk wiped (decided 2026-12-05). The pools import on
  any OpenZFS 2.4 or later, and part 3's snapshots are the point to go back to.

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
- **The guests go with the install, and none is copied off** (decided
  2026-12-04). Arch goes on the SN850X, which holds `vm-fast`, so the install
  erases every disk image on it:
  - VM 105 forge-arcade (running, 250 GB): forge-station games natively.
  - VM 101 forge-ai (stopped): Lemonade on forge-station replaces it (#1970).
  - CT 104 forge-files' root disk, retired with #1968.
  - The VM template 9002.
- **forge-station's `vault.yml` exists.** It holds the storage secrets,
  which are in forge-hypervisor's `vault.yml` today, and the desktop user and
  home DNS, which are the laptop's. `scripts/forge-station-vault-setup.py`
  copies them without showing them, from the repository's root:

  ```bash
  python3 -I scripts/forge-station-vault-setup.py --profile <profile>
  ```

  `<profile>` is the name the install gives forge-station's wired
  NetworkManager profile in part 4. Commit the encrypted file in part 5's
  pull request. The storage names are:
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

Proxmox's own disk, the MX500, is wiped at the end of part 4. Take what only
it holds:

- Proxmox's configuration.
- forge-hypervisor's host ID, `/etc/hostid`, which forge-station takes in
  part 4 so that ZFS sees the same host.
- The two rclone configs, with the Drive tokens rclone has refreshed since the
  vault's copy was written.
- The vault copy's Syncthing identity (ADR 0012). #1974 needs it, and restic
  also has it.

Run on the laptop. The archive goes with the other backups, in
`~/GoogleDrive/Backups/Homelab/`, readable only by you: it holds keys and
tokens.

```bash
ssh root@10.10.10.10 'tar czf - /etc /var/lib/pve-cluster /home/vaultsync /home/bezashare /root' > ~/GoogleDrive/Backups/Homelab/forge-hypervisor-final_$(date +%F).tgz && chmod 600 ~/GoogleDrive/Backups/Homelab/forge-hypervisor-final_$(date +%F).tgz
```

```bash
tar tzf ~/GoogleDrive/Backups/Homelab/forge-hypervisor-final_$(date +%F).tgz | grep -E 'rclone.conf|syncthing/cert.pem|pve-cluster/config.db|root/.ssh/authorized_keys|^etc/hostid$'
```

Wanted: both `rclone.conf` files, `cert.pem`, `config.db`, root's
`authorized_keys` and `etc/hostid`.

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
qm shutdown 105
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
zfs snapshot -r bezapool@pre-cut-over
zfs snapshot -r backuppool@pre-cut-over
zpool export bezapool
zpool export backuppool
zpool list
```

`zpool list` should show no pools.

One snapshot per command: a single `zfs snapshot -r` naming both pools fails
with "multiple snapshots of same fs not allowed" and makes nothing, because
one call cannot span two pools.

**Never** `zpool export -f`, and **never** `zpool upgrade`.

If an export says the pool is busy, something in part 2 is still running.
`fuser -vm <mountpoint>` names it: ignore the `kernel mount` lines, which are
always there. Do not force the export.

An exported pool imports on forge-station without force: that is what the VM
run showed. A pool that was not exported refuses: "pool was previously in use
from another system". The zfs role never forces an import, so the play stops
there. Part 4 gives forge-station forge-hypervisor's host ID, which also
covers a pool Proxmox imported again after this part; failing that, the way
out is `zpool import -f` at forge-station's console, as a deliberate
decision.

**Do not boot Proxmox again after this part.** Its per-pool import units
import both pools at boot and its timers start again. On 2026-12-05 one
accidental boot did exactly that, and shut down without an export.

**To undo before part 4:**

```bash
zpool import -d /dev/disk/by-id bezapool
zpool import -d /dev/disk/by-id backuppool
pvesm set bezapool --disable 0
pvesm set bezapool-vzdump --disable 0
```

Then reboot. Every unit stopped in part 2 is enabled, so the reboot starts
them all again.

## 4. Install Arch

**The disk:** the WD_BLACK SN850X 1 TB,
`nvme-WD_BLACK_SN850X_1000GB_24195V800070` (decided 2026-12-04). It holds
Proxmox's `vm-fast` storage today, so the install erases VM 101, VM 105, CT
104's root disk and template 9002. None is copied off (*Before you start*).

**Leave every other disk alone:**

| Disk (by ID) | Today | After the install |
|---|---|---|
| `ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYY6U` | `bezapool` | `bezapool` |
| `ata-WDC_WD40EFPX-68C6CN0_WD-WX52D35FYUXK` | `bezapool` | `bezapool` |
| `ata-ST2000DX002-2DV164_Z4ZCXJP4` | `backuppool` | `backuppool` |
| `ata-CT250MX500SSD1_1806E10DF664` | Proxmox's root | wiped at the end of this part |
| `nvme-WD_BLACK_SN770_500GB_233523801959` | `vm-scratch`, empty | untouched, unused |

Device names change between boots, so match the serials before writing a
partition table:

```bash
lsblk -o NAME,SIZE,MODEL,SERIAL
ls -l /dev/disk/by-id/ | grep -E 'SN850X|SN770|MX500|WD40EFPX|ST2000'
```

Use the `/dev/nvmeXn1` that `nvme-WD_BLACK_SN850X_1000GB_24195V800070` points
at, and nothing else. The live ISO has no ZFS, so it cannot import or change
the pools; only partitioning the wrong disk can harm them.

**The firmware first** (MSI MAG X570 Tomahawk WiFi, BIOS E7C84AMS.1|0):

- **Secure Boot off,** under *Settings → Advanced → Windows OS Configuration
  → Secure Boot*. Proxmox boots through Microsoft-signed `SHIMX64.EFI`; the
  GRUB written here is unsigned, and the firmware skips it without a message
  and falls through to the next entry. `bootctl status` on the live ISO says
  which it is.
- **The boot menu is F11.** Pick the Ventoy drive there as *UEFI USB Hard
  Disk*.

**Type little at the console.** Set a root password on the live ISO with
`passwd`, find its DHCP address with `ip -br addr`, and paste the rest from
the laptop over `ssh -o UserKnownHostsFile=/dev/null -o
StrictHostKeyChecking=no root@<address>`. On 2026-12-05 the one hand-typed
command lost an `&&`, and `useradd` never ran.

**The installer** is not chosen. The Arch installation guide by hand and
`archinstall` with manual partitioning both give what the roles need:

- **Partitions:** GPT, an EFI system partition (1 GiB, FAT32) mounted at
  `/efi`, and the rest btrfs. No swap partition: the base role sets up zram.
- **btrfs subvolumes:** `@` at `/` and `@home` at `/home`. `/boot` is a
  directory inside `@`, not a partition, so kernels are in snapper's
  snapshots. This is the laptop's layout (forge-station's host_vars,
  `btrfs: true`); the base role makes snapper's configs for both.
- **Packages:** `base`, `linux-lts`, `linux-lts-headers`, `linux-firmware`,
  `amd-ucode`, `btrfs-progs`, `grub`, `efibootmgr`, `networkmanager`,
  `openssh`, `sudo` and `python`. Install no other kernel. The zfs role's
  module is built for `linux-lts`, and the VM run booted it before its first
  run, so ZFS loaded on that run without a reboot.
- **Bootloader:** GRUB, written by hand. The roles configure it and never run
  `grub-install` (the `POST-INSTALL.md` the playbook writes):

  ```bash
  grub-install --target=x86_64-efi --efi-directory=/efi --boot-directory=/boot --bootloader-id=GRUB
  grub-install --target=x86_64-efi --efi-directory=/efi --boot-directory=/boot --removable
  grub-mkconfig -o /boot/grub/grub.cfg
  ```

  The second copy, at the fallback path `\EFI\BOOT\BOOTX64.EFI`, is one the
  firmware finds by itself. The firmware also keeps a disk order of its own
  and rewrites `BootOrder` from it at every boot, so `efibootmgr -o` alone
  does not hold. After the first boot, put GRUB first in *Settings → Boot →
  UEFI Hard Disk Drive BBS Priorities*, a submenu that appears only once two
  bootable disks exist. Until then, boot it from F11.
- **Host name:** `forge-station`.
- **The admin user:** the name in forge-station's `vault_workstation_user`,
  in the `wheel` group, with a password, and `%wheel ALL=(ALL:ALL) ALL`
  enabled with `visudo` in `/etc/sudoers` itself. The playbook asks for that
  password (`--ask-become-pass`). The base role adds pacman's passwordless
  rule itself, as `/etc/sudoers.d/<admin>-pacman`. sudo takes the last rule
  that matches, so the wheel rule must come before that one: a drop-in named
  `/etc/sudoers.d/wheel` sorts after it, and then paru's `sudo pacman` asks
  for a password and part 6 fails at the first AUR package (found
  2026-12-05). If the rule goes in a drop-in, name it `00-wheel`.

**The address:** 10.10.10.10/24, gateway 10.10.10.1, on the onboard NIC
(MAC `d8:bb:c1:1b:32:af`), untagged. Proxmox put the same address on `vmbr0`
over that NIC with no VLAN tag, so the switch port needs no change. Enable
the two services from the install's chroot:

```bash
systemctl enable NetworkManager sshd
```

Then, at the console after the first boot:

```bash
nmcli connection add type ethernet con-name <profile> ethernet.mac-address d8:bb:c1:1b:32:af \
  ipv4.method manual ipv4.addresses 10.10.10.10/24 ipv4.gateway 10.10.10.1 ipv4.dns "<resolvers>"
```

`<profile>` is the name in forge-station's `vault_networking_dns_connections`,
and `<resolvers>` are its `vault_networking_dns_servers`: roles/networking
manages that profile by name from the first run. If the live ISO gets no
DHCP lease on that port, give it the address by hand to reach the mirrors
(`ip addr add 10.10.10.10/24 dev <nic>`, `ip route add default via
10.10.10.1`, a resolver in `/etc/resolv.conf`).

**SSH, two keys:**

- The laptop's public key in the admin user's `~/.ssh/authorized_keys`, so
  the playbook can reach it.
- **forge-ops' ERPNext backup key in root's `~/.ssh/authorized_keys`.**
  `forge-erp-backup.sh` on forge-ops copies the nightly backups over SSH as
  `root@10.10.10.10` (roles/forge-erp), with a key limited to forge-ops'
  management address. No role puts it on forge-station. Copy its line from
  part 1's archive:

  ```bash
  tar xzf ~/GoogleDrive/Backups/Homelab/forge-hypervisor-final_<date>.tgz -O root/.ssh/authorized_keys | grep 'forge-erp-backup@forge-ops'
  ```

  Arch's sshd allows root to log in with a key and never with a password, its
  default; nothing here changes that.

**forge-hypervisor's host ID.** ZFS records the host that last imported a
pool, and part 3's export is undone by any later Proxmox boot. With the same
host ID, forge-station is that host and imports without force. The zfs role
runs `zgenhostid` only when `/etc/hostid` is missing, so it keeps this one.
From the laptop:

```bash
tar xzf ~/GoogleDrive/Backups/Homelab/forge-hypervisor-final_<date>.tgz -O etc/hostid | ssh <admin>@10.10.10.10 'cat > /tmp/hostid && od -An -tx4 /tmp/hostid'
```

Then on forge-station, where `hostid` must print the same eight digits:

```bash
sudo install -m 644 -o root -g root /tmp/hostid /etc/hostid && rm /tmp/hostid && hostid
```

**Retire Proxmox** (decided 2026-12-05): wipe the MX500 and delete Proxmox's
boot entries, so nothing can boot it and import the pools. On forge-station:

```bash
M=/dev/disk/by-id/ata-CT250MX500SSD1_1806E10DF664 && sudo wipefs -a ${M}-part3 ${M}-part2 ${M}-part1 && sudo wipefs -a $M && sudo blkdiscard -f $M && sudo blockdev --rereadpt $M && lsblk -o NAME,SIZE,FSTYPE,MODEL,SERIAL $M
```

```bash
efibootmgr
```

Delete each entry whose `HD(…)` names the MX500's EFI partition (its
PARTUUID, from `lsblk -no PARTUUID` before the wipe), `proxmox` and its
`UEFI OS`, with `sudo efibootmgr -b <number> -B`.

**Before part 5,** from the laptop:

```bash
ssh <admin>@10.10.10.10 'uname -r; findmnt -no SOURCE,OPTIONS -M /; findmnt -no SOURCE,OPTIONS -M /home; findmnt /efi; python --version'
```

The kernel ends in `-lts`; `/` and `/home` are btrfs `subvol=/@` and
`subvol=/@home`; `/efi` is the FAT partition. The host key changed with the
install, so first drop the old one: `ssh-keygen -R 10.10.10.10`. One
`findmnt` per path: given two, it looks for one mount matching both and
prints nothing.

forge-ops holds the old key too, in root's `known_hosts`: the ERP backup connects as `root@10.10.10.10`, and its `StrictHostKeyChecking=accept-new` takes a host it has never seen but refuses one whose key changed. First compare the new key's fingerprint, `ssh-keygen -F 10.10.10.10 -l` on the laptop, with the one forge-station prints for `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. Then, on forge-ops:

```bash
sudo ssh-keygen -f /root/.ssh/known_hosts -R 10.10.10.10
```

Part 7 runs the backup once, which records the new key. On 2026-12-05 this step was missing, and the first night's ERP backup failed with "Host key verification failed".

## 5. Point the inventory at forge-station

One pull request, landed after part 4 and before the first run. It holds only
what the first run, the health checks and the monitoring need. Everything
that still names forge-hypervisor but matches no host once it is gone is
#1971's and #1981's (the end of this part).

**In the pull request:**

- **`inventory/hosts.yml`:** remove `hypervisor_hosts` and forge-hypervisor
  with it. Rewrite forge-station's comment, which says it has no
  `ansible_host` on purpose, and the `workstations` comment: forge-station is
  in the fleet health checks now, through its storage play.
- **forge-station's `vars.yml`:** `ansible_host: 10.10.10.10`, and the
  *Connection* comment rewritten to say so. Both in the same change as the
  removal, as that comment asks.
- **forge-station's `vault.yml`,** encrypted, written by
  `scripts/forge-station-vault-setup.py` (*Before you start*), if it is not on
  main already.
- **`health.yml`:** the forge-hypervisor play becomes the storage play:

  ```yaml
  - name: Verify the storage hosts' health
    hosts: storage
    become: true
    gather_facts: false
    roles:
      - health-check
    tags: [health]
  ```

  The second play's pattern becomes `all:!workstations`. forge-station's
  host_vars already list the pools and mounts it checks.
- **Prometheus** (`roles/monitoring/files/prometheus.yml`): the
  `node-exporter-forge-hypervisor` job keeps its target, 10.10.10.10:9100, and
  becomes `node-exporter-forge-station`, with `instance: 'forge-station'` and
  `role: 'storage'`. No alert or dashboard selects on either label. The
  forge-edge job's comment, which says the hypervisor's job stays until the
  wipe, goes.
- **The two scrub alerts** (`grafana/provisioning/alerting/alert-rules.yaml`):
  - *Scrub Overdue* names Debian's `/etc/cron.d/zfsutils-linux` as the
    schedule. On forge-station it is the zfs role's
    `zfs-scrub-monthly@<pool>.timer`. The 40-day threshold still fits.
  - Both say to run `zpool status` on forge-hypervisor; that becomes
    forge-station, with `sudo`.
- **DNS** (`group_vars/all/vars.yml`): the rewrite
  `forge-hypervisor.bezaforge.dev → 10.10.10.10` becomes
  `forge-station.bezaforge.dev`, and `scripts/dns-parity-check.sh` checks
  `forge-station` in its place.

**After it lands,** from the repository's root on the laptop:

```bash
git switch main && git pull
```

```bash
ansible-playbook ansible/site.yml --limit forge-ops,forge-edge --tags adguard,dnsmasq,monitoring --ask-become-pass --ask-vault-pass
```

```bash
dig +short forge-station.bezaforge.dev
```

10.10.10.10 is wanted. Prometheus shows `node-exporter-forge-station` down,
and Host Down fires for it, until part 6 installs the exporter. Both have
since part 4 under the old name.

**Not in this pull request:**

- **Matches nothing, harmlessly** (#1971):
  - `site.yml`'s and `update.yml`'s forge-hypervisor plays. With the group
    gone, Ansible prints "no hosts matched" and moves on.
  - `update.yml`'s reboot-order message and the resolver play's pattern.
  - `fleet-update.sh`'s `qm status 101` and `gpu-handoff.sh`: VM 101 is gone.
  - forge-hypervisor's host_vars directory, which no host reads once the
    host is out of `hosts.yml`.
- **Text in roles that live hosts run** (#1981): the common role's "Allow
  NFS from forge-hypervisor" task name, forge-erp's one-time key message, and
  restic-gcs' `restic_hostname` default. A change there is a new commit on a
  role forge-ops runs, so Deploy Drift fires until it is deployed; batch them
  with the other renames.
- **Syncthing** (#1974): `syncthing_devices`' forge-hypervisor entry and the
  laptop's Projects folder, which names it. forge-station takes them over in
  #1974. Until then, do not run the syncthing role on the laptop.
- **Terraform, NetBox, Uptime Kuma and the documents** (#1971, #1981).

## 6. Run the playbook

From the repository's root on the laptop:

```bash
ansible-playbook ansible/site.yml --limit forge-station --ask-become-pass --ask-vault-pass
```

It runs every play for forge-station's groups. This is the first time the
workstation plays configure any machine but the laptop, so expect to stop and
fix things. Two are known:

- **The base role's full upgrade can replace the running kernel.** Then
  nothing can load a module until a reboot. The zfs role says "ZFS starts
  after a reboot" and imports nothing; the services role says the same of
  Docker. Reboot and run again; the pools import on that run. Installing on
  the day of the cut-over leaves the upgrade little to replace. The VM run
  did not cover this case: its runs were limited to the storage play, on the
  kernel it had booted.
- **A failed run is safe to repeat.** Run the same command again after a
  fix; `--start-at-task` skips what passed.

The storage play comes after the Arch base play (base, networking, the
firewall) and runs its roles in this order:

1. **`no-sleep`:** masks the sleep, suspend and hibernate targets. Plasma
   suspends an idle session after 15 minutes, and forge-station's autologin
   session put it to sleep 15 minutes after part 6 enabled the login manager
   (2026-12-05).
2. **`sata-lpm`:** pins the SATA link power policy at `max_performance`, a
   udev rule plus the hosts present now (#1101). It comes before anything that
   reads the disks.
3. **`zfs`:**
   - Trusts the archzfs key (received from keyserver.ubuntu.com, fingerprint
     `3A9917BF…7BE9`) and adds the repository.
   - Installs `zfs-linux-lts` and `zfs-utils` (OpenZFS 2.4.5 on 2026-12-04,
     newer than Proxmox's 2.4.4, so backuppool's 2.4 features import).
   - Writes `/etc/hostid`, caps the ARC at 8 GiB, and loads the module at boot.
   - Enables `zfs-import@bezapool` and `zfs-import@backuppool`, and disables the
     stock scan and cache imports.
   - Imports both pools by ID, never forced, with no cachefile.
   - Schedules a monthly scrub of each pool.
4. **`nfs-server`:** exports `/backuppool/forge-ops-backup`, `/bezapool/files`,
   `/backuppool/gdrive` and `/bezapool/projects` to forge-ops' two addresses,
   with the same options forge-hypervisor uses.
5. **`sanoid`:**
   - Builds `perl-config-inifiles` and `sanoid` from the AUR through paru.
   - Writes the snapshot policy, the syncoid job (no replications) and the
     scrub metric.
6. **`restic-gcs`:**
   - The restic password, GCS credentials and scripts.
   - The 04:00 backup and the Sunday check.
   - `restic init` reports the existing repository and moves on.
   - Snapshots from here on carry the host name `forge-station`; retention
     treats the repository as one history.
7. **`gdrive-replica`:**
   - The `vaultsync` user, at uid 900, which `projects`, `vault` and `gdrive`
     are owned by.
   - rclone's read-only Drive config and the monthly timer.
8. **`fileshare`:**
   - The `bezashare` (uid 1500) and `bezashare-ro` logins.
   - The rclone live Drive mount at `/bezapool/files/GoogleDrive`.
   - Samba's `files` share.

   The rclone mount stays through the cut-over (decided 2026-12-04). Insync's
   own Drive folder, a dataset on `bezapool`, comes after.
9. **`deploy-stamp`:** stamps the roles that ran, for the Deploy Drift alert.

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
cat /sys/module/zfs/parameters/zfs_arc_max
```

```bash
for h in /sys/class/scsi_host/host*; do find $h/device/ -maxdepth 1 -name "target*" | grep -q . && cat $h/link_power_management_policy 2>/dev/null; done | sort | uniq -c
```

Wanted: `8589934592`, and `max_performance` on every port with a disk
behind it (four on forge-station). The loop reads only those: an empty port
reads `keep_firmware_settings` whatever is written to it, as the sata-lpm
role explains, and a USB disk's host has no policy at all.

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

  Run the ERP backup once, since it is the one writer that reaches forge-station over SSH rather than NFS. It should end with "ERP backup completed":

  ```bash
  ssh -t <admin>@10.10.20.20 'sudo systemctl start forge-erp-backup.service; journalctl -u forge-erp-backup.service -n 3 --no-pager'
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

Afterwards, run part 7's first four checks and `systemctl --failed` again.
Run `site.yml` limited to forge-station a second time: the storage play
should report `changed=0`, apart from `deploy-stamp`'s "Stamp each role
applied in this pass", which reports changed whenever the commit differs
from the one the roles were last stamped at (2026-12-05: `changed=1` for the
whole run, that task alone).

## 9. After

- **The first night:** the next morning, every job ran: forge-ops' rsync, ERP backup and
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
- **The two spare SSDs,** the wiped MX500 (250 GB SATA) and the SN770 (500 GB
  NVMe, still holding Proxmox's `vm-scratch` ext4), are unused. #1970 has a
  proposal for them: Steam libraries and the AI models.
