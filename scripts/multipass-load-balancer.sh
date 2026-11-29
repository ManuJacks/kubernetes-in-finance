#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 8 ]]; then
  echo "Usage: $0 create NAME ZONE CPUS MEMORY DISK IMAGE FRONTEND_IP" >&2
  exit 2
fi

ACTION="$1"
NAME="$2"
ZONE="$3"
CPUS="$4"
MEMORY="$5"
DISK="$6"
IMAGE="$7"
FRONTEND_IP="$8"

BRIDGE="br-api-frontend"
VIP="10.97.3.100"

if [[ "$ACTION" != "create" ]]; then
  echo "ERROR: Only the create action is supported." >&2
  exit 2
fi

if [[ ! "$NAME" =~ ^api-lb[0-9]+-[a-z0-9-]+$ ]]; then
  echo "ERROR: Invalid load balancer name: $NAME" >&2
  exit 1
fi

if [[ ! "$FRONTEND_IP" =~ ^10\.97\.3\.([0-9]{1,3})$ ]]; then
  echo "ERROR: Frontend IP must belong to 10.97.3.0/24." >&2
  exit 1
fi

LAST_OCTET=$((10#${BASH_REMATCH[1]}))

if (( LAST_OCTET < 1 || LAST_OCTET > 254 )); then
  echo "ERROR: Frontend IP cannot be a network or broadcast address." >&2
  exit 1
fi

# 10.97.3.11 and .12 belong to the two recorded load balancers. A new load
# balancer may not take them, but rebuilding a recorded one after it was lost
# (DR plan T15) must: LB_REBUILD=1 allows exactly the recorded address for
# that name, nothing else.
case "$FRONTEND_IP" in
  "$VIP")
    echo "ERROR: Frontend IP $FRONTEND_IP is the API VIP." >&2
    exit 1
    ;;
  10.97.3.11|10.97.3.12)
    case "${LB_REBUILD:-0}:$NAME:$FRONTEND_IP" in
      1:api-lb1-new:10.97.3.11|1:api-lb2-new:10.97.3.12)
        echo "Rebuilding recorded load balancer $NAME with its recorded address $FRONTEND_IP"
        ;;
      *)
        echo "ERROR: Frontend IP $FRONTEND_IP is reserved for a recorded load balancer" >&2
        echo "       (set LB_REBUILD=1 only to rebuild that exact VM)." >&2
        exit 1
        ;;
    esac
    ;;
esac

