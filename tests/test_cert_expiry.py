"""CHG-2026-12-08-certificate-expiry-alerts: the certificate expiry collector.

Alert behaviour is tested by promtool (monitoring/prometheus/tests/
certificates.test.yml). These test the collector itself, with real
certificates made by openssl, and keep the units and role in step.
"""

import base64
import importlib.util
import os
import re
import stat
import subprocess
import textwrap

import pytest
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, "monitoring", "collectors", "cert-expiry-metrics.py")
TEMPLATES = os.path.join(ROOT, "ansible", "roles", "monitoring", "templates")


def load():
    spec = importlib.util.spec_from_file_location("cert_expiry", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(*parts):
    with open(os.path.join(ROOT, *parts)) as f:
        return f.read()


def make_cert(tmp_path, name, days):
    """A self-signed certificate and its key; returns (cert path, key path, notAfter epoch)."""
    crt, key = tmp_path / f"{name}.crt", tmp_path / f"{name}.key"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
         "-subj", f"/CN={name}", "-days", str(days), "-keyout", str(key), "-out", str(crt)],
        check=True, capture_output=True,
    )
    end = subprocess.run(["openssl", "x509", "-noout", "-enddate", "-in", str(crt)],
                         check=True, capture_output=True, text=True).stdout.strip().split("=", 1)[1]
    epoch = int(subprocess.run(["date", "-u", "-d", end, "+%s"], check=True, capture_output=True, text=True).stdout)
    return crt, key, epoch


def kubeconfig(tmp_path, name, crt, key):
    b64 = lambda p: base64.b64encode(p.read_bytes()).decode()  # noqa: E731
    path = tmp_path / name
    path.write_text(textwrap.dedent(f"""\
        apiVersion: v1
        kind: Config
        users:
        - name: kif-owner
          user:
            client-certificate-data: {b64(crt)}
            client-key-data: {b64(key)}
        """))
    return path, b64(key)


def test_remote_script_reports_dates_and_names_only(tmp_path):
    mod = load()
    etc = tmp_path / "etc"
    (etc / "pki" / "etcd").mkdir(parents=True)
    crt, key, api_end = make_cert(tmp_path, "apiserver", 400)
    (etc / "pki" / "apiserver.crt").write_bytes(crt.read_bytes())
    (etc / "pki" / "apiserver.key").write_bytes(key.read_bytes())
    ecrt, _, etcd_end = make_cert(tmp_path, "etcd", 300)
    (etc / "pki" / "etcd" / "server.crt").write_bytes(ecrt.read_bytes())
    acrt, akey, admin_end = make_cert(tmp_path, "admin", 365)
    _, key_b64 = kubeconfig(etc, "admin.conf", acrt, akey)
    (etc / "kubelet.conf").write_text("users:\n- user:\n    client-certificate: /var/lib/kubelet/pki/x.pem\n")

    script = mod.REMOTE_SCRIPT.replace("cd /etc/kubernetes", f"cd {etc}")
    out = subprocess.run(["sh", "-s"], input=script, capture_output=True, text=True, check=True).stdout

    assert mod.parse_remote(out) == {
        "pki/apiserver.crt": api_end,
        "pki/etcd/server.crt": etcd_end,
        "admin.conf": admin_end,
    }
    assert "PRIVATE KEY" not in out and key_b64 not in out


def test_remote_script_fails_on_an_unreadable_certificate(tmp_path):
    """An empty date must not become "expires today" (a false page)."""
    mod = load()
    etc = tmp_path / "etc"
    (etc / "pki").mkdir(parents=True)
    (etc / "pki" / "apiserver.crt").write_text("not a certificate\n")
    script = mod.REMOTE_SCRIPT.replace("cd /etc/kubernetes", f"cd {etc}")
    res = subprocess.run(["sh", "-s"], input=script, capture_output=True, text=True)
    assert res.returncode != 0
    assert res.stdout == ""


@pytest.mark.parametrize("line", [
    "-----BEGIN CERTIFICATE-----",
    "1795000000 pki/apiserver.crt extra",
    "MIIBkTCB+wIJAK...",
    "",
])
def test_parse_remote_rejects_anything_but_date_and_name(line):
    mod = load()
    with pytest.raises(ValueError):
        mod.parse_remote(line)


