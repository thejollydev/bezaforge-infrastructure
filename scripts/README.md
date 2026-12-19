# Scripts

Ad-hoc automation scripts for BezaForge infrastructure management.

> **Status:** Mostly superseded by Ansible roles. This directory is intentionally lean — anything reusable lives in `ansible/roles/` as a proper role instead.

## Current state

| Script | What it is | Deployed by |
|---|---|---|
| `ansible-keyring`, with `vault-pass` and `become-pass` | Prints Ansible's vault or become password from the desktop keyring, so a run from the repository root asks for neither; `ansible.cfg` names the two wrappers. Not in the keyring, it asks on the terminal. The owner stores each once with `secret-tool store` (the script's header has the two commands) | not deployed — Ansible runs it on the workstation |
| `dns-parity-check.sh` | Asserts AdGuard and dnsmasq answer internal names identically (#638/#649) | `roles/dnsmasq` copies it verbatim to forge-edge |
| `deploy-drift-check.py` | Reports roles merged to `main` but never deployed (#671) | `roles/monitoring` copies it verbatim to forge-ops |
| `check-alert-rules.py` | Validates the Grafana alert provisioning file — it is excluded from both linters, so this is its only check (#671) | not deployed — runs in CI and by hand |
| `grafana-export-dashboards.sh` | Captures every live Grafana dashboard into the repo; remaps the reserved `General` folder that broke provisioning for 3 months (#659) | not deployed — run by hand before touching dashboards |
| `fleet-update.sh` | The one weekly command: pulls `main`, then runs `ansible/update.yml` — OS packages, `site.yml`, resolvers, health (#1378). A script because the pull has to happen before Ansible reads the playbook it is about to run | not deployed — run by hand from the workstation |
| `openproject/` | One-off OpenProject provisioning + structuring batches (2026-07 migration) | not deployed — run by hand from the workstation |
| `umami-vault-setup.py` | Generates Umami's three secrets and copies the tunnel's credentials into forge-ops's encrypted vars, run as the editor of `ansible-vault edit` so no value is typed or shown. A script because it runs once, on the workstation, before the role can deploy | not deployed — run by hand from the workstation |
| `external-probes-vault-setup.py` | Writes the list of addresses outside the fleet that Prometheus probes into forge-ops's encrypted vars, run as the editor of `ansible-vault edit`. A script because the repository is public and the addresses are names on the internet, so they are given on the command line and never committed. A second run replaces the list | not deployed — run by hand from the workstation |
| `adguard-allow-vault-setup.py` | Writes the names AdGuard allows for forge-ops alone into forge-ops's encrypted vars, run as the editor of `ansible-vault edit` (#2098). A script for the same reason as the probe list: the names say what forge-ops talks to on the internet, so they are given on the command line and never committed. A second run replaces the list; the `adguard` role turns each name into a rule limited to forge-ops and never removes one | not deployed — run by hand from the workstation |
| `fileshare-ro-vault-setup.py` | Writes the password of the share's read-only login, `bezashare-ro`, into forge-station's encrypted vars, run as the editor of `ansible-vault edit`. The password is chosen and typed at a hidden prompt, because it is also typed into the phone's SMB app (#49). A second run replaces it | not deployed — run by hand from the workstation |
| `filebrowser-vault-setup.py` | Writes File Browser's two login passwords, the owner's and the phone's, into forge-ops's encrypted vars, run as the editor of `ansible-vault edit`. They were forge-files' until File Browser moved to forge-ops (#1968). Both are chosen and typed at hidden prompts, because both are typed into a browser (#49). Setting only one variable changes only that password | not deployed — run by hand from the workstation |
| `models-to-disc.py` | Copies the local AI models Lemonade keeps on forge-station onto Blu-ray, as a hard copy for use offline: plans which model goes on which disc, burns one disc at a time, and reads each back against the checksums written on it (#2104, `docs/runbooks/models-to-disc.md`). A script because burning is done at the desk, a disc at a time; `roles/disc-burning` installs the tools | not deployed — run by hand on forge-station |
| `token-usage/` | Prices local Claude Code and Codex session logs at API list rates and writes a report; `to-langfuse.py` sends Codex's and Antigravity's token use to LangFuse (#1334) | not deployed — run by hand on the workstation |

Both checkers live here rather than in the role's `files/` **on purpose**: the role copies this exact file to the host, so a hand-run check and the metric behind the alert can never disagree. Two copies of a drift checker is the same bug it exists to catch.

The original "planned scripts" list (`bootstrap-service`, `backup-verify`, `cert-check`, `health-check`) was authored in early Phase 1 and has been overtaken by reality:

- **`bootstrap-service`** — Superseded by the Ansible `services/` role pattern (per-service Jinja2 compose templates + ansible-vault secrets). The procedure for adding a service is `docs/runbooks/add-traefik-routed-service.md`.
- **`backup-verify`** — Superseded by `ansible/roles/restic-gcs/` (which already exercises `restic check` weekly via systemd timer) and the four-layer backup architecture summarized in the top-level `README.md` (Backups section). Manual restore drills should be a runbook, not a script.
- **`cert-check`** — Traefik renews `*.bezaforge.dev` automatically via Cloudflare DNS-01; Uptime Kuma monitors expiry of the rendered cert. No script needed.
- **`health-check`** — Replaced by Prometheus + Uptime Kuma. Status at a glance: `https://uptime.bezaforge.dev`.

If a one-off operational script is truly needed (something that isn't an Ansible role, a Terraform module, or a runbook procedure), drop it here with a comment header explaining why it's a script and not a role.
