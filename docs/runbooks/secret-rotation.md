# Runbook — Secret rotation policy

> **Placeholders:** `<admin>` is the admin account (`bezaforge_admin_user`), whose value is in the encrypted group vars.

**Audience:** the admin, or any future operator with `--ask-vault-pass` access.

**Status:** Policy v1 — 2026-05-17. This is a *floor* — nothing here is automated yet (HashiCorp Vault would automate; see Phase 2 guide 04). The point of the runbook is to make rotation a known, scheduled, repeatable thing rather than a never-thing.

---

## Why rotate at all

Three reasons:

1. **Limit blast radius if a secret leaks.** A leaked password that gets rotated quarterly is a 0–90-day exposure window. A leaked password that never rotates is exposed forever.
2. **Force the recovery path to stay healthy.** If you've never rotated `gitea_db_password`, then you don't know whether the rotation actually works — until you need it to, in an incident. Routine rotation is a continuous test of the rotation procedure itself.
3. **Compliance/professional habit.** Most production-grade orgs require it. Building the habit now while the homelab is small is cheaper than retrofitting it.

---

## Cadence — by secret class

| Class | Cadence | Trigger to rotate ahead of schedule |
|-------|---------|-------------------------------------|
| **Internal service DB passwords** (Postgres, RabbitMQ users for self-hosted services) | Annual | Suspected compromise; departing operator; container image CVE in the DB engine |
| **External-scope API tokens** (Cloudflare, GCS service account, future GitHub PAT) | 90 days | Suspected compromise; provider revocation; principle of least privilege change |
| **App framework secrets** (`*_SECRET_KEY`, `NEXTAUTH_SECRET`, `API_TOKEN_PEPPERS`) | Annual | Suspected compromise (rotates session tokens — forces re-login everywhere) |
| **Admin UI passwords** (Grafana, AdGuard, NetBox superuser) | Annual | Suspected compromise; password manager audit flagged weak |
| **Restic repo password** (`vault_restic_password`) | **Never under routine** | Suspected compromise only. Rotation requires re-encrypting the entire restic repo — high-effort + creates a window without an off-site backup. Treat as a long-lived secret with a Bitwarden audit trail. |
| **Restic GCS service-account JSON** (`vault_gcs_credentials_json`) | 90 days (the key, not the SA) | Suspected compromise; SA permission scope change |
| **TLS certs** (Let's Encrypt via Traefik) | Auto (~60d) | Renewal failure (Cloudflare DNS-01 API token expired) |
| **SSH host keys** | **Never under routine** | Host re-built; suspected compromise of the host (then full re-key + known-hosts cleanup across all clients) |
| **SSH user keys** (the admin's `~/.ssh/`) | When practical (every ~2 years) | Workstation compromise; key algorithm deprecation |
| **ansible-vault password** | Annual | Workstation compromise; password manager audit |

---

## Secret inventory

Which secrets there are, when each was last changed and when the next change is due are not in this public repository. The admin keeps that record privately and updates it every time a rotation lands. The names the templates expect are in `ansible/roles/*/templates/*.j2`.

### ⚠️ AdGuard Home admin — the one secret that exists in TWO places

**Changed 2026-08-09 (#649). This entry used to sit in the "Not in vault" list below; that is no longer true, and rotating it the old way now breaks Ansible.**

The credential is **set in the AdGuard web UI** and **mirrored into ansible-vault**, because `roles/adguard` needs it to reach the control API and reconcile the DNS rewrite table. Three copies, with a clear hierarchy:

| Where | Role |
|---|---|
| **Bitwarden** `adguard-admin-bezaforge` | Human source of truth. Deliberately records raw IPs (`http://10.10.20.20:3053`, DNS `10.10.20.20:53`) rather than a `*.bezaforge.dev` name — AdGuard *is* the DNS, so during an AdGuard outage no name-based path to it resolves. |
| **AdGuard UI** (Settings → Users) | Where the value is actually set and enforced. |
| **ansible-vault** `host_vars/forge-ops/vault.yml` | A derived machine copy. Exists only so `roles/adguard` can authenticate to the control API. |

**Rotation procedure — all three, in this order:**

1. Change it in the **AdGuard web UI** (Settings → Users).
2. Update **Bitwarden**.
3. `ansible-vault edit ../../bezaforge-secrets/host_vars/forge-ops/vault.yml` → update `vault_adguard_admin_user` / `vault_adguard_admin_password`.
4. **Prove it took:** `ansible-playbook site.yml --tags adguard --ask-become-pass --ask-vault-pass`. The "Read AdGuard's live rewrite table" task must succeed.

⚠️ **Step 4 is not optional.** Skipping steps 3–4 does not fail at rotation time — nothing breaks, nothing warns. It surfaces later as a `401` on the next `--tags adguard` run, and whoever hits it will not connect it to a password change weeks earlier. The failure is silent and time-delayed, which is exactly the shape that makes it expensive.

**Not in vault — UI-managed (rotate via the service's own UI):**

- ERPNext admin password
- NetBox superuser is `netbox_superuser_password` above *for initial seed only* — subsequent rotation is done in the NetBox UI.
- **OpenProject:** sign-in is a local admin account (seeded on first boot) — no external OIDC configured, so no OAuth client secret to rotate. Rotate the admin password in the OpenProject UI (replaced Plane 2026-07, FORGE #455).

---

## Rotation procedure — by class

### Internal DB password (Postgres, RabbitMQ)

Pattern (example: `gitea_db_password`):

```bash
# 1. Generate new password (pick one, save to Bitwarden under "gitea_db_password")
openssl rand -base64 32 | tr -d '/+=' | head -c 32 ; echo

# 2. Update inside the running container BEFORE updating Ansible — if step 4
#    fails the password mismatch only affects the container restart, not
#    config drift.
ssh -t <admin>@10.10.20.20
docker exec -it gitea-db psql -U gitea -c "ALTER USER gitea WITH PASSWORD '<new>';"
exit

# 3. Edit the vault file
cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure
ansible-vault edit ../bezaforge-secrets/host_vars/forge-ops/vault.yml --ask-vault-pass
# update the gitea_db_password: value to <new>

# 4. Re-render compose + restart so the application picks up the new password
ansible-playbook -i ansible/inventory ansible/site.yml \
    --tags services --limit forge-ops \
    --ask-become-pass --ask-vault-pass

# 5. Verify
curl -fsSL -o /dev/null -w "%{http_code}\n" https://git.bezaforge.dev   # 200
docker logs gitea --tail 50 | grep -iE "error|fatal"                     # empty

# 6. Update "Last rotated" in the private record
```

**Why update the DB first, then Ansible:** If you flip Ansible first then the DB, the application will run for 2–30 minutes (until the compose redeploy) with the wrong cached password and you'll get auth errors in the logs that look like an incident. DB-first → Ansible avoids the window.

### External-scope API token (Cloudflare, GCS)

1. Generate the new token in the provider UI **with the same scope** as the existing one. Don't delete the old token yet.
2. `ansible-vault edit` the variable.
3. `ansible-playbook` with the tags for **every** consumer of that variable.
4. Verify the new token works.
5. **Then** revoke the old token in the provider UI.
6. Update "Last rotated" in the private record.

### `cloudflare_dns_api_token`

One token, two consumers: Traefik's DNS-01 challenge and the `cloudflare-ddns` container. Deploying only Traefik leaves `cloudflare-ddns` on the old value, and revoking that stops the WireGuard endpoint's record following the WAN address.

1. In the Cloudflare dashboard, open the existing token, note its permissions and zone, and create a new token with exactly those. Don't use **Roll**: it invalidates the old value at once, which removes the overlap this procedure depends on.
2. Update the variable:

   ```bash
   cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure && ansible-vault edit ../bezaforge-secrets/host_vars/forge-ops/vault.yml --ask-vault-pass
   ```

3. Deploy to both consumers. Both containers are recreated, so every route behind Traefik drops for a few seconds:

   ```bash
   cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure && ansible-playbook ansible/site.yml --tags traefik,services --limit forge-ops --ask-become-pass --ask-vault-pass
   ```

4. Verify read-only on forge-ops. `cloudflare-ddns` checks the token when it starts, and both hashes must match:

   ```bash
   ssh forge-ops 'for c in traefik cloudflare-ddns; do docker inspect "$c" --format "{{range .Config.Env}}{{println .}}{{end}}" | grep -E "^(CF_DNS_API_TOKEN|CLOUDFLARE_API_TOKEN)=" | cut -d= -f2- | sha256sum; done; docker logs cloudflare-ddns 2>&1 | tail -8'
   ```

   A wrong DNS-edit permission cannot show here: Traefik only uses it at a certificate renewal, and `cloudflare-ddns` only when the address moves. Compare the two tokens' permissions in the dashboard before revoking.
5. **Then** delete the old token in the Cloudflare dashboard.

### App framework secret (`*_SECRET_KEY`, `NEXTAUTH_SECRET`, `*_PEPPERS`)

These sign cookies/sessions/tokens. **Rotating invalidates all existing sessions** — everyone gets logged out, all API tokens issued before rotation are dead.

1. Coordinate the timing (no users mid-task; for single-user services this is a non-issue).
2. Generate new value (`openssl rand -hex 64` for `SECRET_KEY`-style values).
3. `ansible-vault edit`.
4. `ansible-playbook` → container restart.
5. Re-login to every affected service.
6. Re-issue any API tokens that were in use (e.g., NetBox API tokens for Prometheus scraping).

### `vault_restic_password` (backup encryption)

**Don't rotate routinely.** If you must:

1. Initialize a **new** restic repo in a new GCS bucket prefix with the new password.
2. Run a full backup pass into the new repo.
3. Verify a restore works from the new repo.
4. Keep the old repo for the retention window (6 months per current policy), then delete the bucket prefix.
5. Update the ansible-vault var to the new password + redeploy the `restic-gcs` role pointing at the new bucket prefix.

### `vault_gcs_credentials_json` (GCS service-account key)

The service account itself is long-lived; only the JSON key rotates:

1. In Google Cloud console → IAM → Service accounts → the restic service account (`restic-backup@<project>.iam.gserviceaccount.com`; the project is `vault_gcs_project_id`) → Keys → **Add key** → JSON.
2. `ansible-vault edit` the variable; paste the new JSON.
3. `ansible-playbook ansible/site.yml --tags restic-gcs --limit forge-station`, from the repository root.
4. Verify on forge-station, as root, with the repository and credentials the backup itself uses: `. /etc/bezaforge/restic.env && restic snapshots --no-lock --latest 1`.
5. **Then** in Google Cloud console, delete the old key.

### `ansible-vault` password itself

```bash
ansible-vault rekey --new-vault-id default@prompt ../bezaforge-secrets/group_vars/all/vault.yml ../bezaforge-secrets/group_vars/workstations/vault.yml ../bezaforge-secrets/host_vars/forge-ops/vault.yml ../bezaforge-secrets/host_vars/forge-edge/vault.yml ../bezaforge-secrets/host_vars/forge-station/vault.yml ../bezaforge-secrets/host_vars/laptop/vault.yml
```

All six files share the one password, so rekey them in one command. It reads the old password from the keyring and asks for the new one twice. Without `--new-vault-id default@prompt` it asks for nothing, uses the old password again and still says "Rekey successful". To be sure the password changed, check that a copy of a file from before no longer opens. Confirm by opening one with `ansible-vault edit` and leaving without a change. Never check it with `ansible-vault view` piped anywhere: ansible-core masks registered secrets in what it prints.

Save the new password in Bitwarden (entry: "BezaForge ansible-vault password"), and store it again in the desktop keyring on each workstation, which is where `ansible.cfg` reads it from (`scripts/ansible-keyring` has the `secret-tool store` command). Do not commit the password anywhere.

---

## Audit script idea (future)

A small script that:
1. Parses the private rotation record to get the list of variables + "Last rotated" dates.
2. Flags any row where (today - last_rotated) > cadence.
3. Optionally posts the overdue list to a Discord/email webhook.

Not built. The honest "audit" today is: open the private record, look at the dates, see if any are older than the cadence column.

When HashiCorp Vault (Phase 2 guide 04) is in, all of this becomes pull-from-Vault + Vault enforces TTLs natively — but ansible-vault + a written runbook is the floor while we get there.
