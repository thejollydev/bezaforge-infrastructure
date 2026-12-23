# Maintain on `forge-ops`

Maintain runs at `https://maintain.bezaforge.dev` on `forge-ops`, reachable on
the LAN and over WireGuard only (never exposed to the internet).

## Architecture

- **Compose project:** `/opt/bezaforge/maintain` (managed by `roles/services`)
- **App container:** `maintain` (`git.bezaforge.dev/bezacore-labs/maintain:<sha>`,
  non-root UID `1000`, port `8000` behind Traefik only — no published host port)
- **Database container:** `maintain-db` (Postgres 18 on `maintain-db-net`,
  `internal: true`, data at `/opt/bezaforge/maintain/postgres18`)
- **Uploaded files:** `/opt/bezaforge/maintain/photos` and
  `/opt/bezaforge/maintain/manuals`, both owned by `1000:1000`
- **AI endpoint:** Lemonade on `forge-station` (`http://10.10.10.10:13305/api/v1`,
  model `Gemma-4-26B-A4B-it-GGUF`), allowed by `roles/workstation-firewall`
- **Auth:** WebAuthn passkeys bound to `https://maintain.bezaforge.dev`
  (`MAINTAIN_ORIGINS`). Everything under `/api` except `/api/health` and auth
  endpoints returns `401` without a valid session cookie.
- **Health probe:** `https://maintain.bezaforge.dev/api/health` in Prometheus
  `blackbox-http` (`ansible/roles/monitoring/files/prometheus.yml`) and on the
  Homepage Business group (`docker/homepage/config/services.yaml`).

## Passkey setup and recovery

Generate a one-time setup code (valid for 15 minutes) to enroll the first
passkey or recover from losing all passkeys:

```bash
ssh forge-ops
docker exec maintain maintain-server setup-code
```

Revoke every active session immediately (for example, after losing a device):

```bash
ssh forge-ops
docker exec maintain maintain-server sign-out-everywhere
```

## Updating the image

1. In the Maintain repository, run `./scripts/release.sh` from a clean `main`
   to build and push `git.bezaforge.dev/bezacore-labs/maintain:<commit-sha>`.
2. Update the image tag in `ansible/roles/services/files/maintain-compose.yml`.
3. Apply the change:

   ```bash
   ansible-playbook ansible/site.yml --limit forge-ops --tags services
   ```

4. Migrations run automatically on container startup. Verify
   `https://maintain.bezaforge.dev/api/health` returns `200`.

## Backups and restore

- **Database:** `roles/db-dumps` runs nightly `pg_dumpall` on `maintain-db`
  into `/mnt/backuppool/forge-ops-backup/maintain/dumps/`.
- **Photos and manuals:** `roles/forge-ops-backup-rsync` syncs
  `/opt/bezaforge/maintain/` to `/mnt/backuppool/forge-ops-backup/maintain/data/`,
  excluding `postgres18/` (the logical dump is the authoritative DB backup).
- Both are included in `backuppool`'s off-site restic backup to GCS.
- To restore: stop `maintain`, restore the gzipped SQL dump into a clean
  `maintain-db`, restore `photos/` and `manuals/` with `1000:1000` ownership,
  and start `maintain`.
