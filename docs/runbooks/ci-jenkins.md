# CI (Jenkins) runbook

Alerts on the lab's Jenkins (`kif-jenkins-throwaway`, on the monitoring host)
and on the short-lived pods CI creates.

- **Rules:** `monitoring/prometheus/rules/ci.yml`
- **Change record:** [CHG-2026-12-05-ci-detection](../changes/CHG-2026-12-05-ci-detection.md)
- **Severities:** all tickets ([ADR-006](../decisions/ADR-006-alerting-policy.md)): CI being down blocks engineers, but production keeps serving.

```bash
export KUBECONFIG=~/.kube/kubernetes-in-finance.conf
# Build results as Prometheus sees them:
curl -s http://127.0.0.1:8080/prometheus/ | grep last_build_result_ordinal
# Agent pods, while they exist:
kubectl get pods -n kif-jenkins-throwaway
kubectl get events -n kif-jenkins-throwaway --sort-by=.lastTimestamp | tail -20
```

## CIBuildFailing (ticket)

A job's latest build failed (2) or was aborted (4). It resolves when a build
of that job succeeds.

1. **One job, a FAILURE:** usually the code. Read the build console, and hand
   it to the job's owner.
2. **ABORTED, or several jobs at once:** suspect the platform. Look for
   `KubeShortLivedPodImagePullFailed` at the same time, and at the agent
   pod's events while the next build runs.
3. **The Jenkins registry-trust incident** (agent image `x509: certificate
   signed by unknown authority`): open an incident session and follow the
   production-debug launch runbook. The AI diagnoses read-only; the fix
   restores the registry CA on the workers.

## KubeShortLivedPodImagePullFailed (ticket)

A pod failed to pull its image and is already gone, so the evidence is the
alert's labels and the namespace's events, which last about an hour.

```bash
kubectl get events -n <namespace> --field-selector involvedObject.name=<pod>
```

| Pull error | Cause |
|---|---|
| `x509: certificate signed by unknown authority` | The node does not trust the registry's CA: containerd `certs.d` on the workers |
| `not found`, `manifest unknown` | Wrong image or tag |
| `unauthorized` | Missing or wrong pull credentials |
| `i/o timeout`, `connection refused` | The registry is down or unreachable |

## JenkinsMetricsDown (ticket)

Prometheus cannot read `http://127.0.0.1:8080/prometheus/`, so build
failures are not detected.

1. `docker ps --filter name=kif-jenkins-throwaway`: is Jenkins running?
2. `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/prometheus/`:
   200 is expected without credentials. If it asks for them, the Prometheus
   plugin's access setting changed.
