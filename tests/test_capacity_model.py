"""The host capacity model, Terraform and the alert rules agree (docs/architecture/capacity-model.md)."""

import os
import re

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GIB = 2**30
PLATFORM_CEILING_GIB = 10.5
RESERVE_GIB = 6


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def size_bytes(text):
    number, unit = re.fullmatch(r"(\d+)([MG])", text).groups()
    return int(number) * (2**20 if unit == "M" else GIB)


def platform_vm_bytes():
    terraform = read("terraform", "main.tf")
    nodes = re.findall(r'^\s+memory = "(\d+[MG])"', terraform, re.MULTILINE)
    balancers = re.findall(r"^\s+memory_bytes\s+= (\d+)", terraform, re.MULTILINE)
    assert len(nodes) == 5 and len(balancers) == 2, (nodes, balancers)
    return sum(size_bytes(n) for n in nodes) + sum(int(b) for b in balancers)


def test_platform_vms_fit_the_ceiling():
    # Growing a VM or adding one needs a change record that raises the
    # ceiling in the model; on 15.5 GiB, more does not fit with the desktop.
    assert platform_vm_bytes() <= PLATFORM_CEILING_GIB * GIB


def test_model_states_the_ceiling_and_the_total():
    model = read("docs", "architecture", "capacity-model.md")
    assert f"ceiling **{PLATFORM_CEILING_GIB} GiB**" in model
    assert f"**{platform_vm_bytes() / GIB:.1f} GiB**" in model
    assert f"**{RESERVE_GIB} GiB of memory and swap**" in model


def test_alerts_use_the_models_reserve():
    rules = yaml.safe_load(read("monitoring", "prometheus", "rules", "resource-limits.yml"))
    alerts = {
        r["alert"]: r
        for g in rules["groups"]
        for r in g["rules"]
        if "alert" in r
    }
    low = alerts["HostMemoryHeadroomLow"]
    assert f"< {RESERVE_GIB} * 2^30" in low["expr"]
    assert low["annotations"]["runbook"] == "docs/architecture/capacity-model.md"
    predicted = alerts["HostMemoryExhaustionPredicted"]
    assert "predict_linear(host:memory_headroom_bytes[30m], 3600) < 0" in predicted["expr"]
    assert predicted["labels"]["severity"] == "page"
