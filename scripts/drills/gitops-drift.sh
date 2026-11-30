#!/usr/bin/env bash
# gitops-drift.sh: prove that Flux puts hand edits back (CHG-2026-11-30-flux-gitops).
#
#   scripts/drills/gitops-drift.sh
#
# Makes three hand changes that Git does not contain, then waits, without
# forcing a reconcile, for Flux's scheduled run to undo them:
#   1. Changed field:   app-team-a quota "pods" raised from 6 to 99
#   2. Deleted object:  app-team-b RoleBinding tenant-edit
#   3. Deleted control: ValidatingAdmissionPolicyBinding kif-tenant-guard
#      (no team holds a credential yet, so the gap is not exploitable)
# Each must be back as Git has it within 7 minutes (5-minute interval plus
# margin). If Flux does not restore it, the drill restores it from main itself
# and reports NOT CORRECTED.
#
# Also reports what happens to a label Git does not mention, set with
# kubectl label. Flux takes over every field a kubectl client set (its
# default override managers include kubectl), so on this cluster it is
# removed too. Fields set by other controllers are left alone.
set -euo pipefail

export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/kubernetes-in-finance.conf}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DEADLINE="${DRIFT_DEADLINE_SECONDS:-420}"

for k in kif-admission kif-tenants; do
    [ "$(kubectl -n flux-system get kustomization "$k" -o jsonpath='{.spec.suspend}')" != "true" ] \
        || { echo "Kustomization $k is suspended; resume it first" >&2; exit 2; }
done
rev="$(kubectl -n flux-system get gitrepository kif -o jsonpath='{.status.artifact.revision}')"
echo "Flux source: $rev"

quota() { kubectl -n app-team-a get resourcequota tenant-quota -o jsonpath='{.spec.hard.pods}'; }
binding() { kubectl -n app-team-b get rolebinding tenant-edit -o name 2>/dev/null || true; }
guard() { kubectl get validatingadmissionpolicybinding kif-tenant-guard -o name 2>/dev/null || true; }

expected_pods="$(quota)"
[ -n "$(binding)" ] && [ -n "$(guard)" ] || { echo "start state is not as in Git; reconcile first" >&2; exit 2; }

restore_from_git() {
    echo "restoring by hand from this checkout" >&2
    kubectl apply -k "$ROOT/kubernetes/admission" >/dev/null
    kubectl apply -k "$ROOT/kubernetes/tenants" >/dev/null
}

start="$(date -u +%s)"
echo "Drift made at $(date -u +%FT%TZ):"
kubectl -n app-team-a patch resourcequota tenant-quota --type merge -p '{"spec":{"hard":{"pods":"99"}}}' >/dev/null
echo "  1. app-team-a quota pods: $expected_pods -> $(quota)"
kubectl -n app-team-b delete rolebinding tenant-edit --wait=true >/dev/null
echo "  2. app-team-b rolebinding tenant-edit: deleted"
kubectl delete validatingadmissionpolicybinding kif-tenant-guard --wait=true >/dev/null
echo "  3. binding kif-tenant-guard: deleted"
kubectl -n app-team-a label resourcequota tenant-quota drill.kif.io/untracked=yes --overwrite >/dev/null
echo "  (label drill.kif.io/untracked added: Git does not mention it)"

t1="" t2="" t3=""
while :; do
    now="$(date -u +%s)"; elapsed=$((now - start))
    [ -z "$t1" ] && [ "$(quota)" = "$expected_pods" ] && t1=$elapsed
    [ -z "$t2" ] && [ -n "$(binding)" ] && t2=$elapsed
    [ -z "$t3" ] && [ -n "$(guard)" ] && t3=$elapsed
    [ -n "$t1" ] && [ -n "$t2" ] && [ -n "$t3" ] && break
    [ "$elapsed" -ge "$DEADLINE" ] && break
    sleep 5
done

failed=0
row() { # row <name> <seconds or empty>
    if [ -n "$2" ]; then
        printf '| PASS | %s | restored after %ss |\n' "$1" "$2"
    else
        printf '| FAIL | %s | not restored within %ss |\n' "$1" "$DEADLINE"; failed=1
    fi
}
echo
printf '| Result | Drift | Observed |\n|---|---|---|\n'
row "Quota field changed (pods 99)" "$t1"
row "RoleBinding deleted" "$t2"
row "Admission guard binding deleted" "$t3"
untracked="$(kubectl -n app-team-a get resourcequota tenant-quota -o jsonpath='{.metadata.labels.drill\.kif\.io/untracked}')"
printf '| INFO | Label Git does not mention, set with kubectl | %s |\n' "${untracked:+kept}${untracked:-removed: Flux takes over fields that kubectl set}"
kubectl -n app-team-a label resourcequota tenant-quota drill.kif.io/untracked- >/dev/null 2>&1 || true

echo
kubectl -n flux-system get kustomization kif-admission kif-tenants \
    -o custom-columns=KUSTOMIZATION:.metadata.name,REVISION:.status.lastAppliedRevision,LAST_APPLIED:.status.conditions[0].lastTransitionTime
if [ "$failed" -eq 0 ]; then
    echo "CORRECTED: Flux put back every hand change from $rev."
else
    restore_from_git
    echo "NOT CORRECTED: at least one change was not undone by Flux."
fi
exit "$failed"
