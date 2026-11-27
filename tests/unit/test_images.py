import pytest

from conftest import ROOT, read

KINDS = ["api", "bot", "worker"]
HEAVY = ("playwright", "faster-whisper", "yt-dlp", "anthropic")


def lines(name):
    return [l.strip() for l in read(name).splitlines() if l.strip() and not l.strip().startswith("#")]


@pytest.mark.parametrize("kind", KINDS)
def test_python_312_and_non_root(kind):
    ls = lines(f"Dockerfile.{kind}")
    assert ls[0].startswith("FROM python:3.12")
    assert any("useradd" in l for l in ls)
    user = max(i for i, l in enumerate(ls) if l == "USER app")
    last_run_or_copy = max(i for i, l in enumerate(ls) if l.startswith(("RUN", "COPY", "ADD")))
    assert user > last_run_or_copy, "USER app must come after installs/copies"
    assert ls[-1].startswith("CMD")


@pytest.mark.parametrize("kind", KINDS)
def test_each_image_installs_only_its_requirements(kind):
    text = read(f"Dockerfile.{kind}")
    assert f"-r requirements/{kind}.txt" in text
    for other in set(KINDS) - {kind}:
        assert f"requirements/{other}.txt" not in text


def test_playwright_only_in_worker_image():
    assert "playwright install" in read("Dockerfile.worker")
    assert "playwright" not in read("Dockerfile.api") + read("Dockerfile.bot")


@pytest.mark.parametrize("kind", KINDS)
def test_dependencies_are_pinned_via_constraints(kind):
    assert f"-c requirements/constraints.txt -r requirements/{kind}.txt" in read(f"Dockerfile.{kind}")
    assert "requirements/constraints.txt" in read(f"Dockerfile.{kind}").split("pip install")[0]  # copied before use


def test_constraints_cover_every_requirement():
    pins = {l.split("==")[0].lower().replace("_", "-") for l in lines("requirements/constraints.txt") if "==" in l}
    for kind in ["common", *KINDS]:
        for l in lines(f"requirements/{kind}.txt"):
            if l.startswith("-r"):
                continue
            name = l.split("#")[0].split("[")[0].replace(">=", " ").replace("<", " ").split()[0]
            assert name.lower().replace("_", "-") in pins, f"{name} not pinned in requirements/constraints.txt"


def test_worker_cmd_reads_env_and_execs():
    cmd = lines("Dockerfile.worker")[-1]
    assert "exec rq worker" in cmd and "$REDIS_URL" in cmd and "$QUEUE_NAME" in cmd


def test_worker_cmd_runs_requeue_before_exec_rq_worker_with_scheduler():
    cmd = lines("Dockerfile.worker")[-1]
    assert "python -m app.worker.requeue" in cmd and "--with-scheduler" in cmd
    assert cmd.index("python -m app.worker.requeue") < cmd.index("exec rq worker")


def test_requirements_split():
    for kind in ["common", *KINDS]:
        assert (ROOT / f"requirements/{kind}.txt").exists()
    for kind in KINDS:
        assert "-r common.txt" in read(f"requirements/{kind}.txt")
    for kind in ("api", "bot"):
        text = read(f"requirements/{kind}.txt").lower()
        assert not any(h in text for h in HEAVY)
    worker = read("requirements/worker.txt").lower()
    assert all(h in worker for h in HEAVY)
    full = read("requirements/all.txt")
    assert all(f"-r {k}.txt" in full for k in KINDS)


def test_dockerignore_entries():
    entries = set(lines(".dockerignore"))
    assert {".env", "local/", "*.log", ".claude/"} <= entries
