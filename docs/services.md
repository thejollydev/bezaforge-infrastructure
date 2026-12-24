# Services Reference

All services run on **forge-ops** via Docker Compose, ERPNext included since 2026-11-29 (`docs/runbooks/erp-to-forge-ops.md`). The fleet's other two machines run no containers: forge-edge holds the secondary resolver, the watch on forge-ops and the mail relay, and forge-station holds the storage pools, the backups and local inference.
Base path: `/opt/bezaforge/{service}/docker-compose.yml`

---

## Reverse Proxy & SSL

### Traefik v3
- **Image:** `traefik:v3`
- **Ports:** 80 (HTTP → HTTPS redirect), 443 (HTTPS). Dashboard at `traefik.bezaforge.dev` (`api.insecure: false`, basicauth via `traefik_basicauth_hash`) — no published 8080 host port
- **Config:** Static config in `traefik.yml`, dynamic config via Docker labels + the file provider (`/etc/traefik/dynamic/` for off-box routes)
- **SSL:** Per-host certs via Let's Encrypt DNS-01 (Cloudflare API) — each service router requests its own cert via the `letsencrypt` resolver (**no `*.bezaforge.dev` wildcard SAN**). `dnsChallenge.resolvers: [1.1.1.1, 8.8.8.8]` to bypass the AdGuard split-horizon SOA-walk (FORGE-22)
- **Notes:**
  - `acme.json` must be `chmod 600` or Traefik refuses to write certs
  - Use `propagation.delayBeforeChecks: 30s` (not `delayBeforeCheck`) in Traefik v3.6+
  - All services added via Docker labels — no static routing config needed

---

## DNS & Network Services

