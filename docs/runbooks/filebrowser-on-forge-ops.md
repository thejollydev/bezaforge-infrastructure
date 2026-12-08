# File Browser on forge-ops

File Browser Quantum (`https://files.bezaforge.dev`) moves off **forge-files**,
CT 104 on forge-hypervisor, into a container on **forge-ops** that reads its
three sources over NFS (#1968). Proxmox is being retired: the tower becomes
forge-station, which keeps the ZFS pools, so File Browser cannot stay in a
Proxmox container.

| Source | On the file server (10.10.10.10) | On forge-ops | In File Browser |
|---|---|---|---|
| `files`, the share | `/bezapool/files` | `/mnt/filebrowser/files`, read-write | `/srv/files` |
| `drive-replica` | `/backuppool/gdrive` | `/mnt/filebrowser/gdrive`, read-only | `/srv/gdrive-replica` |
| `projects` | `/srv/nfs/projects`, a bind mount of forge-station's `~/Projects` (#1974) | `/mnt/filebrowser/projects`, read-only | `/srv/projects` |

The file server is forge-station, at forge-hypervisor's old address, since
the cut-over on 2026-12-05 (#1969). The move ran on 2026-12-04, and CT 104 was
destroyed with Proxmox the next day. Steps 1 to 6 are kept as the record of
the move and name the machines as they were then; step 7 and "Things to know"
describe it as it runs now, and the sections above are what a rebuild needs.

How the pieces fit:

- The file server exports the three paths to forge-ops' two addresses only
  (`nfs_server_exports` in its host_vars, `roles/nfs-server`). The share is
  the one read-write export, and it squashes every user from forge-ops to the
  share's owner, `bezashare` (1500:1500). The other two are read-only.
- forge-ops mounts them from `nfs_mounts` (`roles/common`). Docker is
  ordered after them at boot but does not require them (`roles/docker`'s
  drop-in), so with the file server off the rest of forge-ops still starts.
  Each mount gives up after 30 seconds, and `roles/common`'s `nfs-remount`
  timer tries again every five minutes, restarting File Browser once its
  sources are back. The server and paths are the `filebrowser_nfs_*`
  values in `host_vars/forge-ops/vars.yml`.
- `roles/filebrowser` runs the `filebrowser` compose project in
  `/opt/bezaforge/filebrowser`, as 1500:1500, behind Traefik by its labels.
  No port is published, so the old nftables rule has no successor. Its entry
  point (`require-nfs.sh`) refuses to start File Browser unless all three
  sources are NFS mounts, so a missing mount never shows as an empty folder.
- The phone's login is set as before, from the vault, through the File
  Browser CLI in a one-off container from the same compose service, only
  when its password changes.

**The live Google Drive folder is not in File Browser any more**, and since
2026-12-07 it is not in the share either: the rclone mount that put it there
was retired (`docs/runbooks/drive-folder-on-forge-station.md`). The
`drive-replica` source is the Drive copy File Browser shows.

Commands run from the repository on the laptop unless they say otherwise.
`<admin>` is the admin account (`bezaforge_admin_user`).

## Before you start

- **The two passwords in forge-ops' vault.** Read them from the old vault, then
  type the same two into the script, which writes them into forge-ops':

  ```bash
  ansible-vault view ansible/inventory/host_vars/forge-files/vault.yml
  ```

  The command is in the docstring of `scripts/filebrowser-vault-setup.py`
  (it uses `ansible-vault edit` on `host_vars/forge-ops/vault.yml`). The
  owner's password must not contain a single quote; if it does, choose a new
  one now.
- **Room for the cache.** File Browser wants 20 GB free under its cache, and
  the role stops below that:

  ```bash
  ssh <admin>@10.10.20.20 df -h /opt/bezaforge
  ```

## 1. Export the sources from forge-hypervisor

```bash
ansible-playbook ansible/site.yml --limit forge-hypervisor --tags nfs-server --ask-vault-pass
ssh root@10.10.10.10 'cat /etc/exports.d/bezaforge.exports; exportfs -v | grep -A1 -E "^/(bezapool/files|backuppool/gdrive|bezapool/projects)"'
```

Each of the three paths is listed for `10.10.20.20` and `10.10.10.20`, the
share with `all_squash,anonuid=1500,anongid=1500` and the other two `ro`. The
backup export in `/etc/exports` is untouched.

## 2. Stop the old one and bring its database across

The database holds the logins, the owner's write access on `files`, and any
share links. The container paths are the same on forge-ops, so it carries
over as it is. `files.bezaforge.dev` is down from here until step 3 is done.

```bash
ssh root@10.10.20.60 'systemctl disable --now filebrowser && ls -la /var/lib/filebrowser/data'
scp -r root@10.10.20.60:/var/lib/filebrowser/data /tmp/filebrowser-data
scp -r /tmp/filebrowser-data <admin>@10.10.20.20:/tmp/
ssh -t <admin>@10.10.20.20 'sudo install -d -m 0755 -o <admin> -g <admin> /opt/bezaforge/filebrowser \
  && sudo install -d -m 0750 -o 1500 -g 1500 /opt/bezaforge/filebrowser/data \
  && sudo cp -a /tmp/filebrowser-data/. /opt/bezaforge/filebrowser/data/ \
  && sudo chown -R 1500:1500 /opt/bezaforge/filebrowser/data \
  && rm -rf /tmp/filebrowser-data && sudo ls -la /opt/bezaforge/filebrowser/data'
rm -rf /tmp/filebrowser-data
```

The listing shows `filebrowser.sqlite` and `.phone-password.sha256`, owned by
1500. With the hash file there, the role leaves the phone's login alone unless
its password changed.

If you skip this step, File Browser starts with a new database: the role
creates both logins, and you give the owner's login write access once by hand
(Settings → User management: modify, create and delete on `files`).

## 3. Deploy forge-ops

**This restarts Docker on forge-ops if its NFS drop-in gains the three
mounts.** Every container restarts then, AdGuard and Traefik included, and for
that minute the fleet resolves through the secondary. On 2026-12-04 the
mounts and the drop-in were already in place from the pool reshape's deploy,
and Docker was not restarted.

```bash
ansible-playbook ansible/site.yml --limit forge-ops --tags common,docker,traefik,filebrowser,services,monitoring,backups --ask-become-pass --ask-vault-pass
```

In play order: `common` mounts the three sources, `docker` rewrites the
drop-in and restarts Docker, `traefik` removes the old file route
(`files.yml`), `filebrowser` starts the container and waits for its health
check, `services` updates Homepage, `monitoring` drops the forge-files scrape
job, and `backups` adds File Browser's `data/` to the nightly rsync.

Run it a second time; nothing but the deploy stamps should change.

## 4. Check it

On forge-ops:

```bash
ssh <admin>@10.10.20.20
findmnt -t nfs4 | grep filebrowser
docker ps --filter name=filebrowser --format '{{.Names}} {{.Status}}'
docker logs filebrowser 2>&1 | tail -20
docker exec filebrowser ffmpeg -version | head -1
docker exec filebrowser touch /srv/gdrive-replica/x
docker exec filebrowser touch /srv/projects/x
```

- `findmnt` shows the three, `vers=4.1`, `files` read-write and the other two
  read-only.
- The container is `(healthy)`, and its log shows the three sources indexing.
- `ffmpeg` answers with a version.
- Both `touch` commands fail with "Read-only file system".

Then that the mount check refuses a source that is not NFS. This runs the
entry point alone in a throwaway container from the running container's
image, with `/tmp` as the share:

```bash
docker run --rm --entrypoint /bin/sh -v /opt/bezaforge/filebrowser/require-nfs.sh:/r.sh:ro -v /tmp:/srv/files "$(docker inspect --format '{{.Image}}' filebrowser)" /r.sh
```

It prints `require-nfs: /srv/files is ext4, not NFS ...` (or the type of
`/tmp`'s filesystem) and exits 1.

In a browser, at `https://files.bezaforge.dev`:

- **All three sources.** Signed in as the owner, `files`, `drive-replica` and
  `projects` all list their folders, and `files` has no `GoogleDrive`.
- **The owner can write, as the share's owner.** Upload a small file to
  `files`, for example `filebrowser-test.txt`, then on the hypervisor:

  ```bash
  ssh root@10.10.10.10 stat -c '%u:%g %U:%G' /bezapool/files/filebrowser-test.txt
  ```

  It prints `1500:1500 bezashare:bezashare`. Delete the file in File Browser.
- **The phone's login cannot write.** Signed in as `phone`, files open and
  download, and upload, rename and delete are refused.
- **Previews.** A photo shows a thumbnail, and a video shows a frame and plays.

And the fleet's view of it:

```bash
ansible-playbook ansible/health.yml --limit forge-ops --ask-become-pass --ask-vault-pass
```

- `health.yml` passes, with the three mounts among its checks.
- In Prometheus, `probe_success{instance="https://files.bezaforge.dev"}` is 1.
- The next morning, `/backuppool/forge-ops-backup/filebrowser/data/data/filebrowser.sqlite`
  exists on the hypervisor.

**If something is wrong** and it cannot be fixed on the spot, go back to CT 104:

```bash
ssh <admin>@10.10.20.20 'docker compose --project-directory /opt/bezaforge/filebrowser down'
ssh root@10.10.20.60 'systemctl enable --now filebrowser'
git switch main
ansible-playbook ansible/site.yml --limit forge-ops --tags traefik --ask-become-pass --ask-vault-pass
```

`main` still has the `files.yml` route to CT 104, so this puts it back. The
NFS mounts can stay until the next try.

## 5. Land it

Commit the two passwords in forge-ops' vault, and remove forge-files' vault,
whose passwords they are, on a branch:

```bash
git rm ansible/inventory/host_vars/forge-files/vault.yml
git commit -m "Remove forge-files' vault; its passwords are forge-ops' now"
```

Push, open the pull request, and land it with `git land`.

## 6. Retire CT 104

After a few days of File Browser working from forge-ops. Nothing here can be
undone, apart from restoring CT 104 from a Proxmox backup.

1. **Proxmox's backup job.** In the web UI, Datacenter → Backup: if a job
   names CT 104 by ID, take it out. Optionally, keep a last backup first:
   `ssh root@10.10.10.10 vzdump 104 --mode stop`.
2. **Destroy the container and its template.**

   ```bash
   cd terraform && terraform plan
   ```

   Expect exactly two to destroy: `proxmox_virtual_environment_container.forge_files`
   and `proxmox_download_file.debian_13_lxc`. Anything else, stop. Then
   `terraform apply`. If it refuses because the container is running,
   `ssh root@10.10.10.10 pct stop 104` and apply again.
3. **The hypervisor's leftovers from `roles/forge-files-host`**: the ID
   mapping allowance, and the role's deploy stamp, which would otherwise
   report a role that is no longer in git.

   ```bash
   ssh root@10.10.10.10 "sed -i '/^root:1500:1\$/d' /etc/subuid /etc/subgid && rm -f /etc/bezaforge/deployed/forge-files-host && grep -c 1500 /etc/subuid /etc/subgid"
   ```

   Both counts are 0.
4. **The DNS record** `forge-files.bezaforge.dev`. See what AdGuard would
   prune before letting it:

   ```bash
   ansible-playbook ansible/site.yml --limit forge-ops --tags adguard --ask-become-pass --ask-vault-pass
   ```

   If the warning lists `forge-files.bezaforge.dev=10.10.20.60` and nothing
   you want kept, run it again with `-e adguard_rewrites_prune=true`. Then
   `--tags dnsmasq` on the host that runs dnsmasq (forge-hypervisor today,
   forge-edge once it has taken over).
5. **By hand elsewhere.** In Uptime Kuma, delete any monitor for forge-files
   or `10.10.20.60` (the `files.bezaforge.dev` one stays). In NetBox, free
   `10.10.20.60`. On the laptop, `ssh-keygen -R 10.10.20.60`.

## 7. Cut over to forge-station (#1969)

Nothing changes on forge-ops. forge-station takes forge-hypervisor's address,
10.10.10.10, and serves the same paths, which its `nfs_server_exports`
already list, so its storage play exports them and the three mounts point at
it as they are (`docs/runbooks/forge-station-cut-over.md`).

While the file server is down, File Browser's pages hang (the mounts are
hard). The cut-over runbook stops File Browser before it exports the pools
and starts it again afterwards. If a mount reports "Stale file handle" when
the server is back, unmount it lazily (`sudo umount -l`) and let
`roles/common`'s remount timer mount it again; the timer restarts File
Browser once its sources are back.

Then check it as in step 4, with the write check on forge-station:
`stat -c '%u:%g' /bezapool/files/filebrowser-test.txt` gives `1500:1500`.

## Things to know

- **forge-ops' Docker does not wait for the file server.** The drop-in orders
  docker.service after every NFS mount but only wants them (`Wants=`, not
  `Requires=`), so with the file server down forge-ops still starts Docker,
  AdGuard included, once each mount has given up after 30 seconds. File
  Browser then refuses to start (`require-nfs.sh`) until the remount timer
  brings its sources back.
- **The mounts are hard.** While the file server is down, File Browser's
  pages hang rather than fail, and they come back with it.
- **A password.** Set only that variable with the vault script, then
  `--tags filebrowser` on forge-ops. The owner's is reapplied on every
  container start; the phone's when its hash in `data/.phone-password.sha256`
  no longer matches, which stops File Browser for a few seconds.
- **The version.** The image line in
  `ansible/roles/filebrowser/templates/docker-compose.yml.j2`, which Renovate
  bumps.
- **The admin login is locked out.** Its password is reapplied from the vault
  on every start: `docker restart filebrowser` on forge-ops.
