# Runbook — Disaster-recovery restore drill

> **2026-12-08: rewritten for the fleet after the tower cut-over.** Proxmox left the tower on 2026-12-05 and it was reinstalled as forge-station, bare-metal Arch (`forge-station-cut-over.md`). There are no VMs and no VM images any more, so Drill A is retired, and the pools are now `bezapool` (originals) and `backuppool` (copies). ERPNext runs on forge-ops as a compose stack since 2026-11-29 (`erp-to-forge-ops.md`). The drill log below keeps the earlier runs as they were recorded.

> **Placeholders:** `<admin>` is the admin account (`bezaforge_admin_user`), whose value is in the encrypted group vars.

**Audience:** the admin, or any future operator with sudo on forge-station and forge-ops and the Ansible vault password (it is in the keyring on both workstations, `scripts/ansible-keyring`, and in Bitwarden).

**Status:** Policy v1, **ratified 2026-07-11** (FORGE-76). Backups are only as good as the last *restore* you proved. This runbook makes restore-testing a scheduled, repeatable thing instead of a hope. It does **not** automate anything: it defines *what* to drill, *how often*, *the exact commands*, and *where to log the result*.

---

## Why drill restores at all

Three reasons, same spirit as the [secret-rotation runbook](secret-rotation.md):

1. **A backup you have never restored is a hypothesis, not a backup.** A dump can be written every night and still be truncated; a restic repository can pass `restic check` (metadata only) and still fail to hand back your data if the password or GCS credentials have drifted. The only proof is a restore.
2. **Force the recovery path to stay healthy.** The off-site GCS path in particular is *never* exercised by normal operations: the nightly job only ever *writes*. A drill is the one continuous test that the download-and-decrypt path works.
3. **Know your RTO before the incident, not during it.** Timing a drill tells you how long a real recovery takes, so a real outage has a number attached instead of a panic.

---

## The backup layers (what we are drilling)

