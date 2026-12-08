#!/bin/sh
# Export the state of host systemd units as node_exporter textfile metrics.
# Run on the host every 30 seconds by the kif-host-units user timer
# (roles/monitoring). node-exporter's own systemd collector cannot be used:
# Docker's AppArmor profile blocks its D-Bus connection, and removing that
# profile from a container that mounts / and shares the host PID namespace
# costs more than this script does.
#
# PRB-2026-11-22-hypervisor-single-point-of-failure action 5: multipassd
# runs every VM; on 2026-11-22 it crashed and took the API down with it.
set -eu

out="${TEXTFILE_DIR:?}/host_units.prom"
units="${HOST_UNITS:-snap.multipass.multipassd.service}"

tmp="$out.$$"
{
  echo "# HELP kif_host_unit_active 1 if the host systemd unit is active, else 0."
  echo "# TYPE kif_host_unit_active gauge"
  for unit in $units; do
    state=$(systemctl show --property=ActiveState --value "$unit" 2>/dev/null || true)
    # No state label: a label that changes (deactivating, failed) would
    # restart the alert's "for" timer. The journal has the detail.
    if [ "$state" = "active" ]; then v=1; else v=0; fi
    echo "kif_host_unit_active{unit=\"$unit\"} $v"
  done
  echo "# HELP kif_host_units_last_run_timestamp_seconds When this collector last ran."
  echo "# TYPE kif_host_units_last_run_timestamp_seconds gauge"
  echo "kif_host_units_last_run_timestamp_seconds $(date +%s)"
} > "$tmp"
mv "$tmp" "$out"
