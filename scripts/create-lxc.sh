#!/usr/bin/env bash
# Create a Debian 8 LXC guest on a Proxmox host for the SDEFIX experiments.
#
# Usage: ./create-lxc.sh VMID [hostname] [network-options]
# The network defaults to DHCP. Set SDEFIX_BRIDGE to override vmbr0.
#
# Steps for the historical environment:
#   1. debootstrap a minimal Debian 8 (jessie) rootfs from archive.debian.org
#      (--no-check-gpg: modern debian-archive-keyring no longer ships the
#      jessie keys; the template SHA-256 is printed after construction).
#   2. pack it as a Proxmox container template.
#   3. pct create with nesting (Mininet needs netns/veth), 4 cores and 4 GiB.
#   4. load the openvswitch kernel module on the host (datapath for the
#      in-container OVS userspace 2.3.0).
# After creation, run provision-stack.sh INSIDE the container.
set -euo pipefail

VMID=${1:?Usage: create-lxc.sh VMID [hostname] [network-options]}
NAME=${2:-sdefix-lxc}
NETWORK=${3:-ip=dhcp}
BRIDGE=${SDEFIX_BRIDGE:-vmbr0}
TEMPLATE=/var/lib/vz/template/cache/debian-8-jessie-minimal_amd64.tar.gz
TEMPLATE_SHA256=${SDEFIX_TEMPLATE_SHA256:-}

command -v pct >/dev/null || { echo "run on the Proxmox host"; exit 1; }
apt-get install -y -qq debootstrap

modprobe openvswitch || true

if [ ! -f "$TEMPLATE" ]; then
  ROOTFS_DIR=$(mktemp -d)
  trap 'rm -rf "$ROOTFS_DIR" "$ROOTFS_DIR.tar.gz"' EXIT
  mkdir -p "$(dirname "$TEMPLATE")"
  debootstrap --arch=amd64 --no-check-gpg \
    --include=ca-certificates jessie "$ROOTFS_DIR" http://archive.debian.org/debian
  tar -C "$ROOTFS_DIR" -czf "$ROOTFS_DIR.tar.gz" .
  mv "$ROOTFS_DIR.tar.gz" "$TEMPLATE"
fi
if [ -n "$TEMPLATE_SHA256" ]; then
  echo "$TEMPLATE_SHA256  $TEMPLATE" | sha256sum -c -
fi
sha256sum "$TEMPLATE"

pct create "$VMID" "local:vztmpl/$(basename "$TEMPLATE")" \
  --ostype debian --hostname "$NAME" \
  --cores 4 --memory 4096 --swap 4096 \
  --rootfs local-lvm:16 \
  --net0 "name=eth0,bridge=$BRIDGE,$NETWORK" \
  --features nesting=1 \
  --description 'SDEFIX (NOMS 2016 + ISCC 2017) reimplementation. Debian 8 jessie userspace (era OS) on Proxmox host kernel. Era stack: Python 2.7, Ryu 3.26, Mininet 2.2.1, OVS userspace 2.3, MongoDB 2.6.12, sflowtool, iperf 2.' \
  --start 1

# jessie-era apt: point at the archive; the era keyring accepts the
# (now expired) signing key with --force-yes.
pct exec "$VMID" -- bash -c "
  echo 'deb http://archive.debian.org/debian jessie main' > /etc/apt/sources.list
  export LC_ALL=C
  apt-get -o Acquire::Check-Valid-Until=false update -qq
  apt-get -y --force-yes -o Acquire::Check-Valid-Until=false install \
    openvswitch-switch iperf python python-pip python-dev \
    gcc make libc6-dev tcpdump curl git unzip help2man telnet
"
echo "container $NAME (CT$VMID) ready; run scripts/provision-stack.sh inside it"
