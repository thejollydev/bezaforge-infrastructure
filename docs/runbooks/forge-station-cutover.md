# forge-station: the cut-over

Step 7 of the tower plan, #1969. The tower stops being **forge-hypervisor**
(Proxmox) and becomes **forge-station**, a bare-metal Arch workstation at the
same address, `10.10.10.10`, serving the same ZFS pools. forge-ai, the
Proxmox VM with Ollama, goes with it; Lemonade on forge-station replaces it.

The pull request that does this (branch `forge-station-cutover`) lands **in
part 4, not before**. It gives forge-station the address `10.10.10.10` and
takes forge-hypervisor out of the inventory. Landed while the hypervisor still
runs, a run limited to forge-station would reach the Proxmox host.

Commands run from the repository on the laptop unless they say otherwise.
`<admin>` is the admin account (`bezaforge_admin_user`); `<you>` is the
desktop user (`vault_workstation_user`).

## Before you start

Each of these is its own step of the plan, done and checked before this one:

- **forge-edge is live** (#1966, `docs/runbooks/forge-edge.md`): its pull
  request and the mail one stacked on it are landed, and every DHCP network
  and every host hands out `10.10.10.30`, not `10.10.10.10`, as the secondary
  resolver. Otherwise hosts send DNS queries to a workstation that does not
  answer them.
- **The pools are reshaped** (#1972, `docs/runbooks/pool-reshape.md`): the
  share is on `bezapool`, the copies on `backuppool`.
- **File Browser runs on forge-ops** (#1968,
  `docs/runbooks/filebrowser-on-forge-ops.md`), and forge-ops has the
  `nfs-remount` timer (#630), so it keeps running while the tower is down.
- **Last night's backups ran**: the forge-ops rsync, ERPNext's push and the
  restic upload to GCS. The pools are not touched by the install, but
  nothing else would bring them back if a disk were.
- **forge-station's vault** exists: copy `vault.yml.example` in its
  host_vars to `vault.yml`, fill it, mostly with the values forge-hypervisor's
  `vault.yml` already holds, and encrypt it.
- An **Arch install USB**, and a monitor and keyboard on the tower. Its
  network port is router port 3, whose untagged network is management.

## 1. Note the disks

On the hypervisor, write down which disk is which, by ID, so the install in
part 3 touches only the NVMe:

```bash
ssh root@forge-hypervisor 'lsblk -o NAME,SIZE,MODEL,SERIAL; ls -l /dev/disk/by-id/ | grep -v part'
```

The NVMe is the 1 TB drive the install wipes. The two WD Reds (`bezapool`)
and the SSHD (`backuppool`) are left alone.

## 2. Export the pools and shut down

On the hypervisor, stop what uses the pools, export them, and power off.
Exporting cleanly is what lets forge-station import them without `-f`:

```bash
ssh root@forge-hypervisor
systemctl stop smbd rclone-gdrive-mount nfs-server sanoid.timer bezaforge-restic-backup.timer gdrive-replica.timer
zpool export bezapool
zpool export backuppool
zpool list          # neither pool listed
poweroff
```

From here until part 5, File Browser on forge-ops shows nothing and the
nightly backup copies fail. Nothing else on the network depends on the tower.

## 3. Install Arch on the NVMe

**This wipes the NVMe.** Only the NVMe: check the target disk against part 1
before every partitioning step, and leave the three pool disks unpartitioned.

Install as the laptop was, with these choices (#1969):

- **btrfs**, subvolumes `@` for root and `@home` for home, with `/boot`
  inside `@`, so grub-btrfs can boot a snapshot (ADR 0016's open point,
  settled 2026-12-01). The `base` role creates snapper's `root` and `home`
  configs from that layout.
- Hostname `forge-station`; the user `<you>`, in `wheel`.
- A static address on the wired port: `10.10.10.10/24`, gateway
  `10.10.10.1`, DNS `10.10.20.20` then `10.10.10.30`. NetworkManager is
  fine; the `networking` role manages its DNS afterwards.
- `openssh` and `python`, and `sshd` enabled, so Ansible can reach it.

Then, from the laptop, give it your SSH key:

```bash
ssh-keygen -R 10.10.10.10
ssh-keygen -R forge-hypervisor
ssh-copy-id <you>@10.10.10.10
```

The two `-R` lines clear the hypervisor's old host keys, which forge-station
no longer matches.

## 4. Land the cut-over

Land the `forge-station-cutover` pull request (`git land <number>`), then
`git pull -q`. From here forge-station is `10.10.10.10` to Ansible, and
forge-hypervisor and forge-ai are out of the inventory.

## 5. Run forge-station's roles

```bash
ansible-playbook ansible/site.yml --limit forge-station --ask-become-pass --ask-vault-pass
```

This is the whole machine: the base system and snapper, the firewall (ufw),
the desktop, the GPU, ZFS, Samba, NFS, the backup jobs, Lemonade, ComfyUI,
games and streaming. The `zfs` role imports `bezapool` and `backuppool` by
device ID. If an import fails because a pool was not exported cleanly, it
stops with a message: `zpool import -f <pool>` is a decision made at the
console, after checking nothing else has it.

Run it a second time. It should report `changed=0`.

## 6. Bring forge-ops up to date

```bash
ansible-playbook ansible/site.yml --limit forge-ops --tags adguard,monitoring,services --ask-become-pass --ask-vault-pass
ansible-playbook ansible/site.yml --limit forge-edge --tags dnsmasq --ask-become-pass --ask-vault-pass
```

- `adguard` and `dnsmasq` rename the DNS record: `forge-hypervisor.bezaforge.dev`
  becomes `forge-station.bezaforge.dev`, still `10.10.10.10`, and
  `forge-ai.bezaforge.dev` goes. dnsmasq is rewritten whole. AdGuard only
  adds what is missing and reports the extras: check that the report names
  exactly those two old records, then remove them:

  ```bash
  ansible-playbook ansible/site.yml --limit forge-ops --tags adguard -e adguard_rewrites_prune=true --ask-become-pass --ask-vault-pass
  ```

- `monitoring` replaces the hypervisor's and forge-ai's scrape jobs with
  forge-station's, left out of Host Down because it may be off, and drops the
  Ollama alert.
- `services` updates Open WebUI's compose file. Its connection settings are
  kept in its database, so change them by hand: in Open WebUI, **Admin
  Settings → Connections**, turn the Ollama API off, and add an OpenAI API
  connection to `http://10.10.10.10:13305/api/v1` with any key. Check
  Lemonade's path first: `curl -s http://10.10.10.10:13305/api/v1/models`
  from forge-ops should list its models.

forge-ops' NFS mounts come back by themselves within five minutes
(`nfs-remount`), and File Browser restarts when they do.

## 7. Check it

- `getent hosts forge-station` answers `10.10.10.10`, and
  `scripts/dns-parity-check.sh` reports the two resolvers agree.
- `ssh <you>@forge-station 'sudo zpool status; sudo ufw status; snapper list-configs'`:
  both pools `ONLINE`; ufw active; `root` and `home` configs.
- On forge-ops, `mount | grep nfs` lists the backup mount and File
  Browser's three, and `https://files.bezaforge.dev` shows the share, the
  Drive copy and the projects.
- From the laptop, the Samba share opens.
- From forge-ops, `curl -s http://10.10.10.10:13305/api/v1/models` answers.
- Prometheus shows `forge-station` up, and no `forge-hypervisor` or
  `forge-ai` targets.
- Tomorrow morning: the forge-ops rsync, the database dumps, ERPNext's
  push and sanoid's snapshots all ran against the new host.

## 8. Record it

- Comment the result on #1969 and close it.
- Tick step 7 in the tower plan.
- #1971 removes what Proxmox leaves behind: the hypervisor and forge-ai
  plays, roles and host_vars, Terraform, vzdump and `gpu-handoff.sh`.

Left for their own items, not this step: Syncthing with the laptop (#1974),
the Lemonade checks and models (#1970), and pointing writing-check's
proofreading at Lemonade.
