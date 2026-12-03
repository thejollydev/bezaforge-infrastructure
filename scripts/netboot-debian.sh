#!/usr/bin/env bash
#
# netboot-debian.sh — install Debian 13 on a bare machine over the network,
# unattended, from forge-hypervisor (#1966).
#
# WHY THIS EXISTS
# ---------------
# forge-edge (the M920Q) sits in the rack with no monitor or keyboard, and
# its firmware already tries a UEFI network boot when its disk is empty.
# This answers that request and nothing else: a proxy-DHCP and TFTP
# dnsmasq that leaves the gateway handing out addresses, serves Debian's
# signed netboot loader to one MAC address, and carries an answer file
# inside the installer's initrd. It stops itself once the installer has
# been sent, so the machine boots its own disk after the install reboots
# it, and nothing is left running.
#
# RUN IT
# ------
# On forge-hypervisor, as root, with the target's port on the management
# network:
#
#   ./netboot-debian.sh --mac e8:6a:64:c5:f5:21 --ip 10.10.10.30 \
#       --hostname forge-edge --disk /dev/nvme0n1 --ssh-key /root/admin.pub
#
# It asks for the admin account's name and password. The password goes
# straight into `openssl passwd -6`; only its hash reaches the answer file,
# which is deleted on exit.
#
# Then power the machine on, or reboot it, so it asks for a boot file again.
# The install runs on its own, about ten minutes, and the machine reboots
# into Debian at --ip with SSH open to the given key.
#
# The answer file matches docs/runbooks/forge-edge.md part 2: static
# address, no root password (so the admin account gets sudo), the whole
# disk in one partition, SSH server and standard utilities only, and the
# installer's dns- lines taken out of /etc/network/interfaces.

set -euo pipefail

MAC="" IP="" HOSTNAME_="" DISK="" SSH_KEY=""
DOMAIN=bezaforge.dev
NETMASK=255.255.255.0
GATEWAY=10.10.10.1
NAMESERVERS="10.10.20.20 10.10.10.10"
TIMEZONE=America/Detroit
SERVER=10.10.10.10
IFACE=vmbr0
WAIT_MINUTES=60
RELEASE=trixie

usage() { sed -n '/^# RUN IT/,/^# It asks/p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mac) MAC=${2,,}; shift 2 ;;
    --ip) IP=$2; shift 2 ;;
    --hostname) HOSTNAME_=$2; shift 2 ;;
    --disk) DISK=$2; shift 2 ;;
    --ssh-key) SSH_KEY=$2; shift 2 ;;
    --server) SERVER=$2; shift 2 ;;
    --interface) IFACE=$2; shift 2 ;;
    *) usage ;;
  esac
