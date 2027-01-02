# BezaForge Infrastructure Platform

BezaForge is a private cloud on three machines at home, built and run entirely as code. It hosts the tools a small software studio works with every day: git hosting, work tracking, monitoring and alerting, an ERP for the books, and local LLM inference on a GPU. Ansible configures every host and service, and the two workstations the fleet is run from, all from this repository.

![Ansible](https://img.shields.io/badge/Ansible-EE0000?style=flat&logo=ansible&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat&logo=docker&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-E6522C?style=flat&logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/Grafana-F46800?style=flat&logo=grafana&logoColor=white)
![Debian](https://img.shields.io/badge/Debian-A81D33?style=flat&logo=debian&logoColor=white)
![Arch Linux](https://img.shields.io/badge/Arch_Linux-1793D1?style=flat&logo=archlinux&logoColor=white)

## At a glance

- **Three machines, all bare metal.** A service host runs more than fifteen services in Docker Compose behind one TLS-terminating reverse proxy. A workstation with the GPU owns the storage pools and the backup jobs and runs local inference. A small edge node holds the three things that must outlive the other two: the second DNS resolver, the watch on the service host, and the mail relay.
- **About seventy Ansible roles.** One playbook configures the servers and the workstations alike, and another verifies the fleet read-only afterwards.
- **Five VLANs** behind one gateway, with split-horizon DNS served by two resolvers built from a single list.
- **Four layers of backup**, the last of them an encrypted off-site copy.
- **Every pull request is checked**, container images are pinned by digest and kept current by Renovate, and deploys stay human-run.

Addresses, host names, domains and other identifiers are left out of this page on purpose. The diagrams use generic labels.

---

## Architecture

![What runs where: the gateway, the service host and its services, the storage and GPU workstation with its two ZFS pools and local inference, the edge node, and the outside services they rely on](docs/diagrams/what-runs-where.drawio.svg)

| Machine | Role | Hardware | OS |
|---|---|---|---|
| Service host | Every containerised service, the ERP included | Mini PC, Core i9-12900H, 32 GB DDR5, 1 TB NVMe | Debian 13 |
| Storage and GPU workstation | Owns the ZFS pools, the file share and the backup jobs; runs local LLM and image-generation inference and game streaming on the GPU; is also a desktop that gets worked at | Ryzen 7 5800X, 48 GB DDR4, Radeon RX 7900 XT 20 GB, two NVMe drives, a two-disk ZFS pool and a one-disk backup pool | Arch Linux |
| Edge node | Second DNS resolver, the watch on the service host, mail relay | Tiny PC, Core i5-8500T, 16 GB DDR4, 256 GB NVMe | Debian 13 |
| Laptop | The other workstation, configured by the same playbook | Laptop with an NVIDIA GPU | Arch Linux |

Nothing here is a virtual machine. Until December 2026 the workstation was a Proxmox hypervisor, with the inference host, the ERP and a gaming machine as VMs declared in Terraform and the GPU handed between two of them by PCIe passthrough. The ERP moved into a container on the service host, the always-on services moved to the edge node, and the tower was reinstalled as Arch with the pools imported as they were. The Terraform module and the passthrough work are in this repository's history.

The edge node shares no hardware with the service host, so name resolution and the alert that the service host is down both survive losing it. Either workstation can run the playbooks, and the one a run starts on configures itself locally and reaches the other over SSH.

---

## Network segmentation

Five VLANs on a TP-Link Omada SDN stack. There is no switch: every host cables straight into the gateway. The service host carries management untagged and production tagged on one 2.5GbE port; the workstation and the edge node sit on management.

| VLAN | What is on it | Blocked from reaching |
|---|---|---|
| Management | SDN controller, host management interfaces, the storage and GPU workstation, the edge node | |
| Production | Service host | |
| AI | Empty since the inference VM was retired | Home Wi-Fi |
| Home Wi-Fi | Personal and IoT devices | Management, Development, AI |
| Development | Reserved | Home Wi-Fi |

- **The gateway's ACLs are a deny-list on a default-allow policy.** The last column is the deny-list, and a group of admin devices is allowed everywhere. WireGuard clients arrive on their own tunnel subnet with management access. Isolation behind the gateway is enforced on the hosts as well: UFW denies inbound by default on every machine, the workstations included, and a Docker-aware firewall source-restricts the two ports published outside the reverse proxy.
- **DNS is split-horizon with two resolvers built from one list.** AdGuard Home on the service host answers first and dnsmasq second, on a small edge node of its own so that it shares no hardware with the service host. Both are rendered from a single list in Ansible, and a parity check every 15 minutes alerts if they ever disagree. Clients never get a public resolver, because NXDOMAIN from one would stop them falling back.
- **TLS everywhere, with nothing published.** Traefik gets each service its own certificate from Let's Encrypt by DNS-01 through Cloudflare, so internal services get valid certificates without being reachable from the internet. The only public name is the WireGuard endpoint, kept on the dynamic WAN address by a Cloudflare DDNS container.

---

## Infrastructure as Code

### Ansible

About seventy roles take a fresh Debian or Arch install to a working machine. One playbook, `site.yml`, covers every machine, and `health.yml` verifies the fleet read-only afterwards. Roles are written by capability and inventory groups say which machine needs which, so the tower gets the storage, GPU, inference and gaming roles on top of the same workstation roles the laptop gets.

| Area | Roles |
|---|---|
| Server base | `common` (packages, UFW, sysctl, resolver), `ssh-server` (one SSH baseline on every host, workstations included), `fail2ban`, `unattended-upgrades`, `auto-update`, `systemd-hygiene`, `coredump`, `kernel-pin`, `crash-restart`, `cpu-idle-limit`, `network`, `admin-access` |
| Containers | `docker`, `docker-firewall`, `docker-prune`, `traefik`, `services`, `openproject`, `erpnext`, `filebrowser`, `homeassistant`, `jellyfin`, `seedbox`, `arr` |
| DNS | `adguard`, `dnsmasq`, `dns-client` |
| Observability | `monitoring` (Prometheus, Grafana with dashboards and alert rules in version control, Loki, Promtail, cAdvisor, blackbox exporter), `node-exporter`, `host-watch`, `pagecache-watch`, `mail-relay`, `deploy-stamp`, `health-check` |
| Storage and backups | `zfs`, `sanoid`, `nfs-server`, `fileshare`, `restic-gcs`, `gdrive-replica`, `db-dumps`, `minio-exports`, `postgres-major`, `syncthing`, `git-mirror-sync`, `sata-lpm`, `no-sleep` |
| Inference and gaming | `gpu-amd`, `lemonade`, `comfyui`, `disc-burning` (Blu-ray copies of the models), `gaming` (Steam and Sunshine game streaming), `controller-bridge` (a controller connected to the laptop, played on the tower) |
| Builds | `github-runner` (a GitHub Actions runner for an application's pull-request checks) |
| Workstations | `base`, `networking`, `workstation-firewall`, `aur-audit`, `desktop-kde`, `apps`, `apps-aur`, `audio`, `bluetooth`, `printing`, `shell`, `terminal`, `editor`, `dev-tools`, `ai-tools`, `dotfiles`, `chrome-web-apps` (Chrome's web apps from one list), `insync`, `drive-rclone`, `control-node`, `remote-desktop`, `gpu-nvidia`, `hardware` |

Secrets live in ansible-vault files and are injected three ways depending on the service: Jinja2-templated compose files, templated `.env` files, or no secrets at all. Personal values such as account names are variables whose values are encrypted, so the public tree carries only their names.

### Updates and CI

- **CI without CD.** Every pull request runs yamllint, ansible-lint at the `production` profile, a check of the Grafana alert rules and a scan for personal strings. Deploys stay human-run.
- **Every container image is pinned by digest.** A mutable version tag once moved in a registry, which would have silently upgraded a database-backed service.
- **Renovate** merges patch, minor and digest updates on its own once CI is green. A major version waits as a pull request and is announced for a decision. Database majors arrive one service at a time and move by dump-and-restore into a new data location, so going back is a revert.
- **One command updates the fleet.** It pulls `main`, upgrades OS packages, runs `site.yml`, checks both resolvers, runs the health checks, and ends by naming what changed. A deploy-drift alert says when a merged change has not reached the hosts.

---

## Services

| Service | What it does |
|---|---|
| Traefik v3 | Reverse proxy, per-service TLS, security headers |
| AdGuard Home and dnsmasq | Split-horizon DNS, ad and threat blocking |
| Prometheus, Grafana, Loki, Promtail | Metrics, dashboards, alerting and logs |
| Uptime Kuma | Availability checks and push heartbeats for nightly jobs |
| Gitea | Self-hosted Git, mirrored with GitHub and GitLab |
| OpenProject | Project and work tracking |
| NetBox | Source of truth for devices, cabling, IPAM, VMs and services |
| LangFuse | LLM observability (ClickHouse, Redis, MinIO) |
| Lemonade and ComfyUI | Local LLM and image-generation inference on the GPU |
| File Browser | The file share and the Drive copy from any browser, the phone included |
| Home Assistant | The house's lights, thermostat and TVs, and the wall-tablet dashboard |
| Jellyfin | Films and shows from the media library, on the TVs, phones and browsers |
| Seedbox | qBittorrent and Prowlarr, downloading into the media library through ProtonVPN only |
| Sonarr, Radarr and Seerr | Fetch and file shows and films; Seerr is the request page |
| ERPNext | Accounting and operations |
| Homepage | Service dashboard |
| Calibre-Web-Automated | Ebook library |

---

## Observability

Prometheus scrapes node exporters on every host, cAdvisor for every container and blackbox HTTPS probes of every routed service; Promtail ships container logs to Loki; Grafana holds the dashboards and the alert rules, all in version control. Alerts reach Discord from Grafana, from Uptime Kuma when a nightly job's heartbeat goes missing, and from the edge node when the service host stops answering.

- **Every routed service is probed over HTTPS.** A green host or a healthy proxy is never taken to mean the service is up.
- **The monitor is watched from outside it.** Everything that watches the fleet runs on the service host, so the edge node watches that host on its own and alerts when it stops answering ping or DNS.
- **Silent jobs are not trusted.** Each nightly job pushes a heartbeat, so a job that stops running is noticed, not just a job that fails.
- **LangFuse** traces LLM calls, token use and cost.

---

## Local inference on the GPU

The Radeon RX 7900 XT (Navi 31, gfx1100) sits in the workstation and is used directly, with the in-kernel `amdgpu` driver:

- **Lemonade**, AMD's open-source inference server, runs language models on the card with llama.cpp and speaks the OpenAI-style, Anthropic-style and Ollama-style APIs on one port.
- **ComfyUI** generates images on the same card.
- **The models are also kept on Blu-ray**, with the software to run them, so they stay usable without the internet (`scripts/models-to-disc.py`).
- **Sunshine** streams games from it to a television.

No inference leaves the building.

Before the reinstall the card was passed through to VMs at full PCIe 4.0 x16, and handed from one VM to another without rebooting the host. That needed IOMMU groups split on the hypervisor, the card bound to `vfio-pci`, and passthrough declared in Terraform through a Proxmox cluster resource mapping. `docs/deployment-notes.md` keeps what was measured.

---

## Storage and backups

The workstation owns two ZFS pools, and what lives on each follows one rule: originals on one, copies on the other.

- a **two-disk pool** for the originals: the Samba file share and the working copy of Google Drive
- a **one-disk pool** for the copies: the service host's backups, the ERP's backups and a monthly replica of Google Drive.

The service host reaches its backup dataset and the file share over NFS. Home folders are shared two ways between the two workstations by Syncthing, so each is a full place to work from.

![Four layers of backup: snapshots on both pools and both workstations, databases and service data landing nightly on the backup pool, second copies of the workstations' home folders and of Google Drive, and an encrypted copy of all of it in Google Cloud Storage every morning](docs/diagrams/four-layers-of-backup.drawio.svg)

| Layer | Mechanism | Cadence |
|---|---|---|
| 1. Snapshots | sanoid on the backup datasets and the file share, with per-dataset retention; snapper on each workstation's btrfs home | Daily, weekly and monthly per dataset; hourly on the workstations |
| 2. App state | `pg_dumpall` per Postgres container and the ERP's own backup, plus rsync of service data, over NFS to the backup pool | Nightly |
| 3. Second copies | Home folders mirrored between the two workstations by Syncthing; Google Drive replicated by rclone onto the backup pool | Continuous; monthly |
| 4. Off-site | restic, encrypted, to Google Cloud Storage Nearline: the backup datasets, the file share, and the shared home folders read from a read-only snapshot | Daily |

There are no VM images to back up any more. Restores are rehearsed from a written drill.

---

## Repository structure

```
bezaforge-infrastructure/
├── ansible/
│   ├── site.yml        # every machine, one play per inventory group
│   ├── update.yml      # the update pass: OS packages, site.yml, resolvers, health
│   ├── health.yml      # read-only verification
│   ├── inventory/      # hosts, group and host variables, ansible-vault secrets
│   └── roles/          # about seventy roles
├── scripts/            # fleet update, deploy-drift check, DNS parity check, dashboard export
├── docs/               # architecture notes, hardware, runbooks, the diagrams above
└── .github/workflows/  # CI and Renovate
```

---

## Technologies

`Ansible` `Docker` `Docker Compose` `Traefik v3` `Prometheus` `Grafana` `Loki` `Promtail` `Uptime Kuma` `AdGuard Home` `dnsmasq` `Gitea` `OpenProject` `NetBox` `LangFuse` `Lemonade` `llama.cpp` `ComfyUI` `Sunshine` `ERPNext` `ZFS` `btrfs` `sanoid` `snapper` `restic` `rclone` `Syncthing` `Google Cloud Storage` `Samba` `NFS` `WireGuard` `Cloudflare` `Let's Encrypt` `TP-Link Omada SDN` `Renovate` `GitHub Actions` `Debian` `Arch Linux` `Bash` `Python` `Jinja2`

---

## Related projects

- [ansible-arch](https://github.com/thejollydev/ansible-arch), archived: the Arch workstation playbook, which moved into this repository's `ansible/` in November 2026. `docs/laptop.md` describes it.
