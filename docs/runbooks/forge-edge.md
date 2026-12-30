# forge-edge: install the M920Q and move the edge services onto it

Step 3 of the tower plan, #1966. The idle M920Q becomes **forge-edge**,
`10.10.10.30` on the management network, and takes over three services from
forge-hypervisor, so none of them depends on the machine that becomes a
gaming workstation:

| Service | What it does |
|---|---|
| `dnsmasq` | the fleet's secondary resolver, used whenever AdGuard on forge-ops is down (#638) |
| `host-watch` | posts to Discord when forge-ops stops answering (#1398) |
| `mail-relay` | sends root's mail through an authenticated relay (#1620) |

The pull request that moves them (branch `forge-edge`) lands **in part 4, not
before**. Landed early, a fleet update would point every host's fallback
resolver at an address nothing answers on.

Commands run from the repository on the laptop unless they say otherwise.
`<admin>` is the admin account (`bezaforge_admin_user`).

## Before you start

- A USB stick with the **Debian 13 netinst** image, written with
  `sudo dd if=debian-13.*-amd64-netinst.iso of=/dev/sdX bs=4M status=progress oflag=sync`
  (check `sdX` with `lsblk` first: `dd` overwrites whatever it is given).
- A monitor and keyboard on the M920Q. It is in U13, cabled to router port 4.
- **Router port 4 on the management network.** Its profile is still AI
  (VLAN 50) from forge-agents (the vault's architecture page, port map). In
  the Omada controller, set port 4's profile to the one whose untagged
  network is Management (10), as port 3's is for the hypervisor. Otherwise
  `10.10.10.30` has no route.
- The machine has no operating system: it was wiped when forge-agents was
  retired on 2026-10-21 (ADR 0018).
- The mail-relay app password. It is in forge-hypervisor's `vault.yml`, as
  `vault_mail_relay_user` and `vault_mail_relay_password`.

## 1. The BIOS

Power on and press **F1**.

- **Look for Intel AMT / vPro** (Advanced, or under Intel Manageability). If it is
  there, note it on #1966: it gives a remote console over the network. Do not
  set it up now; it is a separate decision.
- **After power loss: Power On.** The box must come back by itself after an
  outage, since it is the DNS backstop.
- Boot order: the USB stick first, for the install.

## 2. Install Debian 13

**Or over the network, with no monitor or stick.** With port 4 on
management, the blank M920Q's firmware asks for a network boot by itself.
`scripts/netboot-debian.sh`, run as root on forge-hypervisor, answers that
one MAC address and installs unattended with the answers in the table below:

```bash
scp scripts/netboot-debian.sh ~/.ssh/id_ed25519.pub root@10.10.10.10:/root/
ssh -t root@10.10.10.10 /root/netboot-debian.sh --mac e8:6a:64:c5:f5:21 \
    --ip 10.10.10.30 --hostname forge-edge --disk /dev/nvme0n1 \
    --ssh-key /root/id_ed25519.pub
```

It also takes the `dns-` lines out and installs the key, so part 3's
`ssh-copy-id` is already done.

Part 1's BIOS settings then need no keyboard either: the kernel's `think-lmi`
driver exposes them, and no BIOS password is set.

```bash
ssh <admin>@10.10.10.30
cd "/sys/class/firmware-attributes/thinklmi/attributes"
sudo cat "After Power Loss/current_value" "Wake on LAN/current_value" "Intel(R) Manageability Control/current_value"
echo "Power On" | sudo tee "After Power Loss/current_value"
```

The M920Q has AMT hardware (Intel(R) Manageability Control, and an AMT
serial-over-LAN device at `00:16.3`), not provisioned.

From the stick, the text installer (**Install**, not Graphical install).

| Screen | Answer |
|---|---|
| Network | **Configure manually**: address `10.10.10.30/24`, gateway `10.10.10.1`, name server `10.10.20.20` |
| Hostname / domain | `forge-edge` / `bezaforge.dev` |
| Root password | **leave empty**. The admin account then gets `sudo`, like the other Debian hosts |
| User | `<admin>`, and a password |
| Partitioning | Guided, use entire disk (the 256 GB NVMe), all files in one partition |
| Software | **SSH server** and **standard system utilities** only. No desktop |

Remove the stick when it reboots.

The installer writes its name server into `/etc/network/interfaces`. Take
those lines out, so the host has one DNS setup (the one Ansible gives it in
part 3), as was done on forge-ops. On the M920Q's console:

```bash
sudo sed -i '/^\s*dns-\(nameservers\|search\)/d' /etc/network/interfaces
```

## 3. Bootstrap from the laptop

```bash
ssh-copy-id <admin>@10.10.10.30
ssh <admin>@10.10.10.30 'hostname -f; ip -4 addr show | grep 10.10.10.30; sudo true && echo sudo-ok'
```

Then forge-edge's own encrypted values. `vault.yml.example` lists every one;
the mail-relay pair are the same values as forge-hypervisor's:

```bash
git switch forge-edge && git pull -q
cp ansible/inventory/host_vars/forge-edge/vault.yml.example ../bezaforge-secrets/host_vars/forge-edge/vault.yml
# edit the values, then:
ansible-vault encrypt ../bezaforge-secrets/host_vars/forge-edge/vault.yml
```

AdGuard needs forge-edge's own record first, or the parity check below
reports a mismatch on `forge-edge.bezaforge.dev`. This only adds that one
record. Then configure forge-edge itself, both from the branch:

```bash
ansible-playbook ansible/site.yml --limit forge-ops --tags adguard --ask-become-pass --ask-vault-pass
ansible-playbook ansible/site.yml --limit forge-edge --ask-become-pass --ask-vault-pass
```

Run it a second time; it should report `changed=0`. Then check that the resolver
answers, and answers the same as AdGuard:

```bash
dig +short @10.10.10.30 grafana.bezaforge.dev
dig +short @10.10.10.30 example.com
SECONDARY=10.10.10.30 scripts/dns-parity-check.sh
```

The first gives `10.10.20.20`, the second a public address, the third
`RESULT: PASS`. **Stop here if the parity check fails.**

## 4. Land and deploy

On the branch, change `docs/hardware.md`'s "Edge node (planned)" to say the
machine is installed, and record whether it has AMT. Commit and push that,
then land the `forge-edge` pull request (`git land <number>`), and point the fleet
at the new secondary and update monitoring:

```bash
git switch main && git pull -q
ansible-playbook ansible/site.yml --tags dns-client,adguard,monitoring,services --ask-become-pass --ask-vault-pass
```

The workstations are not part of a fleet run, and their resolvers are in their
encrypted values. In the laptop's (and, once it exists, forge-station's)
`vault.yml`, change `10.10.10.10` to `10.10.10.30` in
`vault_networking_dns_servers`, then:

```bash
ansible-vault edit ../bezaforge-secrets/host_vars/laptop/vault.yml
ansible-playbook ansible/site.yml --limit laptop --tags networking --ask-become-pass --ask-vault-pass
```

Then retire the old copies on forge-hypervisor. Its own lookups do not go
through its dnsmasq: on 2026-11-30 its `/etc/resolv.conf` read
`nameserver 1.1.1.1`, so stopping dnsmasq leaves it resolving. Check that
first; if the file points at `127.0.0.1` or `10.10.10.10` instead, point it at
`10.10.20.20` and `10.10.10.30` before going on.

```bash
ssh root@10.10.10.10
cat /etc/resolv.conf
systemctl disable --now dnsmasq.service bezaforge-host-watch.timer bezaforge-dns-parity-check.timer
rm -f /var/lib/prometheus/node-exporter/bezaforge_dns_parity.prom
rm -f /etc/bezaforge/deployed/dnsmasq /etc/bezaforge/deployed/host-watch /etc/bezaforge/deployed/mail-relay
getent hosts deb.debian.org && echo resolves
```

- The parity check goes because it compared AdGuard with the dnsmasq just
  stopped; forge-edge runs its own now. Left running, it reports an error and
  "DNS Resolvers Disagree" fires.
- The deploy stamps go because those roles no longer deploy to this host, so
  the stamps would raise a Deploy Drift alert.
- forge-hypervisor's mail relay stays running until the wipe. It is what
  sends its ZFS and backup mail.

## 5. Point Omada at forge-edge

In the Omada controller:

- For **every** network that hands out DNS by DHCP, change the secondary DNS
  server from `10.10.10.10` to `10.10.10.30`. Clients pick it up when they
  renew their lease.
- In the gateway ACL, change the rule **"Bunker to secondary DNS"** to
  `10.10.10.30`. Without it, the Home Wi-Fi network has no fallback. It must
  stay above "Bunker VLAN Isolation".

## 6. Prove the failover

Run `docs/runbooks/dns-failover-test.md` with forge-edge as the secondary. It
is #1966's done-when: a client falls back to forge-edge when AdGuard is down.

## 7. Record it

- Comment the result on #1966 and close it.
- Tick step 3 in the tower plan.
