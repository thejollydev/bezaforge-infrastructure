# Moving ERPNext from forge-erp to forge-ops

> Drafted for #1965 and not yet run. Commands that have not been tried against
> this deployment are marked **untested**; read their output before going on.

ERPNext runs on forge-erp (VM 103) as two compose projects, the shared
MariaDB and `erpnext-one`. It moves to forge-ops as the same two projects,
from the same vendored compose file, through `roles/erpnext` and
`roles/forge-erp` in the forge-ops play. The data moves through an
app-consistent `bench backup`, so the move is also the first restore test.

What differs on forge-ops:

- The frontend publishes no port. It joins `bezaforge-net`, and Traefik
  reaches it as `erpnext-one-frontend-1:8080`
  (`ansible/roles/erpnext/templates/compose.local-traefik.yaml.j2`).
- The route stays a file route, and its backend is one variable,
  `traefik_erp_backend_url`. Changing it is the cut-over, and changing it
  back is the way back.
- The nightly backup pushes to the hypervisor from forge-ops' management
  address, 10.10.10.20, with a new key.
- No qemu-guest-agent.

Three switches in `ansible/inventory/host_vars/forge-ops/vars.yml` turn it
on, each at its step below: `erpnext_manage`, `forge_erp_backup_manage` and
`traefik_erp_backend_url`.

forge-erp stays as it is, stopped, until a nightly backup from forge-ops has
reached bezapool and GCS and a restore test has passed. Until then it is the
way back.

## 0. Before the day

1. The change that added this runbook is merged and deployed to forge-ops.
   It changes nothing running: the route renders the same backend.

   ```bash
   ansible-playbook ansible/site.yml --tags traefik --limit forge-ops --ask-become-pass --ask-vault-pass
   ```

2. Give forge-ops' MariaDB its own root password, `vault_erp_db_password`
   in forge-ops' vault, generated as hex. Done on 2026-11-29. It is not
   forge-erp's: nothing needs the two to match, since step 4 reads the root
   password from forge-ops' own container and the restore creates the site's
   database user afresh. Copying forge-erp's was tried first and failed:
   ansible-core masks every secret it has registered, the vault password
   among them, and `ansible-vault view` printed that value as `$REDACTED$`,
   even into a pipe.

3. Prepare the cut-over pull request now, and leave it unmerged. In
   `host_vars/forge-ops/vars.yml` it sets:

   ```yaml
   erpnext_manage: true
   forge_erp_backup_manage: true
   traefik_erp_backend_url: "http://erpnext-one-frontend-1:8080"
   ```

   and in `ansible/inventory/hosts.yml` it takes forge-erp out of
   `erp_hosts`, so a fleet update cannot start the old stack again. It also
   takes forge-erp out of `update.yml`. It is written, on the branch
   `erp-cut-over`.

## 1. Bring up the empty stack on forge-ops

```bash
ansible-playbook ansible/site.yml --tags erpnext --limit forge-ops -e erpnext_manage=true --ask-become-pass --ask-vault-pass
```

Then, on forge-ops:

```bash
docker ps --format '{{.Names}} {{.Status}}' | grep -E 'erpnext-one|mariadb'
```

Nine containers, and the configurator exited 0. There is no site yet, so
the frontend answers nothing useful, and Traefik still sends
`erp.bezaforge.dev` to forge-erp.

## 2. Stop work on forge-erp

From here until step 5, ERPNext is down.

On forge-erp, stop its own backup push first. Its `rsync --delete` writes
to the same folder forge-ops will, and a run from the old host would delete
the new backups:

```bash
sudo systemctl disable --now forge-erp-backup.timer
```

Then stop everything that writes, and leave the backend and MariaDB up for
the dump:

```bash
cd /opt/bezaforge/erpnext
docker compose -p erpnext-one -f erpnext-one.yaml stop frontend websocket scheduler queue-short queue-long
```

## 3. Take the last backup on forge-erp

```bash
docker exec erpnext-one-backend-1 bench --site erp.bezaforge.dev backup --with-files
```

Record the ledger totals. Step 4 compares against this line:

```bash
docker exec erpnext-one-backend-1 bench --site erp.bezaforge.dev execute frappe.db.sql --args '["select count(*), sum(debit), sum(credit) from `tabGL Entry` where is_cancelled = 0"]'
```

## 4. Restore on forge-ops

Copy the newest set of four files (database, public files, private files,
site config) straight from one backend container to the other, from the
laptop. **Untested.**

