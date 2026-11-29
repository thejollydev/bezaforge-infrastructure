# Moving ERPNext from forge-erp to forge-ops

> Run on 2026-11-29 for #1965, and corrected from that run: each command below
> is the one that worked. Where the first draft was wrong, the step says what
> went wrong, so a rerun does not repeat it.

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
   takes forge-erp out of `update.yml`. On 2026-11-29 that was #590.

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

The MariaDB step must not warn that a variable `is not set`. If it does,
Compose has read a `$` in the password as a variable and initialised MariaDB
with what was left: on the first run that was 1 character. Check the
password MariaDB started with against the env file, by length and hash only:

```bash
ssh 10.10.20.20 'v=$(sed -n "s/^DB_PASSWORD=//p" /opt/bezaforge/erpnext/mariadb.env | tr -d "\047"); printf "env %s %s\n" ${#v} $(printf %s "$v" | sha256sum | cut -c1-12); docker exec mariadb-database sh -c "printf \"container %s %s\n\" \${#MYSQL_ROOT_PASSWORD} \$(printf %s \"\$MYSQL_ROOT_PASSWORD\" | sha256sum | cut -c1-12)"'
```

The two lines must match. If they do not, take the empty stack down with its
volumes (`docker compose ... down -v` for `erpnext-one`, then `mariadb`, in
`/opt/bezaforge/erpnext`) and run this step again. The template quotes the
value since #591, so this should not recur.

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

All of this step runs from the laptop, and none of it needs sudo or the vault
password. No secret is typed or printed: the root password is read inside
forge-ops from the MariaDB container, and the Administrator password is a
throwaway generated there, replaced by the restored database.

Copy the set from step 3 (put its timestamp in `SET`) straight from one
backend container to the other:

```bash
SET=20261129_142321
ssh 10.10.20.50 "docker exec erpnext-one-backend-1 sh -c 'cd sites/erp.bezaforge.dev/private/backups && tar -cf - $SET-*'" \
  | ssh 10.10.20.20 "docker exec -i erpnext-one-backend-1 sh -c 'rm -rf /tmp/erp-restore && mkdir -p /tmp/erp-restore && tar -C /tmp/erp-restore -xf - && ls -l /tmp/erp-restore'"
```

Four files, all with that timestamp.

Then create the site, restore into it, put back the encryption key, migrate
and read the ledger totals, all on forge-ops:

```bash
ssh 10.10.20.20 bash -s <<'REMOTE'
set -euo pipefail
B=erpnext-one-backend-1
export DBPW="$(docker exec mariadb-database printenv MYSQL_ROOT_PASSWORD)"
export ADMINPW="$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')"

docker exec -e DBPW -e ADMINPW $B sh -c '
  bench new-site erp.bezaforge.dev --mariadb-user-host-login-scope=% \
    --db-root-password "$DBPW" --admin-password "$ADMINPW"'

docker exec -e DBPW -e ADMINPW $B sh -c '
  R=/tmp/erp-restore
  bench --site erp.bezaforge.dev restore "$(ls $R/*-database.sql.gz)" \
    --with-public-files "$(ls $R/*-files.tar | grep -v private-files)" \
    --with-private-files "$(ls $R/*-private-files.tar)" \
    --db-root-password "$DBPW" --admin-password "$ADMINPW"'

docker exec $B sh -c '
  k=$(python3 -c "import json,glob; print(json.load(open(glob.glob(\"/tmp/erp-restore/*site_config_backup.json\")[0]))[\"encryption_key\"])")
  bench --site erp.bezaforge.dev set-config encryption_key "$k"'

docker exec $B bench --site erp.bezaforge.dev migrate
docker exec $B bench --site erp.bezaforge.dev execute frappe.db.sql --args '["select count(*), sum(debit), sum(credit) from `tabGL Entry` where is_cancelled = 0"]'
REMOTE
```

The last line must match step 3's exactly. On 2026-11-29 both read
`[[280, 5811.13, 5811.13]]`. If they differ, stop here and go to
**The way back**.

Why it is done this way:

- **`new-site` first.** In this Frappe version `restore` refuses a site that
  does not exist (`erp.bezaforge.dev does not exist`), even though its
  `--help` offers options for a new one. The first attempt stopped there,
  having changed nothing.
- **`--mariadb-user-host-login-scope=%`.** The backend reaches MariaDB from
  another container, so the site's database user must be allowed from any
  host. `restore` then drops and recreates the database under the same name,
  and recreates the user scoped to the backend's current address only. The
  `%` user from `new-site` keeps its grants on that database name, so the
  site keeps working when the backend's address changes.
- **`--admin-password`.** Both commands prompt for one without it, and a
  `docker exec` with no terminal aborts at the prompt.
- **No `--force`.** It only skips the check against restoring an older
  version over a newer one, which this is not.
