"""Live checks: need Docker Desktop. Run: python -m pytest -m docker
Never calls `docker compose config` / `exec env` (they would print secrets).
The bot is excluded from 'running' checks: it restart-loops until step 1.5."""
import json
import subprocess
import time
import urllib.request

import pytest

from conftest import ROOT

pytestmark = [pytest.mark.docker, pytest.mark.slow]
CORE = ["postgres", "redis", "api", "worker"]


def dc(*args, files=("docker-compose.yml",), check=True):
    cmd = ["docker", "compose"]
    for f in files:
        cmd += ["-f", f]
    return subprocess.run(
        [*cmd, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=check, timeout=1800
    ).stdout


@pytest.fixture(scope="module", autouse=True)
def stack():
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("Docker daemon not running")
    dc("build")  # DW1: build succeeds
    dc("up", "-d", "--wait", *CORE)  # DW1: up succeeds
    yield
    dc("stop")


def publishers(files):
    out = dc("ps", "--format", "json", files=files)
    rows = [json.loads(l) for l in out.splitlines() if l.strip()]
    return {r["Service"]: r.get("Publishers") or [] for r in rows}


def test_health_ok():
    body = None
    for _ in range(10):
        try:
            body = urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=3).read()
            break
        except OSError:
            time.sleep(2)
    assert body is not None and json.loads(body) == {"status": "ok"}


def test_worker_runs_as_app():
    assert dc("exec", "-T", "worker", "whoami").strip() == "app"


BASE = ("docker-compose.yml",)
DEV = ("docker-compose.yml", "docker-compose.override.yml")


def published(files):
    """Recreate the stack with these files and return {service: [(host_ip, host_port)]}."""
    dc("up", "-d", "--wait", *CORE, files=files)
    return {
        s: [(p["URL"], p["PublishedPort"]) for p in pubs if p.get("PublishedPort")]
        for s, pubs in publishers(files).items()
    }


@pytest.fixture
def restore_base():
    yield
    dc("up", "-d", "--wait", *CORE, files=BASE)  # leave the stack in its base state


def test_base_stack_publishes_only_api_on_loopback(restore_base):
    pub = published(BASE)
    assert pub["postgres"] == [] and pub["redis"] == []
    assert pub["api"] and all(ip == "127.0.0.1" for ip, _ in pub["api"])


def test_dev_override_publishes_data_stores_on_loopback_only(restore_base):
    pub = published(DEV)
    for s in ("postgres", "redis"):
        assert pub[s], f"{s} should be published in dev"  # positive check: fails if nothing is published
    for s, ports in pub.items():
        assert all(ip == "127.0.0.1" for ip, _ in ports), f"{s} exposed beyond loopback: {ports}"
