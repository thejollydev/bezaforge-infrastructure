# Upgrading ERPNext

ERPNext runs on forge-ops (on the forge-erp VM until 2026-11-29, #1965)
from a vendored frappe_docker compose file,
`ansible/roles/erpnext/files/erpnext-one.yaml`. An upgrade is the image tag
moving in that file, followed by `bench migrate`. The in-app "Update
Available" button is never used on a container deploy.

Renovate proposes each release as one PR that moves the nine image refs in
the compose file and `erpnext_version` in the role's defaults together.
Patch and minor releases merge themselves once CI is green, and the next
fleet update pass upgrades the instance with no further step. A major waits
as an open PR.

## Before merging a major

1. Read the Frappe and ERPNext upgrade guide and release notes, for anything
   that changes how entries post, how reports total, or what a form prints.
2. Take a backup first: `ssh -t forge-ops sudo systemctl start forge-erp-backup.service`.
   forge-ops is not a VM, so there is no image to take.

## Deploy

Merging changes nothing on forge-ops. The next fleet update pass
([fleet-update.md](fleet-update.md)) deploys it, or on its own:

```bash
ansible-playbook ansible/site.yml --tags erpnext --limit forge-ops --ask-become-pass --ask-vault-pass
```

When the image in the compose file is not the one the running backend was
created from, the `erpnext` role upgrades instead of only recreating the
containers:

1. Refuses to go to an older version. That means a stale checkout; pull and
   run again.
2. Makes room. With under 20 GB free it removes every image no container uses, which keeps the running image as the rollback target. If that still leaves under 20 GB it stops, with ERPNext untouched.
3. Pulls the new image, once. Seven services share it, and left to
   `compose up` it is pulled and unpacked once per service in parallel; on
   2026-11-21 that filled the disk.
4. Records the ledger totals: the number of posted GL entries and their debit
   and credit sums.
5. Runs the nightly backup job now (`bench backup --with-files`, then the
   copy to bezapool), so the dump is off the VM before anything changes.
6. Brings the stack up on the new image.
7. Runs `bench --site erp.bezaforge.dev migrate`.
8. Records the ledger totals again and fails if they differ.
9. Checks that live updates (the websocket service) answer through the frontend, on every run, and fails if they do not. The usual cause is a setting that frappe_docker's `configurator` has started writing and ours does not, because Renovate moves only the image tag. Compare ours with [upstream's compose.yaml](https://github.com/frappe/frappe_docker/blob/main/compose.yaml).

The run prints both versions, `bench version`, and both ledger lines.

## Verify

Read-only:

```bash
ssh forge-ops 'docker ps --filter name=erpnext-one --format "{{.Names}}\t{{.Status}}\t{{.Image}}"'
ssh forge-ops 'docker exec erpnext-one-backend-1 bench version'
ssh forge-ops 'docker exec erpnext-one-backend-1 bench doctor'
curl -sI https://erp.bezaforge.dev | head -1
```

Then sign in and open a list and a report. If the desk loads without its
styling, reload without the browser cache before looking further.

## If the ledger totals moved, or the migrate failed

**This path has not been drilled.** It is written from how frappe_docker and
`bench restore` work, not from having done it on this instance; treat each
step as something to check before running.

Nothing is rolled back automatically. The backup taken in step 5 is in the
site's `private/backups` directory on forge-ops and on bezapool under
`forge-erp-backup/backups`, named with the time of the run.

1. Put the old image refs back in `erpnext-one.yaml` (revert the PR) and
   deploy. The role will refuse the older version, which is correct for a
   stale checkout and wrong here, so recreate the containers by hand on
   forge-ops:

   ```bash
   cd /opt/bezaforge/erpnext && docker compose -p erpnext-one -f erpnext-one.yaml -f compose.local-traefik.yaml up -d
   ```

2. Restore the backup into the site:

   ```bash
   docker exec -it erpnext-one-backend-1 bench --site erp.bezaforge.dev restore <path to the .sql.gz> --with-public-files <public tar> --with-private-files <private tar>
   ```

3. Check `bench version` and the ledger before doing anything else.

There is no whole-machine image to fall back on any more: ERPNext left its VM
on 2026-11-29 and the VM backups went with Proxmox. For anything this
backup cannot undo, what is left is the earlier nightly backups in
`backuppool/forge-erp-backup` on forge-station, the sanoid snapshots of that
dataset, and its off-site copies in restic.