### AdGuard Home
- **Port:** 53 (DNS) on `10.10.20.20` only, 3053 → container 3000 (web UI, internal)
- **Role:** **Primary** DNS for all VLANs. Since #638 there is a **secondary**: dnsmasq on forge-edge (`10.10.10.30`, `roles/dnsmasq`). It was on the tower (`10.10.10.10`, then forge-hypervisor) until #1966 moved it.
- **What DHCP hands out:** since 2026-11-07 (#1666), every network's DHCP in the Omada controller gives clients `10.10.20.20` then the secondary (`10.10.10.30` since #1966, `10.10.10.10` before it), so phones, TVs and other DHCP devices keep resolving when AdGuard or forge-ops is down. The Omada ACL rule "Bunker to secondary DNS" lets the Home Wi-Fi VLAN reach `10.10.10.30` on port 53 and nothing else on Management; it must stay above "Bunker VLAN Isolation". Clients do not stick to the first server, so some lookups bypass AdGuard's filtering even while it is up. That was accepted: a fallback for everything matters more than complete ad blocking.
- **Key config:** wildcard rewrite `*.bezaforge.dev → 10.10.20.20` plus per-host overrides. Since #649 the rewrite table is **codified** in `bezaforge_dns_rewrites` (`group_vars/all`) and reconciled into AdGuard through its control API — add records there, not in the web UI.
- **Allowed for forge-ops alone:** since #2098 a name that a blocklist stops but a service on forge-ops needs is allowed for the client `10.10.20.20` only, by a custom rule the `adguard` role reconciles from `adguard_allow_hosts`. The list is in forge-ops's encrypted vars (`scripts/adguard-allow-vault-setup.py`), and every other device stays blocked. AdGuard sees forge-ops and all of its containers as that one client.
- **Notes:** ⛔ **Do NOT disable `systemd-resolved`.** This line previously said the opposite; it was wrong and following it would break things. Verified live 2026-08-09: resolved is `active` + `enabled` on forge-ops and the two coexist on different addresses — AdGuard binds `10.10.20.20:53`, resolved binds only the stubs `127.0.0.53:53` / `127.0.0.54:53`. There is no conflict, and the compose file binds AdGuard to the specific IP precisely so there isn't. Disabling resolved on forge-ops would also remove what `roles/dns-client` configures there: the host's own resolution and the `bezaforge_dns_primary_in_use` metric.

---

## Observability Stack

### Prometheus
- **Image:** `prom/prometheus`
- **Scrape interval:** 15s
- **Targets:** Node Exporter (all hosts), cAdvisor (forge-ops), service-specific exporters
- **Notes:** Data directory must be `chown 65534:65534` before first start

### Grafana
- **Image:** `grafana/grafana`
- **Provisioning:** Data sources and dashboards provisioned via config files
- **Data sources:** Prometheus, Loki
- **Notes:** Data directory must be `chown 472:472` before first start

### Loki + Promtail
- **Images:** `grafana/loki`, `grafana/promtail`
- **Role:** Loki ingests logs; Promtail tails Docker container logs and ships to Loki
- **Notes:** Loki data directory must be `chown 10001:10001` before first start

### Uptime Kuma
- **Image:** `louislam/uptime-kuma`
- **Role:** HTTP/HTTPS availability monitoring with alert notifications
- **Monitors:** All services and hosts, plus push heartbeats from the nightly jobs. The monitors live in Uptime Kuma's own database, not in this repository

### cAdvisor
- **Image:** `gcr.io/cadvisor/cadvisor`
- **Role:** Per-container CPU/memory/network metrics → scraped by Prometheus

### Node Exporter
- **Role:** Host-level system metrics (CPU, memory, disk, network)
- **Deployed on:** forge-ops, forge-edge and forge-station (a systemd service on each host)

---

## Developer Tools

### Gitea
- **Image:** `gitea/gitea`
- **Role:** Self-hosted Git server (internal repos, mirrors)
- **Storage:** Persistent volume for repositories

### Git mirror sync
- **Runs as:** systemd timer `bezaforge-git-mirror-sync.timer` on forge-ops, every five minutes (not a container)
- **Role:** copies each repository's `main` from GitHub to GitLab and Gitea, for merges made away from the workstation's `git land` (GitHub's app, a website's writing editor). Repositories are found on Gitea, so a new one is picked up on its own. Never forces a push: a mirror holding a commit GitHub doesn't is refused and reported, never overwritten
- **Secrets:** a read-only fine-grained GitHub token per owner, a GitLab token and a Gitea token, all vaulted (shape in `ansible/roles/git-mirror-sync/defaults/main.yml`). Installs nothing until they're set
- **Alerting:** the generic failed-unit alert, once a failure has lasted 15 minutes (three runs). See what failed: `journalctl -u bezaforge-git-mirror-sync`
- **Ansible role:** `ansible/roles/git-mirror-sync/`

### OpenProject
- **Image:** `openproject/openproject` all-in-one (bundles Postgres + memcached + web + Rails workers under one supervisor), pinned to a release tag; Renovate tracks it
- **Role:** Self-hosted project + work tracking at `pm.bezaforge.dev` — the live work tracker (replaced Plane 2026-07, FORGE #455). Its Community REST API v3 filters server-side (unlike Plane CE), so the Claude Code integration works via the free `op-query` helper
- **Auth:** local admin (seeded on first boot); no external OIDC configured
- **Notes:** first boot is slow (~5–10 min: DB init + migrations + seeding — a 502 during that window is expected). ⚠️ **Backup gap:** data is in named volumes, not yet covered by db-dumps/rsync — a pilot-phase holdover now that this is the source of truth (FORGE #455 follow-up)
- **Ansible role:** `ansible/roles/openproject/`

### NetBox
- **Image:** `netboxcommunity/netbox`
- **Role:** IP address management, network topology documentation
- **Backend:** PostgreSQL + Redis

---

## File Access

### File Browser Quantum
- **Image:** `gtstef/filebrowser:2.0.2-stable` (pinned by digest), the full image with ffmpeg for video previews
- **Runs on:** forge-ops, as the `filebrowser` compose project under `/opt/bezaforge/filebrowser`. It ran in its own container on the hypervisor (forge-files, CT 104) until #1968
- **Role:** a web file manager over the file share at `files.bezaforge.dev`: browse, preview and download from any browser, the phone included, at home or over WireGuard. The share is one source; the Drive replica is a second, read-only, and forge-station's real `~/Projects`, read-only, is a third (`docs/runbooks/workstation-sync.md`). The Drive replica is its only view of Google Drive: the share's live Drive mount was retired on 2026-12-07
- **Storage:** the three sources are NFS mounts on forge-ops (`/mnt/filebrowser/*`) from the file server, forge-station (forge-hypervisor until the cut-over on 2026-12-05). The container runs as the share's owner (1500:1500) and the share's export squashes every forge-ops user to that owner, so writes are owned like writes through Samba. The container will not start unless all three are NFS mounts. Its own state, a SQLite database, is in `data/` and goes to bezapool with the nightly rsync; the preview cache beside it does not
- **Auth:** two logins. The owner's is an administrator, with write access granted once by hand; the phone's can view and download only. Passwords are vaulted in forge-ops' vault (`scripts/filebrowser-vault-setup.py`)
- **Network:** no published port; Traefik reaches it over `bezaforge-net`, routed by the container's labels
- **Monitoring:** the blackbox probe checks `files.bezaforge.dev` through Traefik, and `health.yml` checks the three NFS mounts. Homepage has a tile
- **Ansible roles:** `ansible/roles/filebrowser/`, with the mounts in `nfs_mounts` (`host_vars/forge-ops`) and the exports in each file server's `nfs_server_exports`
- **Runbook:** `docs/runbooks/filebrowser-on-forge-ops.md`

---

### Home Assistant
- **Image:** `ghcr.io/home-assistant/home-assistant` (pinned by digest; Renovate moves it). Home Assistant Container, so no apps (add-ons): Home Assistant OS is the only install that has them, and Supervised lost support with 2025.12
- **Runs on:** forge-ops, as the `homeassistant` compose project under `/opt/bezaforge/homeassistant` (#2060)
- **URL:** `https://ha.bezaforge.dev`
- **Network:** two networks. `bezaforge-net` carries Traefik's requests and the default route. A macvlan network on forge-ops's second port (`enp43s0`), cabled to a gateway port on The Bunker (VLAN 40) untagged, gives the container its own address there, `10.10.40.20`, with a fixed MAC that an Omada DHCP reservation holds. That leg is what lets discovery work: mDNS, SSDP and Govee's LAN control are multicast and do not cross VLANs. Inside the container that leg is the interface `bunker`, named in the compose file, and the role makes it Home Assistant's only network adapter (`.storage/core.network`): left on automatic, Home Assistant listens on the default route's network and discovers nothing. A change in Settings → System → Network is put back on the next deploy forge-ops itself has no Bunker address, so its other traffic stays symmetric through the gateway. The Bunker address also answers on 8123 in plain HTTP, outside UFW and `docker-firewall`, because macvlan traffic bypasses the host's netfilter
- **Dashboards:** two, written by the role from `files/config/`: **House** (`/house-phone`), one column for a phone held upright, and **House tablet** (`/house-tablet`), one screen for the wall tablet, which opens full screen. Change them in the repository, not in the UI. Both have five one-tap buttons, whose lights and TVs are set in `custom_templates/house.jinja`: Bright, Evening, Movie, Bedtime and Away. Bedtime and Away also turn the heat down, never up, and only while the thermostat is in Heat; hold either button to change its temperature. A button reads "On now" until a light or TV is changed by hand. Each light has a scene dropdown, from the Govee cloud integration; the ceiling light and the office lamp are switched and dimmed locally but take their scenes from the cloud too. From the full-screen tablet, `/profile` leads back to the rest of Home Assistant
- **Weather:** `weather.outside`, from Open-Meteo, for the same town as the Homepage
- **Config:** `configuration.yaml` is written by the role (defaults, the dashboards and the UI editors' include files); everything else is set in the UI and lives in `config/.storage/`. Traefik's trust is the exception: since 2026.12 an `http:` block in YAML is read only once, as a trial an admin must confirm within five minutes, so the role adds `bezaforge-net`'s subnet as a trusted proxy to `config/.storage/http` itself, stopping Home Assistant while it writes, and leaves the rest of that file alone
- **Community integrations:** Marketplace, Home Assistant's built-in successor to HACS since 2026.12, under Settings. It browses and installs from the catalog without GitHub; connecting GitHub (a device code) is needed only for custom repositories. What it installs lives in `config/custom_components/` and is backed up with `config/`. Do not install HACS separately: Marketplace removes it on start
- **Backups:** `config/` goes to bezapool with the nightly rsync, without the recorder's live SQLite database. Home Assistant's own backups (Settings → System → Backups) write a consistent copy of it into `config/backups/`, which the rsync carries
- **Monitoring:** the blackbox probe checks `ha.bezaforge.dev` through Traefik. Homepage has a tile
- **Ansible roles:** `ansible/roles/homeassistant/`, with the port in `network_link_only_interfaces` (`roles/network`, `host_vars/forge-ops`)

### Jellyfin
- **Image:** `jellyfin/jellyfin` (pinned by digest; Renovate moves it)
- **Runs on:** forge-ops, as the `jellyfin` compose project under `/opt/bezaforge/jellyfin` (#2061)
- **URL:** `https://jellyfin.bezaforge.dev`. No published ports and no host networking, so no DLNA and no discovery on the LAN: the apps are given the address
- **Library:** `bezapool/media` on forge-station, NFS-mounted at `/mnt/media` on forge-ops and seen read-only at `/media` in the container. The export squashes every client to the media owner, 1500, and Jellyfin runs as 1500. Its entry point refuses to start unless `/media` is an NFS mount, so a missing mount never empties the library; the NFS remount timer restarts it once the mount is back
- **Transcoding:** on forge-ops's Iris Xe (`/dev/dri/renderD128`, with the host's `render` group). Set once in the web UI: Dashboard → Playback → Transcoding → Intel QuickSync (QSV), with the decoding codecs the GPU has ticked
- **Set up by hand:** the first-run wizard (the admin account; the libraries under `/media`, e.g. `/media/movies` and `/media/shows`) and the transcoding setting above, all kept in `config/`
- **Theme:** Jellyfish, written by the role into `config/config/branding.xml` (`jellyfin_custom_css`), pinned to a commit and served by jsDelivr; it supports Jellyfin 12's Modern layout as well as the legacy ones. The role owns the branding, so a change in Dashboard → Branding is put back on the next run. It styles the web client and the mobile apps, not the dashboard or the native TV apps
- **Backups:** `config/` goes to bezapool with the nightly rsync; the cache does not. The library has no snapshots and no off-site copy
- **Monitoring:** the blackbox probe checks `jellyfin.bezaforge.dev` through Traefik. Homepage has a tile
- **Ansible roles:** `ansible/roles/jellyfin/`, with the mount in `nfs_mounts` (`host_vars/forge-ops`) and the export in `nfs_server_exports` (`host_vars/forge-station`)

### Seedbox (qBittorrent and Prowlarr behind ProtonVPN)
- **Images:** `qmcgaw/gluetun`, `linuxserver/qbittorrent`, `linuxserver/prowlarr` and `ghcr.io/thephaseless/byparr` (pinned by digest; Renovate moves them)
- **Runs on:** forge-ops, as the `seedbox` compose project under `/opt/bezaforge/seedbox` (#2061)
- **URLs:** `https://seedbox.bezaforge.dev`, qBittorrent's web UI, and `https://prowlarr.bezaforge.dev`, both routed by Traefik to the `gluetun` container, which holds their network
- **Web UI:** VueTorrent (#2062), a release the role downloads (checked against its sha256) and mounts at `/vuetorrent`; the role turns on qBittorrent's alternative web UI through the API. Renovate moves the version, and the checksum beside it has to move in the same PR
- **Prowlarr:** the indexers for Sonarr and Radarr (#2062), in Gluetun's namespace like qBittorrent, so its searches go through the tunnel. Gluetun still resolves container names, so Prowlarr reaches `sonarr` and `radarr`, and they reach it at `gluetun:9696`
- **Byparr:** FlareSolverr's drop-in replacement (#2062), for indexers behind Cloudflare's bot check. In Gluetun's namespace too, so Prowlarr reaches it at `http://localhost:8191`, set as a FlareSolverr indexer proxy tagged `byparr`; an indexer uses it when it carries that tag. Capped at 3 GB and 2048 threads (the cap counts threads, and one Firefox runs hundreds), with `/tmp` in RAM
- **The tunnel:** Gluetun connects to a ProtonVPN P2P server over WireGuard (`PORT_FORWARD_ONLY=on`) and firewalls everything else. qBittorrent has `network_mode: service:gluetun`, so it has no route out but the tunnel: if the tunnel drops, it is offline, not exposed. The ISP sees one WireGuard connection to Proton
- **The forwarded port:** Proton forwards a random port per connection. Gluetun runs `qbt-port.sh` when it gets one, which sets qBittorrent's listening port and binds it to the tunnel's interface, and again with port 0 on `lo` when the tunnel goes down. The script uses qBittorrent's API from localhost, so "bypass authentication for clients on localhost" is on; requests through Traefik still need the login
- **Secret:** `vault_seedbox_wireguard_private_key` in `host_vars/forge-ops/vault.yml`, the `PrivateKey` of a WireGuard config made at account.proton.me with NAT-PMP (port forwarding) ticked. It needs a paid Proton plan, and Proton's keys last a year
- **Downloads:** into `/media/downloads` (incomplete ones under `downloads/incomplete`) on the same NFS mount as Jellyfin, so moving a finished download into the library is a rename. The entry point refuses to start qBittorrent without the mount
- **Set up by hand:** the web UI password. qBittorrent prints a temporary one in its log on first start (`docker logs qbittorrent`); sign in with it and set a real one under Tools → Options → Web UI
- **Checking the tunnel:** `docker exec gluetun wget -qO- https://ipinfo.io` shows a Proton address, and `docker logs gluetun | grep -i "port forward"` the port it got
- **Backups:** qBittorrent's config and torrent list, and Prowlarr's config, go to bezapool with the nightly rsync; Gluetun's server list and VueTorrent do not
- **Monitoring:** the blackbox probes check `seedbox.bezaforge.dev` and `prowlarr.bezaforge.dev` through Traefik, which fail when Gluetun is down. Homepage has tiles
- **Ansible roles:** `ansible/roles/seedbox/`

### Sonarr, Radarr and Seerr
- **Images:** `linuxserver/sonarr`, `linuxserver/radarr` and `ghcr.io/seerr-team/seerr` (pinned by digest; Renovate moves them)
- **Runs on:** forge-ops, as the `arr` compose project under `/opt/bezaforge/arr` (#2062)
- **URLs:** `https://sonarr.bezaforge.dev`, `https://radarr.bezaforge.dev` and `https://requests.bezaforge.dev` (Seerr)
- **What they do:** Sonarr (shows) and Radarr (films) search through Prowlarr, send what they pick to qBittorrent, and move finished downloads from `/media/downloads` into `/media/shows` and `/media/movies`, renamed for Jellyfin. Seerr is the request page: it signs in with Jellyfin accounts and hands requests to Sonarr or Radarr
- **Library:** Sonarr and Radarr see the media NFS mount at `/media`, the path qBittorrent uses, so their paths agree and a move is a rename on one dataset. They run as 1500 and refuse to start without the mount. Seerr needs no library
- **Set up by hand, in the web UIs:**
  - Sonarr, Radarr, Prowlarr: the login (each asks on first visit)
  - Sonarr and Radarr: a download client, qBittorrent at host `gluetun`, port `8080`, with the qBittorrent login; root folders `/media/shows` and `/media/movies`
  - Prowlarr: the indexers; Settings → Apps → Sonarr (`http://sonarr:8989`) and Radarr (`http://radarr:7878`) with their API keys, and `http://gluetun:9696` as the Prowlarr server
  - Seerr: sign in with Jellyfin at `http://jellyfin:8096`, then add Radarr (`radarr`, 7878) and Sonarr (`sonarr`, 8989) with their API keys, and the users who may request
- **Backups:** their config directories go to bezapool with the nightly rsync, without logs and artwork
- **Monitoring:** blackbox probes for all three URLs through Traefik. Homepage has tiles
- **Ansible roles:** `ansible/roles/arr/`; Prowlarr is in `ansible/roles/seedbox/`

---

## Static Sites

### learncast (Learning podcast feed)
- **Image:** `nginx:1.30.6-alpine` (pinned by digest)
- **URL:** `learn.bezaforge.dev` — RSS feed at `/feed.xml`, episodes under `/episodes/`
- **Content:** `/opt/bezaforge/learncast/site/`, owned by the admin user and written from the laptop by `rsync` (the `learncast` repository renders lesson scripts to MP3 with Kokoro text-to-speech)
- **Notes:**
  - Simple service: no secrets, no published ports, no backup (the laptop is the source copy)
  - Range requests stay enabled so podcast apps can seek; `X-Robots-Tag: noindex` on every response
  - Reachable only on the internal network and over WireGuard, so the phone's podcast app must fetch the feed itself (AntennaPod does; Pocket Casts fetches from its servers and cannot)

---

## Dashboard

### Homepage (gethomepage.dev)
- **Image:** `ghcr.io/gethomepage/homepage`
- **Role:** Unified dashboard with service status widgets
- **Notes:** Requires `HOMEPAGE_ALLOWED_HOSTS` env var set to the service domain
- **Disk space:** the Hosts tab shows free space on each host's filesystems, and a Storage group shows bezapool and backuppool, read from node-exporter through Prometheus (`prometheusmetric` widgets, at most four values a tile). bezapool's tile also shows how much of the pool is used, from `bezaforge_zpool_used_bytes` and `bezaforge_zpool_avail_bytes`, which the sanoid role's zpool metric script writes hourly on forge-station. The laptop's exporter carries no filesystem metrics, so it has no figures (#2081)