```bash
ssh 10.10.20.50 'docker exec erpnext-one-backend-1 sh -c "cd sites/erp.bezaforge.dev/private/backups && p=\$(ls -t *-database.sql.gz | head -1 | sed s/-database.sql.gz//) && tar -cf - \$p-*"' \
  | ssh 10.10.20.20 'docker exec -i erpnext-one-backend-1 sh -c "mkdir -p /tmp/erp-restore && tar -C /tmp/erp-restore -xf - && ls -l /tmp/erp-restore"'
```

Four files, one timestamp, the same as step 3 printed.

On forge-ops, check the restore command's options against this version
before using them:

```bash
docker exec erpnext-one-backend-1 bench --site erp.bezaforge.dev restore --help
```

Then restore. **Untested.** The root password is read from the MariaDB
container, so it is never typed or printed:

```bash
docker exec -e DBPW="$(docker exec mariadb-database printenv MYSQL_ROOT_PASSWORD)" erpnext-one-backend-1 sh -c '
  R=/tmp/erp-restore
  bench --site erp.bezaforge.dev restore "$(ls $R/*-database.sql.gz)" \
    --with-public-files "$(ls $R/*-files.tar | grep -v private-files)" \
    --with-private-files "$(ls $R/*-private-files.tar)" \
    --db-root-password "$DBPW" --force'
```

`bench` runs from the container's working directory, the bench itself, so
the backup files are named by absolute path rather than by changing into
their folder.

The site's `encryption_key` must be the old one, or every stored password
and API secret in ERPNext stops decrypting. Copy it from the backup's site
config without printing it:

```bash
docker exec erpnext-one-backend-1 sh -c '
  k=$(python3 -c "import json,glob; print(json.load(open(glob.glob(\"/tmp/erp-restore/*site_config_backup.json\")[0]))[\"encryption_key\"])")
  bench --site erp.bezaforge.dev set-config encryption_key "$k"'
```

Then migrate (the same version, so it should find nothing to do), and
compare the ledger totals with step 3's line. They must be identical:

```bash
docker exec erpnext-one-backend-1 bench --site erp.bezaforge.dev migrate
docker exec erpnext-one-backend-1 bench --site erp.bezaforge.dev execute frappe.db.sql --args '["select count(*), sum(debit), sum(credit) from `tabGL Entry` where is_cancelled = 0"]'
```

If they differ, stop here and go to **The way back**.

## 5. Cut over

Merge the pull request prepared in step 0, then deploy forge-ops:

```bash
ansible-playbook ansible/site.yml --tags traefik,erpnext,forge-erp --limit forge-ops --ask-become-pass --ask-vault-pass
```

The forge-erp role makes a new key on forge-ops. Add the line it writes to
the hypervisor's root `authorized_keys`, copying it from `cat`, not from
Ansible's output, which escapes the quotes:

```bash
ssh 10.10.20.20 sudo cat /root/forge-erp-backup.authorized_keys
```

It starts `from="10.10.10.20"`. On forge-hypervisor, remove forge-erp's line
(the one ending `forge-erp-backup@forge-erp`) at the same time.

## 6. Check

- `https://erp.bezaforge.dev` signs in, and a ledger report shows the
  figures it showed before.
- A saved integration password still works, which proves the encryption key.
- One backup run lands on bezapool:

  ```bash
  ssh 10.10.20.20 sudo systemctl start forge-erp-backup.service
  ssh 10.10.20.20 journalctl -u forge-erp-backup.service -n 20 --no-pager
  ```

- Grafana's blackbox probe for `https://erp.bezaforge.dev` is up.

## The way back

Until forge-erp is decommissioned, going back is:

1. Set `traefik_erp_backend_url` back to `http://10.10.20.50:8080` and deploy
   `--tags traefik --limit forge-ops`. Traefik reloads the route by itself.
2. On forge-erp: `docker compose -p erpnext-one -f erpnext-one.yaml start`
   in `/opt/bezaforge/erpnext`, and `sudo systemctl enable --now
   forge-erp-backup.timer`.
3. Stop forge-ops' backup timer, so two hosts never push to one folder.

Anything entered on forge-ops after the cut-over is not on forge-erp, so
the way back gets harder the longer forge-ops has been live.

## Afterwards, in #1965

- One nightly backup from forge-ops in `bezapool/forge-erp-backup` and in
  restic's next GCS snapshot.
- A restore test from that backup into a scratch site.
- Then the decommission change: VM 103 in Terraform, forge-erp's inventory
  and host_vars, its Prometheus job, its Homepage entry, the forge-erp notes
  in `update.yml` (the changed-count floor of 1 moves to forge-ops), and the
  runbooks that name forge-erp (`erpnext-upgrade.md` first).