done
[[ -n $MAC && -n $IP && -n $HOSTNAME_ && -n $DISK && -n $SSH_KEY ]] || usage
[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
[[ -s $SSH_KEY ]] || { echo "no public key at $SSH_KEY" >&2; exit 1; }
grep -q '^ssh-' "$SSH_KEY" || { echo "$SSH_KEY is not an SSH public key" >&2; exit 1; }
command -v dnsmasq >/dev/null || { echo "dnsmasq is not installed" >&2; exit 1; }
for port in 67 69 4011; do
  if ss -Hlun "sport = :$port" | grep -q .; then
    echo "UDP port $port is already in use; stop that first" >&2; exit 1
  fi
done

read -rp "Admin account name: " ADMIN
[[ $ADMIN =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo "not a valid account name" >&2; exit 1; }
echo "Admin account password (typed twice, not shown):"
HASH=$(openssl passwd -6)
[[ $HASH == '$6$'* ]] || { echo "no password hash" >&2; exit 1; }

WORK=$(mktemp -d /root/netboot.XXXXXX)
DNSMASQ_PID=""
cleanup() {
  [[ -n $DNSMASQ_PID ]] && kill "$DNSMASQ_PID" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

# --- the installer -------------------------------------------------------
BASE=https://deb.debian.org/debian/dists/$RELEASE/main/installer-amd64/current/images
echo "Fetching the Debian $RELEASE netboot installer"
curl -fsSL "$BASE/SHA256SUMS" -o "$WORK/SHA256SUMS"
curl -fsSL "$BASE/netboot/netboot.tar.gz" -o "$WORK/netboot.tar.gz"
want=$(awk '$2 == "./netboot/netboot.tar.gz" {print $1}' "$WORK/SHA256SUMS")
got=$(sha256sum "$WORK/netboot.tar.gz" | cut -d' ' -f1)
[[ -n $want && $want == "$got" ]] || { echo "netboot.tar.gz checksum mismatch" >&2; exit 1; }
mkdir "$WORK/tftp"
tar -xzf "$WORK/netboot.tar.gz" -C "$WORK/tftp"
D=debian-installer/amd64

# Loaded from a proxy-DHCP offer, GRUB may not know where it came from, so
# every path names the server. No menu, no wait.
cat >"$WORK/tftp/$D/grub/grub.cfg" <<EOF
set timeout=0
set default=0
menuentry "Install Debian $RELEASE on $HOSTNAME_, unattended" {
  linux (tftp,$SERVER)/$D/linux priority=critical ---
  initrd (tftp,$SERVER)/$D/initrd.gz
}
EOF

# --- the answer file, inside the initrd ----------------------------------
mkdir "$WORK/extra"
install -m 0644 "$SSH_KEY" "$WORK/extra/authorized_keys"
cat >"$WORK/extra/preseed.cfg" <<EOF
d-i debian-installer/locale string en_US.UTF-8
d-i keyboard-configuration/xkb-keymap select us

d-i netcfg/choose_interface select auto
d-i netcfg/disable_autoconfig boolean true
d-i netcfg/get_ipaddress string $IP
d-i netcfg/get_netmask string $NETMASK
d-i netcfg/get_gateway string $GATEWAY
d-i netcfg/get_nameservers string $NAMESERVERS
d-i netcfg/confirm_static boolean true
d-i netcfg/get_hostname string $HOSTNAME_
d-i netcfg/get_domain string $DOMAIN
d-i netcfg/hostname string $HOSTNAME_
d-i hw-detect/load_firmware boolean true

d-i mirror/country string manual
d-i mirror/http/hostname string deb.debian.org
d-i mirror/http/directory string /debian
d-i mirror/http/proxy string

d-i passwd/root-login boolean false
d-i passwd/user-fullname string $ADMIN
d-i passwd/username string $ADMIN
d-i passwd/user-password-crypted password $HASH

d-i clock-setup/utc boolean true
d-i time/zone string $TIMEZONE
d-i clock-setup/ntp boolean true

d-i partman-auto/disk string $DISK
d-i partman-auto/method string regular
d-i partman-auto/choose_recipe select atomic
d-i partman-lvm/device_remove_lvm boolean true
d-i partman-md/device_remove_md boolean true
d-i partman-partitioning/confirm_write_new_label boolean true
d-i partman/choose_partition select finish
d-i partman/confirm boolean true
d-i partman/confirm_nooverwrite boolean true

d-i apt-setup/non-free-firmware boolean true
tasksel tasksel/first multiselect standard, ssh-server
popularity-contest popularity-contest/participate boolean false
d-i grub-installer/only_debian boolean true
d-i grub-installer/bootdev string default

d-i preseed/late_command string \\
  in-target sed -i '/^\\s*dns-\\(nameservers\\|search\\)/d' /etc/network/interfaces; \\
  mkdir -p /target/home/$ADMIN/.ssh; \\
  cp /authorized_keys /target/home/$ADMIN/.ssh/authorized_keys; \\
  in-target chown -R $ADMIN:$ADMIN /home/$ADMIN/.ssh; \\
  in-target chmod 700 /home/$ADMIN/.ssh; \\
  in-target chmod 600 /home/$ADMIN/.ssh/authorized_keys

d-i finish-install/reboot_in_progress note
EOF
# A second gzip'd cpio appended to the first is read as one initrd.
(cd "$WORK/extra" && printf 'preseed.cfg\nauthorized_keys\n' | cpio -o -H newc --quiet | gzip -9) \
  >>"$WORK/tftp/$D/initrd.gz"

# --- the boot server -----------------------------------------------------
# user=root: the files are under /root, kept from other users because the
# answer file holds the password hash. port=0: no DNS, so the resident dnsmasq on :53 is untouched. Proxy mode:
# the gateway still gives the address; this only names the boot file. Every
# MAC but the target's is ignored.
cat >"$WORK/dnsmasq.conf" <<EOF
port=0
interface=$IFACE
bind-interfaces
dhcp-range=$SERVER,proxy
dhcp-mac=set:target,$MAC
dhcp-ignore=tag:!target
pxe-service=tag:target,X86-64_EFI,"Debian installer",$D/bootnetx64.efi
pxe-service=tag:target,BC_EFI,"Debian installer",$D/bootnetx64.efi
enable-tftp
tftp-root=$WORK/tftp
user=root
log-dhcp
log-facility=$WORK/dnsmasq.log
pid-file=$WORK/dnsmasq.pid
EOF
touch "$WORK/dnsmasq.log"

dnsmasq --conf-file="$WORK/dnsmasq.conf" --keep-in-foreground &
DNSMASQ_PID=$!
sleep 1
kill -0 "$DNSMASQ_PID" 2>/dev/null || { cat "$WORK/dnsmasq.log" >&2; exit 1; }

echo
echo "Boot server up for $MAC. Power on or reboot $HOSTNAME_ now."
echo "Waiting up to $WAIT_MINUTES minutes for it to take the installer."
deadline=$(( $(date +%s) + WAIT_MINUTES * 60 ))
seen_dhcp=false
while (( $(date +%s) < deadline )); do
  if ! $seen_dhcp && grep -qi "$MAC" "$WORK/dnsmasq.log"; then
    echo "  $HOSTNAME_ asked for a boot file"; seen_dhcp=true
  fi
  if grep -q "sent .*$D/initrd.gz" "$WORK/dnsmasq.log"; then
    echo "  installer sent; stopping the boot server"
    kill "$DNSMASQ_PID"; wait "$DNSMASQ_PID" 2>/dev/null || true; DNSMASQ_PID=""
    echo
    echo "Installing. When $IP answers on port 22 (about ten minutes):"
    echo "  ssh $ADMIN@$IP"
    exit 0
  fi
  sleep 3
done
echo "Timed out. The boot server's log:" >&2
tail -40 "$WORK/dnsmasq.log" >&2
exit 1
