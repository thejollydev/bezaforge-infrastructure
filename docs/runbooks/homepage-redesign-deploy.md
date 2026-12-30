# Deploy the redesigned bezaforge homepage

The homepage at https://home.bezaforge.dev is the gethomepage/homepage
container on forge-ops. Its compose file + env template live in
`ansible/roles/services/`; its YAML config + brand images live in
`docker/homepage/{config,images}/` and are deployed by the same role.

## What gets shipped

| Source (repo)                        | Destination (forge-ops)                  |
|--------------------------------------|------------------------------------------|
| `docker/homepage/config/*.yaml`      | `/opt/bezaforge/homepage/config/*.yaml`  |
| `docker/homepage/config/custom.css`  | `/opt/bezaforge/homepage/config/custom.css` |
| `docker/homepage/images/*`           | `/opt/bezaforge/homepage/images/`        |
| `ansible/.../homepage-compose.yml`   | `/opt/bezaforge/homepage/docker-compose.yml` |
| `ansible/.../homepage-env.j2`        | `/opt/bezaforge/homepage/.env`           |

## Prerequisites

- Ansible vault unlocks (`--ask-vault-pass`) — required for the run in general,
  though `homepage-env.j2` no longer carries any secrets (the Jellyfin/Kavita/
  qBittorrent widget vars were removed when the media stack was retired, #485).
- Widget-backed tiles should be reachable from the homepage container on
  `bezaforge-net` (e.g. `langfuse`, `calibre-web`).

## Deploy

From the repo root on your workstation:

```bash
cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure/ansible
ansible-playbook -i inventory/hosts.yml site.yml \
  --limit forge-ops \
  --tags services \
  --ask-become-pass --ask-vault-pass
```

If `services` isn't a tag on the role, drop `--tags services` and run the
full play. The "Deploy homepage YAML config" and "Deploy homepage brand
images" tasks will sync the new files; gethomepage hot-reloads its YAML on
disk change automatically.

The "Restart homepage when brand images change" task only fires when the
contents of `/opt/bezaforge/homepage/images/` actually differ — first run
will restart once and pick up the new logo + favicon.

## Verify

```bash
# from forge-ops
docker ps --filter name=homepage
docker logs --tail 50 homepage    # look for "Loaded services.yaml"
ls /opt/bezaforge/homepage/config/
ls /opt/bezaforge/homepage/images/
```

In a browser, hard-reload `https://home.bezaforge.dev` (Cmd/Ctrl+Shift+R)
to bypass the cached `custom.css`. Verify both **Dashboard** and **Hosts**
tabs render, the logo appears top-left, and the cyan focus ring shows on
the search field.

## Roll back

The previous (messy) config is still on forge-ops in the homepage volume.
Ansible's copy task overwrites in place, so the old files are gone after
deploy. If the new homepage breaks:

```bash
# on forge-ops — fastest rollback: stop the container and serve a 503 via Traefik
cd /opt/bezaforge/homepage
docker compose down

# OR — revert just the YAML to a known-bad-but-working state
git -C ~/Projects/BezaCore-Labs/bezaforge-infrastructure log --oneline docker/homepage/
git -C ~/Projects/BezaCore-Labs/bezaforge-infrastructure checkout <prev-sha> -- docker/homepage/
# then re-run the ansible play
```

If `custom.css` is the problem but YAML is fine, just rename it on the host:

```bash
mv /opt/bezaforge/homepage/config/custom.css{,.disabled}
docker restart homepage
```

## Edit the design

- **Add/remove a service:** edit `docker/homepage/config/services.yaml`,
  commit, re-run the play.
- **Tweak the visual:** edit `docker/homepage/config/custom.css`, commit,
  re-run. CSS is hot-loaded.
- **Add a widget that needs secrets:** add a new `HOMEPAGE_VAR_*` entry to
  both `ansible/roles/services/templates/homepage-env.j2` and to the
  `environment:` block in `ansible/roles/services/files/homepage-compose.yml`,
  then add the corresponding `vault_*` value to the encrypted
  `bezaforge-secrets/host_vars/forge-ops/vault.yml`.

## Brand assets

The BezaForge logo's vector masters are in `brand/masters/`: the mark alone and
the mark with the name, each for dark grounds, light grounds and one colour.
The images in `docker/homepage/images/` are rendered from the mark:

| File | Master | Ground |
| --- | --- | --- |
| `bezaforge-mark.png` (256), `bezaforge-mark-512.png` | `bezaforge_mark_on-dark.svg` | transparent |
| `favicon.ico` (16, 32, 48) | `bezaforge_mark_full-colour.svg` | transparent |
| `apple-touch-icon.png` (180), `bezaforge-pwa-512.png` | `bezaforge_mark_on-dark.svg`, with padding | navy `#081221` |

The `custom.css` token block at the top of the file holds the palette.
It is the copy in this repository to update if the palette changes.