def fake_ssh(tmp_path, outputs):
    """An ssh on PATH answering per address: text to print, or None to fail."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for addr, text in outputs.items():
        if text is not None:
            (bindir / addr).write_text(text)
    ssh = bindir / "ssh"
    ssh.write_text(
        "#!/bin/sh\n"
        "cat > /dev/null\n"
        'for a; do [ "$a" = sudo ] && break; prev="$a"; done\n'
        f'f="{bindir}/${{prev#*@}}"\n'
        '[ -f "$f" ] || exit 255\n'
        'cat "$f"\n'
    )
    ssh.chmod(ssh.stat().st_mode | stat.S_IEXEC)
    return str(bindir)


def run_collector(tmp_path, bindir, kube, now):
    mod = load()
    env = {
        "TEXTFILE_DIR": str(tmp_path),
        "KUBECONFIG_PATH": str(kube),
        "CERT_HOSTS": "cp1=192.0.2.11 cp2=192.0.2.12",
        "SSH_KEY": "~/.ssh/none",
    }
    old = os.environ["PATH"]
    os.environ["PATH"] = f"{bindir}:{old}"
    try:
        errors = mod.collect(env, now)
    finally:
        os.environ["PATH"] = old
    return errors, (tmp_path / "cert_expiry.prom").read_text()


def test_unreachable_host_keeps_its_dates_and_success_time(tmp_path):
    crt, key, kube_end = make_cert(tmp_path, "kif-owner", 365)
    kube, key_b64 = kubeconfig(tmp_path, "host.conf", crt, key)

    bindir = fake_ssh(tmp_path, {"192.0.2.11": "1800000000 pki/apiserver.crt\n1900000000 admin.conf\n",
                                 "192.0.2.12": None})
    errors, text = run_collector(tmp_path, bindir, kube, 1000)
    assert errors == ["cp2: RuntimeError: ssh exited 255"]
    assert f'kif_certificate_expiry_timestamp_seconds{{host="engineering-host",cert="kubeconfig"}} {kube_end}' in text
    assert 'kif_certificate_expiry_timestamp_seconds{host="cp1",cert="pki/apiserver.crt"} 1800000000' in text
    assert 'kif_certificate_check_success_timestamp_seconds{host="cp1"} 1000' in text
    assert 'kif_certificate_check_success_timestamp_seconds{host="cp2"} 0' in text
    assert key_b64 not in text

    # Next run: cp1 is now down. Its dates and success time stay as they were.
    bindir2 = tmp_path / "bin2"
    os.rename(bindir, bindir2)
    bindir = fake_ssh(tmp_path, {"192.0.2.11": None, "192.0.2.12": "1700000000 pki/etcd/server.crt\n"})
    errors, text = run_collector(tmp_path, bindir, kube, 2000)
    assert errors == ["cp1: RuntimeError: ssh exited 255"]
    assert 'kif_certificate_expiry_timestamp_seconds{host="cp1",cert="admin.conf"} 1900000000' in text
    assert 'kif_certificate_check_success_timestamp_seconds{host="cp1"} 1000' in text
    assert 'kif_certificate_check_success_timestamp_seconds{host="cp2"} 2000' in text
    assert 'cert="pki/etcd/server.crt"} 1700000000' in text
    assert os.stat(tmp_path / "cert_expiry.prom").st_mode & 0o777 == 0o644


def test_units_and_role_wiring():
    service = read("ansible", "roles", "monitoring", "templates", "kif-cert-expiry.service.j2")
    assert "config/collectors/cert-expiry-metrics.py" in service
    assert "python3 -I" in service
    assert "groups['control_plane']" in service
    timer = read("ansible", "roles", "monitoring", "templates", "kif-cert-expiry.timer.j2")
    assert re.search(r"^Persistent=true$", timer, re.M)
    assert re.search(r"^OnCalendar=\*-\*-\* 00/6:", timer, re.M)
    assert os.access(SCRIPT, os.X_OK)
    tasks = yaml.safe_load(read("ansible", "roles", "monitoring", "tasks", "main.yml"))
    enabled = [t for t in tasks if t.get("ansible.builtin.systemd_service", {}).get("name") == "kif-cert-expiry.timer"]
    assert enabled and enabled[0]["ansible.builtin.systemd_service"]["enabled"] is True


def test_staleness_window_outlasts_the_timer():
    """CertificateExpiryUnknown must not fire between two healthy runs."""
    rules = yaml.safe_load(read("monitoring", "prometheus", "rules", "certificates.yml"))
    expr = next(r["expr"] for g in rules["groups"] for r in g["rules"] if r.get("alert") == "CertificateExpiryUnknown")
    window = int(re.search(r"> (\d+) \* 86400", expr).group(1)) * 86400
    assert window >= 4 * 6 * 3600
