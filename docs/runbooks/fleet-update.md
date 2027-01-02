# Updating the fleet

One command brings every host up to what `main` says: OS packages, then every
pinned service. It is run by hand, about once a week. Nothing here runs on a
timer, and nothing merged is live until this pass has run.

OS packages also move by themselves, every night (`roles/auto-update`, since
2026-12-06). forge-edge, forge-station and forge-ops update after their own
backups (forge-station's AUR packages included), and the laptop only says on
Discord what is waiting. No machine reboots by itself: Discord says which one
needs a reboot, and when. The log of a night's run is in
`journalctl -u bezaforge-auto-update.service` on that host. When Arch posts a
manual-intervention notice, an Arch host stops updating until the notice is
dealt with and `sudo bezaforge-auto-update --ack-news` has been run.

```bash
scripts/fleet-update.sh
```

It works from any directory and asks once for the sudo password and the vault
password, so it needs a real terminal.

## What it does

1. **Checks the checkout.** It refuses anything but a clean `main`, pulls, and
   pushes `main` back to `origin`. The playbook then checks again that the
   checkout is `main` at the commit GitHub has. A stale checkout would put
   every image Renovate has moved since back on its old pin.
2. **OS packages**, host by host: forge-station first, because its reboot takes the pools away (forge-ops' backup mount, File Browser's sources and the Samba share); then forge-edge (the secondary resolver, #1966); then forge-ops last because it is DNS for every VLAN. forge-station is Arch, so its packages move with `pacman -Syu`: repository packages only, never AUR ones. When Arch has shipped a kernel that ZFS has not been built for yet, pacman refuses the whole upgrade, so the pass upgrades everything else, holds that kernel back (forge-station has two, `linux` and `linux-lts`, and only the one ZFS is not ready for waits) and says so in its per-host report; the kernel follows on a later pass. Until the tower's cut-over on 2026-12-05 (#1969) the pass also updated forge-hypervisor and borrowed the GPU from forge-arcade for forge-ai; all three went with Proxmox. (forge-erp came here until ERPNext moved to forge-ops on 2026-11-29, #1965.)
3. **`site.yml`.** Everything merged is deployed: container images, LangFuse, ERPNext and the rest on the servers, and forge-station's storage roles (ZFS, NFS, Samba, sanoid, restic, the Drive replica). ERPNext is upgraded rather than recreated when its image moved ([erpnext-upgrade.md](erpnext-upgrade.md)). forge-station's other plays, the desktop, gaming and local AI, and its AUR packages are not part of the pass; they run with `ansible-playbook ansible/site.yml --limit forge-station --ask-become-pass --ask-vault-pass`, as the laptop's run with `--limit laptop`.
4. **Resolvers.** Redeploying AdGuard leaves hosts on the secondary resolver.
   Each host's primary-DNS check is run now, and the pass fails if a host is
   still off the primary.
5. **`health.yml`.** ZFS pools, mountpoints, containers, failed units and
   pending reboots.
6. **Reboot summary.** Which hosts need one. The pass never reboots anything.

## What it leaves behind

The run ends by listing every task that reported a change and the hosts it
changed on, and keeps the full output under `~/.local/state/fleet-update/`,
one file per run. The recap's `changed=` count says how many; this says
which.

## Then run it again

A second run straight after should find nothing to do: `changed=0` on every host except forge-ops, where one task reports `changed` on every run by design (the ERPNext configurator container; see `roles/erpnext`). Anything else that changes twice is a defect in a role. forge-station included: at the cut-over a second run of its plays changed nothing but the deploy stamp, which moves whenever the commit does.

## Reboots

Reboot by hand, in the order the summary prints, and only inside a window you chose: forge-station takes the pools away (and your desktop, if you are at it), forge-edge takes the secondary resolver, and forge-ops takes DNS and every service. Never reboot forge-edge and forge-ops together, and wait for forge-edge to answer (`dig +short @10.10.10.30 example.com`) before rebooting forge-ops; between them they are all the resolvers there are. forge-station needs a reboot only when its kernel moved, which the summary reports. Afterwards:

```bash
scripts/fleet-update.sh --tags resolver,health
```

## Where the updates come from

Renovate runs on Mondays and on demand (`gh workflow run renovate.yml`).

| Update | What happens |
|---|---|
| Digest, patch and minor, of everything | Merges itself once CI is green |
| Major | A PR that waits for a decision, announced in Discord as "MAJOR — needs your decision" |
| Major of a database or cache engine (Postgres, MariaDB, Redis, Valkey, ClickHouse) | The same, as one PR per service, with a warning: merging it without migrating the data first stops the engine on the next pass |
| Major of MariaDB or Redis in the ERPNext stack | Not proposed; those follow what the Frappe project ships |

ERPNext and LangFuse each arrive as one grouped PR
([erpnext-upgrade.md](erpnext-upgrade.md),
[langfuse-upgrade.md](langfuse-upgrade.md)).

The rules are in `.github/renovate.json`. A merge changes git and no machine.
The "Deploy Drift" alert reports roles that have sat merged and undeployed
([deploy-drift.md](deploy-drift.md)); this pass is what clears it.

## Parts of the pass on their own

| Wanted | Command |
|---|---|
| OS packages only | `scripts/fleet-update.sh --tags update` |
| Deploy what is merged, no package upgrade | `ansible-playbook ansible/site.yml -e fleet_update=true --ask-become-pass --ask-vault-pass` (`fleet_update` keeps the laptop and forge-station's desktop plays out, as the pass does; without it `site.yml` configures every workstation too) |
| Resolvers and health after a reboot | `scripts/fleet-update.sh --tags resolver,health` |
| Health only | `ansible-playbook ansible/health.yml --ask-become-pass --ask-vault-pass` |

## Running it from a branch

To test a change to the pass itself before merging it:

```bash
scripts/fleet-update.sh --this-checkout
```

That skips the pull and both checks and deploys the checkout as it stands,
including modified files. The stamps `roles/deploy-stamp` writes will name
the branch, and they change once more when the same commit is deployed from
`main`.

## When it stops

A failed host no longer ends the pass for the others. Most plays here have
one host, and when every host in a play has failed Ansible abandons the rest
of the playbook: on 2026-10-04 a failure on forge-agents meant forge-erp was
never deployed, and on 2026-11-22 forge-ai's stopped the pass before
forge-erp, forge-files, the resolver step and the health checks (all four
hosts are gone now). So when a
pass stops before its last play, the wrapper runs it again without the hosts
that failed, up to four passes, and ends with a line naming them:

```text
LEFT OUT after failing: forge-station. Every other host was updated and checked.
```

Hosts already done converge a second time, which changes nothing. The
passwords are asked for once and kept, readable by you alone, under
`$XDG_RUNTIME_DIR` until the script ends. A pass that reached its last play
is not repeated: its failures are in the recap. Neither is a run with
`--limit`, `--tags`, `--skip-tags` or `--start-at-task`, or one made with
`ansible-playbook ansible/update.yml` directly, which still stops at the
first host to fail.

Fix the cause and run the pass for the hosts it names, with the `--limit`
line it prints. A run that did not reach the health checks for a host has
not told you that host is healthy.

- **"This checkout is not main as GitHub has it"**: use the wrapper, which
  pulls first.
- **A host is not on the primary resolver**: check that AdGuard answers
  (`dig +short @10.10.20.20 bezaforge.dev`), then
  `sudo systemctl restart systemd-resolved` on that host. See
  [dns-failover-test.md](dns-failover-test.md).
- **ERPNext refused an older version, or the ledger totals moved**:
  [erpnext-upgrade.md](erpnext-upgrade.md).
- **A health check failed**: the message names the pool, mount or container.