- **The encryption key.** `new-site` generates its own, and without the old
  one every stored password and API secret in ERPNext stops decrypting.
- **Migrate** is the same version, so it finds nothing to do. Its message
  `flow server not running ... 'ps'` is a v16 option this site does not use.

Then turn the scheduler back on. A restore leaves it disabled, and forge-erp
had it enabled:

```bash
ssh 10.10.20.20 'docker exec erpnext-one-backend-1 bench --site erp.bezaforge.dev scheduler enable'
```

Before going on, check the site through Traefik's network. It should answer
`{"message":"pong"}`:

```bash
ssh 10.10.20.20 'docker exec traefik wget -q -O - --header "Host: erp.bezaforge.dev" http://erpnext-one-frontend-1:8080/api/method/ping'
```

## 5. Cut over

Land the pull request prepared in step 0, then deploy forge-ops. Traefik
picks up the new route as soon as the traefik role writes it, which ends the
downtime:

```bash
git land 590   # the cut-over pull request; #590 on 2026-11-29
ansible-playbook ansible/site.yml --tags traefik,erpnext,forge-erp --limit forge-ops --ask-become-pass --ask-vault-pass
```

The forge-erp role makes a new key on forge-ops. This puts its line on the
hypervisor in place of forge-erp's, keeps a copy of the old file, and runs the
backup once. It reads the line with Ansible, because the file is root's on
forge-ops, and refuses a line that does not start `from="10.10.10.20"` and
end `forge-erp-backup@forge-ops`:

```bash
L=$(ansible forge-ops -i ansible/inventory/hosts.yml -b -K --ask-vault-pass -o -m ansible.builtin.slurp -a src=/root/forge-erp-backup.authorized_keys | sed -n 's/.*"content": *"\([^"]*\)".*/\1/p' | base64 -d) \
  && [[ "$L" == 'from="10.10.10.20"'*'forge-erp-backup@forge-ops' ]] \
  && printf '%s\n' "$L" | ssh root@10.10.10.10 'f=/root/.ssh/authorized_keys; cp -a $f $f.bak-$(date +%Y%m%d) && { grep -v "forge-erp-backup@forge-erp\$" $f; cat; } > $f.new && chmod 600 $f.new && mv $f.new $f' \
  && ssh -t 10.10.20.20 'sudo systemctl start forge-erp-backup.service; journalctl -u forge-erp-backup.service -n 8 --no-pager'
```

The journal ends `ERP backup completed`. On 2026-11-29 the hypervisor also
held a second, broken copy of forge-erp's line, written with escaped quotes
(`from=\"10.10.20.50\"`), which sshd had been rejecting. It ended the same
way, so this removed it too.

**The first push empties the folder of forge-erp's sets.** The script mirrors
forge-ops' backups folder with `rsync --delete`, and forge-ops starts with one
set. forge-erp's earlier sets stay in the dataset's sanoid snapshots
(`zfs list -t snapshot bezapool/forge-erp-backup`), which is where the long
history lives by design. forge-erp's last set, from step 3, never reaches
bezapool, because its timer is already off. It stays on forge-erp until that
VM goes.

## 6. Check

- `https://erp.bezaforge.dev/api/method/ping` answers 200 from outside, with
  forge-erp's frontend stopped.
- It signs in, and a ledger report shows the figures it showed before.
- A saved integration password still works, which proves the encryption key.
- Grafana's blackbox probe for `https://erp.bezaforge.dev` is up.

## The way back

Until forge-erp is decommissioned, going back is:

1. Revert the cut-over pull request, which puts forge-erp back in the
   inventory and `traefik_erp_backend_url` back to `http://10.10.20.50:8080`,
   and turns off forge-ops' ERP switches. Deploy forge-ops
   `--tags traefik`. Traefik reloads the route by itself.
2. Stop forge-ops' backup timer
   (`sudo systemctl disable --now forge-erp-backup.timer` there), so two
   hosts never push to one folder.
3. On forge-erp: `docker compose -p erpnext-one -f erpnext-one.yaml start`
   in `/opt/bezaforge/erpnext`, and `sudo systemctl enable --now
   forge-erp-backup.timer`. Its key has to go back on the hypervisor too,
   from `authorized_keys.bak-<date>` there.

Anything entered on forge-ops after the cut-over is not on forge-erp, so
the way back gets harder the longer forge-ops has been live.

## Afterwards, in #1965

- One nightly backup from forge-ops in `bezapool/forge-erp-backup` and in
  restic's next GCS snapshot.
- A restore test from that backup into a scratch site.
- Then the decommission change: VM 103 in Terraform, forge-erp's host_vars,
  its Prometheus job, its Homepage entry, and the runbooks that name
  forge-erp (`erpnext-upgrade.md` first).
