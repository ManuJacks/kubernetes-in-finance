#!/usr/bin/env python3
"""Export certificate expiry dates as node_exporter textfile metrics.

Run on the host every 6 hours by the kif-cert-expiry user timer
(roles/monitoring; CHG-2026-12-08-certificate-expiry-alerts).

Reads:
  - the host kubeconfig's client certificate (KUBECONFIG_PATH);
  - on each control plane (CERT_HOSTS, "name=address ..."), over SSH with
    `sudo -n`: every certificate under /etc/kubernetes/pki and the client
    certificate embedded in each /etc/kubernetes/*.conf.

Only expiry dates and file names leave a node or reach the output. The
remote script decodes certificates (public) and never reads a key; the
local one takes only `client-certificate-data` from the kubeconfig.

A host that cannot be reached keeps its previous values and its previous
success time, so the expiry alerts still hold and CertificateExpiryUnknown
says how stale they are. A host never read reports success time 0.
"""

import base64
import datetime
import os
import re
import subprocess
import sys

OUT_NAME = "cert_expiry.prom"
LOCAL_HOST = "engineering-host"

# Runs as root on a control plane. Prints "<epoch> <path>" lines only. An
# unreadable certificate fails the host (exit 3) rather than report a date.
REMOTE_SCRIPT = r"""
set -eu
cd /etc/kubernetes
for f in pki/*.crt pki/etcd/*.crt; do
  [ -f "$f" ] || continue
  end=$(openssl x509 -noout -enddate -in "$f" | cut -d= -f2)
  [ -n "$end" ] || exit 3
  echo "$(date -d "$end" +%s) $f"
done
for f in *.conf; do
  [ -f "$f" ] || continue
  d=$(sed -n 's/^ *client-certificate-data: *//p' "$f" | head -n 1)
  [ -n "$d" ] || continue
  end=$(printf '%s' "$d" | base64 -d | openssl x509 -noout -enddate | cut -d= -f2)
  [ -n "$end" ] || exit 3
  echo "$(date -d "$end" +%s) $f"
done
"""

LINE = re.compile(r"^(\d{9,11}) ([A-Za-z0-9_./-]+)$")
SAMPLE = re.compile(r'^(kif_certificate_\w+)\{([^}]*)\} (\S+)$')
LABEL = re.compile(r'(\w+)="([^"]*)"')


def parse_remote(text):
    """Return {path: epoch} from the remote script's output; reject anything else."""
    certs = {}
    for line in text.splitlines():
        m = LINE.match(line.strip())
        if not m:
            raise ValueError("unexpected line from remote (not shown)")
        certs[m.group(2)] = int(m.group(1))
    if not certs:
        raise ValueError("no certificates found")
    return certs


def read_remote(address, user, key, timeout=60):
    cmd = [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
        "-i", os.path.expanduser(key), f"{user}@{address}", "sudo", "-n", "sh", "-s",
    ]
    res = subprocess.run(cmd, input=REMOTE_SCRIPT, capture_output=True, text=True, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError(f"ssh exited {res.returncode}")
    return parse_remote(res.stdout)


def cert_not_after(pem):
    """Expiry of a PEM certificate, as epoch seconds (openssl reads it from stdin)."""
    res = subprocess.run(
        ["openssl", "x509", "-noout", "-enddate"], input=pem, capture_output=True, check=True
    )
    end = res.stdout.decode().strip().split("=", 1)[1]
    dt = datetime.datetime.strptime(end, "%b %d %H:%M:%S %Y %Z")
    return int(dt.replace(tzinfo=datetime.timezone.utc).timestamp())


def read_local(kubeconfig):
    with open(os.path.expanduser(kubeconfig)) as f:
        for line in f:
            m = re.match(r"^\s*client-certificate-data:\s*(\S+)\s*$", line)
            if m:
                return {"kubeconfig": cert_not_after(base64.b64decode(m.group(1)))}
    raise ValueError("no client-certificate-data in the kubeconfig")


def previous(path):
    """Previous (expiry {host: {cert: epoch}}, success {host: epoch}) from the last output."""
    expiry, success = {}, {}
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return expiry, success
    for line in lines:
        m = SAMPLE.match(line)
        if not m:
            continue
        labels = dict(LABEL.findall(m.group(2)))
        value = int(float(m.group(3)))
        if m.group(1) == "kif_certificate_expiry_timestamp_seconds":
            expiry.setdefault(labels["host"], {})[labels["cert"]] = value
        elif m.group(1) == "kif_certificate_check_success_timestamp_seconds":
            success[labels["host"]] = value
    return expiry, success


def parse_hosts(spec):
    hosts = []
    for item in spec.split():
        name, _, address = item.partition("=")
        if not name or not address:
            raise ValueError(f"bad CERT_HOSTS entry: {item}")
        hosts.append((name, address))
    return hosts


def collect(env, now):
    out = os.path.join(env["TEXTFILE_DIR"], OUT_NAME)
    old_expiry, old_success = previous(out)
    expiry, success, errors = {}, {}, []

    readers = [(LOCAL_HOST, lambda: read_local(env["KUBECONFIG_PATH"]))]
    for name, address in parse_hosts(env.get("CERT_HOSTS", "")):
        readers.append((name, lambda a=address: read_remote(a, env.get("SSH_USER", "ubuntu"), env["SSH_KEY"])))

    for host, read in readers:
        try:
            expiry[host] = read()
            success[host] = now
        except Exception as e:  # noqa: BLE001 - every failure keeps the old values
            errors.append(f"{host}: {type(e).__name__}: {e}")
            expiry[host] = old_expiry.get(host, {})
            success[host] = old_success.get(host, 0)

    lines = [
        "# HELP kif_certificate_expiry_timestamp_seconds When the certificate expires (notAfter).",
        "# TYPE kif_certificate_expiry_timestamp_seconds gauge",
    ]
    for host in sorted(expiry):
        for cert in sorted(expiry[host]):
            lines.append(f'kif_certificate_expiry_timestamp_seconds{{host="{host}",cert="{cert}"}} {expiry[host][cert]}')
    lines += [
        "# HELP kif_certificate_check_success_timestamp_seconds When the host's certificates were last read (0: never).",
        "# TYPE kif_certificate_check_success_timestamp_seconds gauge",
    ]
    for host in sorted(success):
        lines.append(f'kif_certificate_check_success_timestamp_seconds{{host="{host}"}} {success[host]}')

    tmp = f"{out}.{os.getpid()}"
    with open(tmp, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, out)
    return errors


def main():
    errors = collect(os.environ, int(datetime.datetime.now(datetime.timezone.utc).timestamp()))
    for e in errors:
        print(e, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