if [[ ! "$CPUS" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: CPU count must be a positive integer." >&2
  exit 1
fi

command -v multipass >/dev/null 2>&1 || {
  echo "ERROR: multipass CLI not found." >&2
  exit 1
}

if multipass info "$NAME" >/dev/null 2>&1; then
  echo "ERROR: $NAME already exists. Refusing to overwrite it." >&2
  exit 1
fi

if ! multipass zones | awk 'NR > 1 {print $1}' | grep -Fxq "$ZONE"; then
  echo "ERROR: Multipass zone $ZONE is unavailable." >&2
  exit 1
fi

if ! multipass networks | awk 'NR > 1 {print $1}' | grep -Fxq "$BRIDGE"; then
  echo "ERROR: Frontend bridge $BRIDGE is unavailable." >&2
  exit 1
fi

# Refuse frontend addresses already reported by another Multipass VM.
if multipass list --format json | python3 -c '
import json
import sys

requested = sys.argv[1]
data = json.load(sys.stdin)

for vm in data.get("list", []):
    if requested in vm.get("ipv4", []):
        name = vm.get("name", "unknown")
        print(f"ERROR: {requested} is already assigned to VM {name}", file=sys.stderr)
        sys.exit(1)
' "$FRONTEND_IP"; then
  :
else
  echo "ERROR: Frontend IP collision check failed or address is already assigned." >&2
  exit 1
fi

echo "Creating $NAME in $ZONE"
echo "Management interface: DHCP"
echo "Frontend bridge: $BRIDGE"
echo "Frontend address: $FRONTEND_IP/24"

# Same SSH key as the Kubernetes nodes (multipass-node.sh), so Ansible can
# configure the VM. Without it a rebuilt load balancer is unreachable for
# 02-load-balancers.yml (DR plan T16).
SSH_PUBLIC_KEY_PATH="${K8S_FINANCE_SSH_PUBLIC_KEY:-$HOME/.ssh/id_ed25519_k8s_finance_ansible.pub}"
if [[ ! -r "$SSH_PUBLIC_KEY_PATH" ]]; then
  echo "ERROR: SSH public key not readable: $SSH_PUBLIC_KEY_PATH" >&2
  exit 1
fi
# Cloud-init goes to multipass on stdin: the multipass snap has a private
# /tmp, so it cannot read a mktemp file (DR finding T19).
CLOUD_INIT="#cloud-config
ssh_authorized_keys:
  - $(<"$SSH_PUBLIC_KEY_PATH")"

multipass launch \
  --name "$NAME" \
  --zone "$ZONE" \
  --cpus "$CPUS" \
  --memory "$MEMORY" \
  --disk "$DISK" \
  --network "name=$BRIDGE,mode=manual" \
  --cloud-init - \
  "$IMAGE" <<<"$CLOUD_INIT"

# The frontend NIC is the one interface that is neither lo nor the DHCP
# management interface. Its kernel name depends on the image (eth1 on older
# images, ens4 on 26.04.1: DR finding T21), so netplan matches it by MAC
# address and names it eth1, the name keepalived is configured with.
# shellcheck disable=SC2016  # expands in the VM
FRONTEND_NICS="$(multipass exec "$NAME" -- sh -c '
  mgmt=$(ip -o route show default | awk "{for (i = 1; i < NF; i++) if (\$i == \"dev\") {print \$(i + 1); exit}}")
  for d in /sys/class/net/*; do
    n=${d##*/}
    [ "$n" = lo ] || [ "$n" = "$mgmt" ] || echo "$n $(cat "$d/address")"
  done' </dev/null)"
if [[ "$(grep -c . <<<"$FRONTEND_NICS")" -ne 1 ]]; then
  echo "ERROR: expected exactly one frontend interface, found: ${FRONTEND_NICS:-none}" >&2
  echo "VM $NAME was left in place for investigation; it was not deleted." >&2
  exit 1
fi
read -r FRONTEND_NIC FRONTEND_MAC <<<"$FRONTEND_NICS"

echo "Configuring static frontend address on $FRONTEND_NIC ($FRONTEND_MAC), named eth1"

multipass exec "$NAME" -- sudo tee \
  /etc/netplan/60-load-balancer-frontend.yaml >/dev/null <<NETPLAN
network:
  version: 2
  ethernets:
    frontend:
      match:
        macaddress: "${FRONTEND_MAC}"
      set-name: eth1
      dhcp4: false
      dhcp6: false
      optional: true
      addresses:
        - ${FRONTEND_IP}/24
NETPLAN

multipass exec "$NAME" -- sudo chmod 600 \
  /etc/netplan/60-load-balancer-frontend.yaml

multipass exec "$NAME" -- sudo netplan generate
multipass exec "$NAME" -- sudo netplan apply
if ! multipass exec "$NAME" -- ip link show dev eth1 >/dev/null 2>&1 </dev/null; then
  # The rename applies at boot when the interface was already up. Reboot from
  # inside the guest (never multipass stop/restart: multipassd 1.17.2 crashed
  # on a stop on 2026-11-22).
  echo "Rebooting $NAME so the frontend interface is renamed to eth1"
  multipass exec "$NAME" -- sudo systemctl reboot </dev/null || true
  sleep 10
  for _ in $(seq 60); do
    multipass exec "$NAME" -- true </dev/null 2>/dev/null && break
    sleep 5
  done
fi

if ! multipass exec "$NAME" -- \
  ip -4 -o addr show dev eth1 | grep -Fq "$FRONTEND_IP/24"; then
  echo "ERROR: Frontend address verification failed." >&2
  echo "VM $NAME was left in place for investigation; it was not deleted." >&2
  exit 1
fi

echo "Load balancer VM created and frontend address verified."
multipass info "$NAME"
