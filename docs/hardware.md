# Hardware Inventory

> Models and specifications only, verified against the live hardware (the tower on 2026-10-24, and its drives, memory and operating system again on 2026-12-08). Addresses, host names, interface names, port assignments and storage names are deployment detail and are kept out of this public repository.

## Storage and GPU workstation

The tower. It was a Proxmox VE hypervisor until 2026-12-05, when it was reinstalled as bare-metal Arch Linux with the same hardware and the storage pools imported as they were.

| Component | Spec |
|-----------|------|
| Case | SAMA V60 mid-tower ATX, curved tempered-glass panel, 7× 120 mm ARGB fans |
| Power supply | EVGA SuperNOVA 750 G2 (220-G2-0750-XR) — 750 W, 80 PLUS Gold, fully modular |
| Motherboard | MSI MAG X570 TOMAHAWK WIFI (MS-7C84) — 6× SATA 6Gb/s + 2× M.2 Key-M |
| CPU | AMD Ryzen 7 5800X (8-core / 16-thread, 3.8GHz base / 4.7GHz boost) |
| RAM | 48GB DDR4, two mismatched Corsair Vengeance RGB Pro kits: 2× 8GB `CMW16GX4M2C3000C15` (3000 kit) + 2× 16GB `CMW32GX4M2D3600C18` (3600 kit). **All four run at 2133 MT/s** |
| GPU | XFX Speedster MERC 310 RX 7900 XT (`RX-79TMERCUR`, **20GB** GDDR6, Navi 31 / gfx1100) in PCI_E1, linked at PCIe 4.0 x16 — used directly by the desktop, local inference and game streaming |
| SATA SSD | Crucial MX500 250GB (`CT250MX500SSD1`), the boot drive while the machine ran Proxmox; a second Steam library since (`roles/disks`) |
| NVMe | M2_1: WD_BLACK SN850X 1TB (the operating system and home, btrfs, and the main Steam library in a subvolume of its own; CPU lanes) · M2_2: WD_BLACK SN770 500GB (the AI models; chipset lanes; a VM disk store under Proxmox) |
| HDD | 2× WD Red Plus 4TB (`WD40EFPX`) striped as one ZFS pool for the originals (the file share and the working copy of Google Drive) + Seagate FireCuda 2TB SSHD (`ST2000DX002`) as a single-disk ZFS pool for the copies (backups and the monthly Drive replica). Losing either Red loses the first pool, which is why everything on it has a copy elsewhere |
| Network | Realtek RTL8125 **2.5GbE** onboard, linked at 1 Gbps because the gateway port it uses is gigabit; one untagged address on the management network. Onboard Intel Wi-Fi 6 AX200, unused |
| OS | Arch Linux, on Arch's current kernel (`linux`), with `linux-lts` in the GRUB menu as the fallback; ZFS is installed for both |
| Role | Storage (the pools, Samba, NFS, snapshots and the off-site backup), local inference and game streaming on the GPU, and a desktop that is worked at. Off-rack tower. |

**PCIe slot layout** (MSI manual, with a Ryzen 3000 or 5000 CPU):

| Slot | Lanes | From | In it |
|------|-------|------|-------|
| PCI_E1 | PCIe 4.0 x16 | CPU | RX 7900 XT |
| PCI_E2 | PCIe 3.0 x1 | chipset | empty |
| PCI_E3 | PCIe 4.0 x4 (x16 physical) | chipset | empty |
| PCI_E4 | PCIe 3.0 x1 | chipset | empty |
| M2_1 | PCIe 4.0 x4 | CPU | SN850X |
| M2_2 | PCIe 4.0 x4 or M.2 SATA | chipset | SN770 |

**SATA:** six SATA 6Gb/s connectors from the X570 chipset, with no M.2 sharing or disable rule; four are in use (the SATA SSD and three data drives), so two are free. Identify drives by serial: the kernel's `ataN` numbering changes from boot to boot.

**Known limits:**

- XFX asks for at least an 800 W supply for this card; the PSU is 750 W.
- The memory runs at the JEDEC default of 2133 MT/s, which usually means A-XMP is off in the BIOS. Mismatched kits should not be expected to run faster than 3000.

## Service host (bare-metal Docker)

| Component | Spec |
|-----------|------|
| Model | BOSGAME P2 Pro |
| CPU | Intel i9-12900H (14-core, 20-thread) |
| RAM | 32GB DDR5 |
| Storage | 1TB PCIe 4.0 NVMe (Kingston) |
| Network | Two Intel I226-V 2.5GbE ports, **one active** — the management VLAN untagged and the production VLAN on a tagged sub-interface. The second port is spare and down |
| OS | Debian 13 Trixie |
| Role | Docker host — all production services |

## Edge node

| Component | Spec |
|-----------|------|
| Model | Lenovo ThinkCentre M920Q |
| CPU | Intel i5-8500T |
| RAM | 16GB DDR4 |
| Storage | 256GB NVMe: EFI, ext4 root, swap |
| OS | Debian 13 Trixie, installed 2026-12-03 over the network (`scripts/netboot-debian.sh`) |
| Role | #1966: the fleet's secondary DNS resolver, the watch that reports the service host going down, and the relay for root's mail. All three moved here from the tower before it became a workstation |
| Firmware | BIOS M1UKT77A. After Power Loss: Power On. Wake on LAN: Automatic. Both readable and settable from Linux through `think-lmi` (`/sys/class/firmware-attributes/thinklmi`); no BIOS password |
| AMT | **Present, not provisioned.** Intel(R) Manageability Control in the BIOS, and an AMT serial-over-LAN device. Setting it up is a separate decision |
| History | Hosted an agent team on bare metal until 2026-10-21, and before that was planned as a Kubernetes worker that was never used |

## Desktop

| Component | Spec |
|-----------|------|
| Model | Lenovo ThinkCentre M920Q (2nd unit) |
| CPU | Intel i5-8500T |
| RAM | 16GB DDR4 |
| OS | Windows 11 |
| Role | Occasional desktop, not racked; cabled to the gateway through the rack's patch panel |

## Networking Equipment

| Device | Model | Role |
|--------|-------|------|
| Router | TP-Link ER7412-M2 | Multi-WAN Omada gateway — 10× RJ45 (2 at 2.5G) + 2× SFP + USB. The only wired L2/L3 device; there is no switch |
| Controller | TP-Link OC220 | Omada hardware SDN controller |
| Access Point | TP-Link EAP723 | WiFi 7 (802.11be, BE5000), 2.5GbE, PoE-powered through a POE260S injector |
| Patch panel | 24-port keystone, 1U | Passive; hosts cable through it to the router |

## Rack & Power

| Item | Spec |
|------|------|
| Cabinet | VEVOR 15U wall-mount (18" internal depth) — free-standing |
| UPS | Tripp Lite SMART1500LCD (1500 VA / 900 W), 2U, eight battery-backed outlets. Carries everything in the rack and nothing outside it |
| Tower power | Its own surge protector, **not battery-backed**, to keep the GPU tower's 400–500 W load off the UPS |
| Growth headroom | 9U free in the rack; 2 of 6 SATA connectors free on the tower; PCI_E2, PCI_E3 and PCI_E4 empty |
