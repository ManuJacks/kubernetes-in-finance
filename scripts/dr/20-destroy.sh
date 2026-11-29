#!/usr/bin/env bash
# DR phase 1: destroy (DR plan phase 1). POINT OF NO RETURN.
#
#   scripts/dr/20-destroy.sh             # dry run: print what would be destroyed
#   scripts/dr/20-destroy.sh --execute   # asks for a typed confirmation
#
# Deletes the five Kubernetes VMs (Terraform) and the two load balancers
# (not in the Terraform lifecycle, DR plan T7), stops Vault and moves its
# data, TLS files and configuration aside (kept until phase 6, never deleted
# here). Needs sudo for Vault.
# shellcheck source=scripts/dr/lib.sh
. "$(dirname "$0")/lib.sh"

RUN="$(dr_run_dir)"
for f in preflight.md before.json load-balancers.json ubuntu-image; do
    [ -s "$RUN/$f" ] || dr_die "missing $RUN/$f: run 00-preflight.sh and 10-capture-before.sh first"
done
if ! grep -q "^GO:" "$RUN/preflight.md"; then
    [ "$EXECUTE" -eq 1 ] && dr_die "the preflight for this run was not GO; refusing"
    echo "NOTE: the preflight was not GO; this dry run is a preview only."
fi
LBS="$(python3 -c 'import json,sys; print(" ".join(v["name"] for v in json.load(open(sys.argv[1])).values()))' "$RUN/load-balancers.json")"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

dr_confirm "destroy the kif platform"
dr_phase 1-destroy start
dr_run terraform -chdir="$KIF_REPO/terraform" destroy -auto-approve
# Re-runnable: if multipassd crashes mid-destroy (it did on a stop on
# 2026-11-22), restart it (sudo snap restart multipass) and run this again;
# Terraform skips deleted nodes and the steps below skip what is already gone.
exists_or_dry() { [ "$EXECUTE" -eq 0 ] || "$@" >/dev/null 2>&1; }
for lb in $LBS; do
    if exists_or_dry multipass info "$lb"; then
        dr_run multipass stop "$lb"
        dr_run multipass delete --purge "$lb"
    else
        dr_log "$lb already deleted"
    fi
done
# Vault loses its data, its TLS files and its configuration, so phase 4 must
# bring all three back from the repository and the USB disk (T5, T6). They
# are moved aside, never deleted, until phase 6.
dr_run sudo systemctl stop vault
for path in /opt/vault/data /opt/vault/tls /etc/vault.d/vault.hcl; do
    if exists_or_dry sudo test -e "$path"; then
        dr_run sudo mv "$path" "$path.dr-$STAMP"
    else
        dr_log "$path already moved aside"
    fi
done
echo "$STAMP" >"$RUN/destroy-stamp"
dr_phase 1-destroy end