Per ADR 0001 as amended by ADR 0016, the pool reshape (#1972) and the cut-over (layer 3 is the second copies since 2026-12-08). Times are local (Eastern).

| # | Layer | Produces | Schedule | Off-site? | Restore proves |
|---|-------|----------|----------|-----------|----------------|
| 1 | **Snapshots.** sanoid on forge-station: `backuppool/forge-ops-backup` (daily 7, weekly 4, monthly 6), `backuppool/forge-erp-backup` (daily 14, weekly 8, monthly 12, yearly 3), `bezapool/files` (daily 14, weekly 8, monthly 6), `backuppool/gdrive` (monthly 12). snapper on both workstations: hourly timeline snapshots of `/` and `/home` (btrfs) | ZFS and btrfs snapshots | sanoid every 15 minutes, snapper hourly | No | File-level undo and point-in-time recovery |
| 2 | **App-consistent dumps.** forge-ops Postgres and LangFuse's ClickHouse (`roles/db-dumps`) and the forge-ops app data rsync (`roles/forge-ops-backup-rsync`) into `backuppool/forge-ops-backup`; ERPNext's `bench backup --with-files` (`roles/forge-erp`, run on forge-ops) into `backuppool/forge-erp-backup` | `.sql.gz` and `.clickhouse.tar` dumps, `data/` trees, bench `.sql.gz` and `.tar` sets | 02:30 dumps, 02:45 rsync, 03:30 ERPNext | Yes, through layer 4 | A database or site restores independent of its host |
| 3 | **Second copies.** The home folders mirrored between the two workstations by Syncthing; the monthly one-way rclone copy of Google Drive on `backuppool/gdrive` (1st of the month, 03:30, kept a year by sanoid), with Google's own files exported | a second working copy; monthly Drive exports | continuous; monthly | Drive is itself off-site; the home folders go through layer 4 | A deleted or broken folder or Drive file has a copy that is not the original |
| 4 | **Off-site.** restic from forge-station to GCS: `/backuppool/forge-ops-backup`, `/backuppool/forge-erp-backup`, `/bezapool/files`, and the workstations' shared home folders (the vault, Syncthing's list, Syncthing's identity) read from a read-only btrfs snapshot of `/home` (ADR 0016) | encrypted restic repository in GCS | 04:00; `restic check` Sundays 05:00 | **Yes (this is the off-site copy)** | Data survives the loss of the house |

**Rebuilding a host is not a layer.** Every host is rebuilt by Ansible from this repository (on GitHub, GitLab and Gitea), and nothing is restored as a machine image; Drill F covers it on paper. Google Drive also lives in Drive itself and on both workstations at `~/GoogleDrive` through Insync; forge-station's copy is on `bezapool/googledrive` and is not snapshotted. Insync keeps Google's own files as links and mirrors deletions within minutes, which is why the monthly copy stays (#2031, 2026-12-08).

**Nightly chain:** 02:30 Postgres and ClickHouse dumps → 02:45 forge-ops rsync → 03:30 ERPNext bench backup and push → 04:00 restic to GCS. The 04:00 off-site run therefore carries same-night dumps.

---

## Drill procedures

Each drill is self-contained and **non-destructive to production**: restores always land on a throwaway target (scratch database, scratch site, scratch directory), which is removed afterwards.

### Drill A — VM image restore — RETIRED

> **Retired 2026-12-05** with Proxmox. There are no VMs and no vzdump images to restore: hosts are rebuilt from code, and `bezapool/vzdump` holds only the last images from before the cut-over (#1971). The procedure and its runs stay in the drill log as the record.

### Drill B — Off-site restic restore (layer 4) — *highest DR value, never exercised by ops*

This is the single most important drill: it is the only test that the GCS download path, the restic repository password and the GCS service-account credentials all still work together. `restic check` does **not** cover this (it verifies repository metadata, not a data round-trip).

```bash
# On forge-station as root. The repository, password and credentials are the
# ones the nightly job uses (roles/restic-gcs):
. /etc/bezaforge/restic.env
restic snapshots --compact | tail -5               # newest snapshot IDs
mkdir -p /root/dr-drill
# Restore ONE known path from the latest snapshot (small and verifiable):
restic restore latest --include /backuppool/forge-erp-backup --target /root/dr-drill
# Check a real file came back intact:
find /root/dr-drill -name '*.sql.gz' -o -name '*.tar' | head
gunzip -t /root/dr-drill/backuppool/forge-erp-backup/backups/<TS>-database.sql.gz
tar -tf /root/dr-drill/backuppool/forge-erp-backup/backups/<TS>-files.tar | head
rm -rf /root/dr-drill
```

**Pass =** a real backup file downloads from GCS and passes an integrity read (`gunzip -t`, `tar -tf`). If restic errors on the password or credentials, **that is the finding**: fix it before it is an emergency. On the annual run, also restore one file from the home-folder set (a vault note, by its path inside the `/home` snapshot) to prove that half of the repository.

### Drill C — Postgres dump restore (layer 2, forge-ops)

Restore a service's nightly dump into a scratch database inside its own container, never over the live database. Example: Gitea (adjust the service and container per `roles/db-dumps` defaults).

```bash
# On forge-ops as <admin>. The dumps are on forge-station's backuppool, over NFS.
ls -t /mnt/backuppool/forge-ops-backup/gitea/dumps/*.sql.gz | head -1
# Create a scratch database and load into it (socket auth inside the container):
docker exec gitea-db \
  psql -U <superuser> -c 'CREATE DATABASE dr_drill;'
gunzip -c /mnt/backuppool/forge-ops-backup/gitea/dumps/<TS>.sql.gz | \
  docker exec -i gitea-db \
  psql -U <superuser> -d dr_drill
# Spot-check a couple of core tables, then drop:
docker exec gitea-db \
  psql -U <superuser> -d dr_drill -c '\dt' | head
docker exec gitea-db \
  psql -U <superuser> -c 'DROP DATABASE dr_drill;'
```

> The superuser is whatever `POSTGRES_USER` each container sets: read it with `docker exec <container> printenv POSTGRES_USER`. Some services inject a `PGHOST` that forces TCP and password auth; if a dump or restore hits `fe_sendauth: no password supplied`, add `-e PGHOST=/var/run/postgresql` to force the local Unix socket, and check the `db-dumps` defaults for per-service `pghost` overrides.

### Drill C2 — ClickHouse restore (layer 2, LangFuse)

LangFuse keeps every trace in ClickHouse, and the Postgres dump holds only its users, projects and keys. Restore the nightly tar into a scratch database beside the live one. The ClickHouse image has no shell, so the file goes in through `docker cp`.

```bash
# On forge-ops as <admin>.
f=$(ls -t /mnt/backuppool/forge-ops-backup/langfuse/dumps/*.clickhouse.tar | head -1)
sudo tar -C / --transform 's|.*|drill.tar|' --owner=101 --group=101 --mode=0640 -cf - "${f#/}" | docker cp - langfuse-clickhouse:/var/lib/clickhouse/backups/
docker exec langfuse-clickhouse clickhouse client --query "RESTORE DATABASE default AS dr_drill FROM File('drill.tar')"
# Compare with the live tables. Live may hold a little more, written since 02:30:
docker exec langfuse-clickhouse clickhouse client --query "SELECT database, table, sum(rows) FROM system.parts WHERE active AND database IN ('default', 'dr_drill') GROUP BY ALL ORDER BY table, database"
docker exec langfuse-clickhouse clickhouse client --query "DROP DATABASE dr_drill SYNC"
# The next nightly run clears only its own files, so remove this one:
sudo rm "$(docker volume inspect --format '{{ .Mountpoint }}' langfuse_langfuse_clickhouse_data)/backups/drill.tar"
```

**After losing the volume,** start `langfuse-clickhouse` alone on an empty one, before `langfuse-web` creates its tables, create `/var/lib/clickhouse/backups` with one `BACKUP DATABASE default TO File('empty.tar')`, copy the tar in the same way, and run `RESTORE DATABASE default FROM File('drill.tar')`. Then restore the Postgres dump from the same night and start the rest.

### Drill D — ERPNext app-consistent restore (layer 2, financials)

Prove the ERPNext `bench backup` can be restored: it is the layer that protects the books. Restore into a **scratch site**, never the live `erp.bezaforge.dev`.

```bash
# On forge-ops as <admin>. The newest bench backup set (database and files):
ls -t /var/lib/docker/volumes/erpnext-one_sites/_data/erp.bezaforge.dev/private/backups/ | head
# Restore into a throwaway site (does NOT touch erp.bezaforge.dev):
docker exec erpnext-one-backend-1 bench new-site dr-drill.local --no-mariadb-socket --admin-password <tmp> --mariadb-root-password <root>
docker exec erpnext-one-backend-1 bench --site dr-drill.local restore /home/frappe/frappe-bench/sites/erp.bezaforge.dev/private/backups/<TS>-database.sql.gz
# Confirm it migrates and lists the apps, then drop the scratch site:
docker exec erpnext-one-backend-1 bench --site dr-drill.local list-apps
docker exec erpnext-one-backend-1 bench drop-site dr-drill.local --force --no-backup
```

**Pass =** the scratch site restores and lists the ERPNext apps. The minimum check, if a scratch site is not wanted, is `gunzip -t <TS>-database.sql.gz` to prove the dump is not truncated; a real `bench restore` is the true proof. The same set is also on forge-station in `/backuppool/forge-erp-backup/backups`, with sanoid snapshots behind it.

### Drill E — File-level recovery from snapshots (layer 1)

ZFS snapshots are browsable read-only under `.zfs/snapshot/`, and snapper's under `/.snapshots` and `/home/.snapshots`: no rollback is needed to recover a file.

```bash
# On forge-station as root, ZFS:
zfs list -t snapshot -o name,creation bezapool/files | tail -5
ls /bezapool/files/.zfs/snapshot/                    # each directory is a point in time
cp /bezapool/files/.zfs/snapshot/<snap>/<some-file> /root/dr-check && cmp /root/dr-check /bezapool/files/<some-file>; rm /root/dr-check

# On either workstation, btrfs (snapper):
sudo snapper -c home list | tail -5
sudo ls /home/.snapshots/<n>/snapshot/<user>/
```

**Pass =** a file from a past snapshot reads back byte-intact.

### Drill F — Full DR tabletop (annual, no execution)

A walkthrough, not a live restore: "forge-station is gone, rebuild from zero." Confirm you can, on paper, name every step and where each dependency lives:

- Reinstall Arch on the LTS kernel (`forge-station-cut-over.md` is the record of the last time), then run Ansible from the laptop to put the roles back.
- **If the pool disks survived,** import `bezapool` and `backuppool` (`zpool import`), and everything on them is back as it was. **If they did not,** the share, the backup copies and the home folders come back from GCS (Drill B); the vzdump images and the monthly Drive copy are gone with the pools, and Drive itself is still in Google and on the laptop.
- forge-ops is rebuilt the same way: Ansible, then its databases and ERPNext from the dumps (Drills C and D).
- Confirm the Ansible vault password, the restic password and the GCS credentials are recorded in **Bitwarden** and reachable without the house.

### Drill G — forge-agents restore onto a spare VM (the agent team) — RETIRED

> **Retired 2026-10-21** with the agent team and forge-agents. There is no
> longer a backup to restore: its roles are gone and `bezapool/forge-agents-backup`
> is destroyed. The procedure below ran once, on 2026-10-09, on a Proxmox VM
> that no longer exists; it is kept as the record of that run.

forge-agents is bare metal and is rebuilt from code, not from an image; only
its data is backed up (Brizza ADR 0018). This drill proves both halves: the
role installs Hermes on a bare host, and the nightly backup
(`roles/hermes-backup`, pulled by `roles/forge-agents-backup-pull`) restores
into it with the agents' profiles, memory and boards.

**Three things that must not happen**, each with the step that prevents it:

- **A restored agent must never reach Discord.** The archive holds every
  agent's live bot token, and a second gateway serving them takes the real
  agents offline. ⚠️ `hermes import` INSTALLS, ENABLES AND STARTS THE
  GATEWAY ITSELF when it finishes (found in the first drill, 2026-10-09:
  "User service installed and enabled ... Gateway service running"). The
  role's `hermes_team_install_only` keeps a gateway off the host before
  the restore; it does nothing about the one the restore starts. What
  stops it reaching Discord is step 4: the drill host is cut off from the
  internet BEFORE the archive is restored. Step 6 then stops and removes
  the gateway.
- **The restored subscription login must never be used.** It refreshes by
  single-use token: one refresh from the drill host would end the real
  host's login for every agent. The same internet block prevents it, and
  step 5 moves `auth.json` aside the moment the restore finishes.
- **The restored Syncthing identity must never run.** It is the real
  host's device, and two of one device corrupts the vault sync.
  `host-settings.tar.gz` is listed, never unpacked into place.

```bash
# 1. The VM. Add this block to terraform/vms.tf (it is not kept there
#    between drills), then apply it alone. `cloud_init_user` has to be set
#    in the untracked terraform.tfvars. VMID 104 and 10.10.50.21 were free
#    on 2026-10-09; check before reusing them.
#
#      module "forge_agents_drill" {
#        source          = "./modules/proxmox-vm"
#        vm_id           = 104
#        name            = "forge-agents-drill"
#        description     = "TEMPORARY — restore drill for the forge-agents backup. Destroy when the drill is recorded."
#        node_name       = var.proxmox_node
#        cores           = 4
#        memory          = 6144
#        disk_size       = 40
#        storage_pool    = "vm-fast"
#        bridge          = "vmbr0"
#        vlan_id         = 50
#        ip_address      = "10.10.50.21/24"
#        gateway         = "10.10.50.1"
#        ssh_public_key  = var.ssh_public_key
#        cloud_init_user = var.cloud_init_user
#        tags            = ["drill", "temporary"]
#        on_boot         = false
#      }
cd terraform && terraform init && terraform apply -target=module.forge_agents_drill

# 2. Put the host in the inventory's drill_hosts group, with a host_vars
#    file holding: ansible_host, ansible_user, hermes_user, hermes_team_dir,
#    hermes_team_install_only: true, hermes_never4ga_mcp_enabled: false.
#    Pin its SSH host key from a trusted path, not on first sight:
ssh root@forge-hypervisor 'qm guest exec 104 -- cat /etc/ssh/ssh_host_ed25519_key.pub'

# 3. Hermes, installed by the same role that installs it on forge-agents,
#    and nothing else. The become password is empty on a cloud-init VM:
cd ansible && ansible-playbook site.yml --limit forge-agents-drill --ask-become-pass --ask-vault-pass

# 4. ⚠️ BEFORE ANY CREDENTIAL ARRIVES: cut the drill host off from
#    everything but the LAN, and prove it.
ssh <admin>@10.10.50.21 'sudo nft add table inet drill
  sudo nft "add chain inet drill out { type filter hook output priority 0; policy accept; }"
  sudo nft add rule inet drill out oifname lo accept
  sudo nft add rule inet drill out ip daddr 10.0.0.0/8 accept
  sudo nft add rule inet drill out reject
  curl -sS -m 6 -o /dev/null https://discord.com && echo "STOP: THE INTERNET IS STILL REACHABLE" || echo "internet unreachable: ok"'

# 5. The backup, from the dataset to the drill host, through the control
#    machine without touching its disk. Check it against its manifest,
#    restore it, and move the login aside in the same command:
for f in MANIFEST hermes-backup.zip host-settings.tar.gz; do
  ssh root@forge-hypervisor "cat /bezapool/forge-agents-backup/$f" \
    | ssh <admin>@10.10.50.21 "umask 077; mkdir -p ~/restore; cat > ~/restore/$f"
done
ssh <admin>@10.10.50.21 'cd ~/restore && grep -E "^[0-9a-f]{64}  " MANIFEST | sha256sum --check --strict \
  && ~/.local/bin/hermes import --force ~/restore/hermes-backup.zip; \
  mv ~/.hermes/auth.json ~/restore/auth.json.set-aside; chmod 000 ~/restore/auth.json.set-aside'

# 6. Stop and remove the gateway the restore started, and check that no
#    profile got a Discord adapter while it ran (each should read
#    "skipping platform 'discord'"):
ssh <admin>@10.10.50.21 'systemctl --user disable --now hermes-gateway.service
  rm -f ~/.config/systemd/user/hermes-gateway.service; systemctl --user daemon-reload
  grep -c "discord connected" ~/.hermes/logs/gateway.log; grep "skipping platform" ~/.hermes/logs/gateway.log | tail -8'

# 7. What came back. Compare with the manifest and with the live host:
ssh <admin>@10.10.50.21 'ls ~/.hermes/profiles
  python3 -c "import sqlite3,os; c=sqlite3.connect(os.path.expanduser(\"~/.hermes/kanban.db\")); print(c.execute(\"pragma integrity_check\").fetchone(), c.execute(\"select count(*) from tasks\").fetchone())"
  cat ~/.hermes/profiles/*/memories/MEMORY.md 2>/dev/null | head; tar -tzf ~/restore/host-settings.tar.gz'

# 8. Confirm the real agents never noticed, on forge-agents:
ssh <admin>@forge-agents 'systemctl --user is-active hermes-gateway.service; ~/.local/bin/hermes auth status openai-codex | head -1'

# 9. Record the result below, then destroy the VM while its block is still
#    in vms.tf, and only then remove the block, the inventory entry and the
#    host_vars file:
cd terraform && terraform destroy -target=module.forge_agents_drill
ssh-keygen -R 10.10.50.21
```

**Pass =** Hermes installs on the bare VM from the role; every profile in
the manifest is present with its soul, config and `.env`; the board holds
the same number of cards as the live host; an agent's memory reads back;
`host-settings.tar.gz` lists Syncthing's identity, Never4gA's config and
the repository key; no profile's Discord adapter ever connected from the
drill host; and the real host's gateway and login are untouched.

---

## Cadence — ratified 2026-07-11, changed 2026-12-08

Deliberately lean so it actually gets done by a solo operator. **Two tiers, one anchor date each.**

| When | Drills | Layers | Why |
|------|--------|--------|-----|
| **Quarterly** (each quarter-start) | **B — Off-site restic restore** + **E — Snapshot file recovery** | 4, 1 | B is the only test of the GCS, password and credentials path. E, about ten minutes, is the restore most likely to be needed for real. E took the place of Drill A, the VM-image restore, which went with Proxmox (changed 2026-12-08). |
| **Annual** (fold onto the Q1 run) | **C — Postgres dump restore** (rotate one service) + **D — ERPNext bench restore** + **F — Full DR tabletop** | 2, 2, all | One yearly "everything else" pass: app-level restores (the books and a rotated Postgres service) and the cross-layer tabletop. |

**Anchor:** run the quarterly **B** and **E** at each quarter-start; on the **Q1** run, add the three annual drills (C, D, F). A single recurring OpenProject item, *"DR drill — <quarter>"*, keeps it on the radar; the Q1 instance carries the annual add-ons.

*Rationale for the lean v1: the risk with a solo operator is not the cadence being wrong, it is it being too much ceremony to sustain. Start with the drills that matter most on a habit you will keep, and add rigour later if the pattern holds.*

---

## Drill log

Append one row per drill run. Keep it here (version-controlled) so the history travels with the runbook.

| Date | Drill | Target | Result | RTO (wall-clock) | Notes / findings | Operator |
|------|-------|--------|--------|------------------|------------------|----------|
| 2026-06-15 | A | forge-erp (VMID 103) → scratch 199 | ✅ Pass | ~not recorded | Booted clean, ERPNext came up. Pre-runbook baseline (recorded retroactively). | admin |
| 2026-07-11 | B | restic `latest` → /root/dr-drill | ✅ Pass | ~3s | **First-ever offsite restore drill.** GCS auth + repo decrypt + download all confirmed working. Restored `/bezapool/forge-erp-backup` (1.86 MiB) from snapshot `486f15b3`; `database.sql.gz` passed `gunzip -t`, both `-files.tar`/`-private-files.tar` passed `tar -tf`. The GCS/password/creds path — never exercised by ops before — is proven. | admin |
| 2026-07-11 | A | forge-erp (VMID 103) → scratch 199 | ✅ Pass | ~40s (restore) | 50 GB image, 68.5% sparse, `qmrestore`→disk in 39.7s. Booted NIC-down (`link_down=1`); guest-agent up ~5s; all 8 ERPNext containers `Up`, `mariadb-database` `Up (healthy)`. Confirms forge-erp guest-agent is present (not part of FORGE-79/83 gap). Scratch VM purged after. | admin |
| 2026-10-09 | G | forge-agents backup → forge-agents-drill (VMID 104) | ✅ Pass, with a finding | ~2.5 min install + 10s restore | **First restore of the agent team's backup.** Hermes v0.21.6 installed on a bare Ubuntu 26.04 VM by `roles/hermes-team` (the first fresh install through the release's new installer), same commit as the live host. The archive matched its manifest; all 7 profiles came back with soul, config, `.env`, session database and scheduled job; the board passed `integrity_check` with 22 cards, the same as live; the one memory entry read back; the settings archive listed Syncthing's identity, Never4gA's config and the repository key. **Finding: `hermes import` installed, enabled and started the gateway by itself.** The drill host had been cut off from the internet first, so no profile got a Discord adapter and the login could not refresh; the real agents and their login were untouched. Without that block the restored gateway would have connected with the live tokens. The procedure above now makes the block a numbered step. VM destroyed after. | admin |


---

## Related

- [Secret-rotation runbook](secret-rotation.md): the vault, restic and GCS secrets these drills depend on.
- ADR 0001 (MVB four-layer backup) and ADR 0016 (one off-site job for the shared home folders): the design these layers implement.
- `docs/runbooks/forge-station-cut-over.md`: the tower's reinstall, and the record of where everything went.
- `docs/runbooks/erp-to-forge-ops.md`: ERPNext's move to forge-ops.
- FORGE-60/61/62 (PR #63): the ERPNext off-site, app-consistent and retention hardening.
- `roles/hermes-backup`, `roles/forge-agents-backup-pull`: the agent host's nightly backup that Drill G restored, both removed on 2026-10-21.
