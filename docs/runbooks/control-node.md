# Control node: running the fleet from forge-station

Since 2026-12-07 work runs on either workstation, so playbooks run from the laptop or forge-station, whichever is in use. `roles/control-node`, applied to the `control_node` group, gives each workstation the same access to the fleet. Both are in the group: forge-station from the start, and the laptop since 2026-12-09, whose access had been set up by hand with one alias, for forge-ops. Each gets:

- Ansible, `ansible-lint` and `yamllint` from the Arch repositories, and the collections in `ansible/requirements.yml`.
- Every target's SSH host key pinned in `~/.ssh/known_hosts`. The keys are read from the targets over a connection the run already trusts, never scanned.
- The workstation's `~/.ssh/id_ed25519.pub` let in for each target's Ansible user.
- A managed `Host` block per target in `~/.ssh/config`, so `ssh forge-ops` works.

The targets are every server, the control node itself, and the other workstation when it answers during the run. A run configures the workstation it starts on locally and reaches the other one over SSH (`group_vars/workstations`): `roles/workstation-reach` tries each address in its `workstation_addresses` and uses the first that answers on port 22, and a workstation that answers on none is left out of the run instead of failing it. The laptop has three addresses (docked Ethernet, home Wi-Fi, WireGuard), so its host key is pinned at all three, and `ssh laptop` picks whichever answers.

## 1. First run, from the laptop

forge-station cannot reach the fleet before this has run, so the first run comes from the laptop, which can:

```bash
cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure && git switch main && git pull && ansible-playbook ansible/site.yml --limit forge-station --tags control-node
```

`--limit forge-station` still reaches forge-ops and forge-edge: their host keys are read and the key is added there by delegation.

## 2. The passwords, on forge-station

`ansible.cfg` reads the vault and become passwords from the desktop keyring (`scripts/ansible-keyring`). Store them once, on forge-station, in its own terminal. Each prompts with the input hidden:

```bash
secret-tool store --label='BezaForge Ansible vault password' service bezaforge-ansible secret vault
```

```bash
secret-tool store --label='BezaForge Ansible become password' service bezaforge-ansible secret become
```

## 3. The forge CLIs, on forge-station

```bash
gh auth login
```

```bash
glab auth login
```

```bash
gt auth login
```

## 4. Check it

From forge-station, each should print the host's name without asking anything:

```bash
for h in forge-ops forge-edge forge-station; do ssh -o BatchMode=yes "$h" hostname; done
```

Then a run from forge-station itself should change nothing:

```bash
cd ~/Projects/BezaCore-Labs/bezaforge-infrastructure && ansible-playbook ansible/site.yml --limit forge-station --tags control-node
```
