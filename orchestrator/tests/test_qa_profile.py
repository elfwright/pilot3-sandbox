"""The QA profile Forge boots for a QA round: .forge/services.json and the playbook .forge/qa.md.

The playbook's shell and Python snippets are run as written where that needs no live stack.
"""

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVICES = json.loads((ROOT / ".forge" / "services.json").read_text())
QA = (ROOT / ".forge" / "qa.md").read_text()


def between(start: str, end: str) -> str:
    i = QA.index(start)
    return QA[i : QA.index(end, i + len(start))]


BOOT = between("## Bring the stack up", "## Flows")

# One bounded wait: `timeout N sh -c 'until …; done' \` then `|| { …; tail -n K <log>; false; }`.
WAIT = re.compile(
    r"^ *timeout (\d+) sh -c '(until [^']*; done)' \\\n *(\|\| \{ [^\n]*tail -n \d+ (\S+); false; \})$",
    re.MULTILINE,
)


def boot_waits():
    waits = WAIT.findall(BOOT)
    assert waits, "the boot has no bounded wait"
    return waits


def test_services_pin_every_image_by_tag_and_digest():
    assert {
        name: SERVICES[name]["image"]
        for name in ("postgres", "redis", "temporal", "browser")
    } == {
        "postgres": "postgres:16@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a",
        "redis": "redis:7.0-alpine@sha256:c9d92d840fd011c908f040592857c724ae6d877f2aba5c40ad963276507386b2",
        "temporal": "temporalio/temporal:1.10.1@sha256:b228dadf9cdb6c7c02a1394b89dd76f827aac9760e458fce42f0899a10141225",
        "browser": "chromedp/headless-shell:159.0.8154.59@sha256:61b560cea3966a0a935563cc1c4a17b92541bde7b75901301aef75576644d496",
    }


def test_services_declare_the_compose_hosts_as_loopback():
    compose = (ROOT / "docker-compose.yaml").read_text()
    compose_services = set(
        re.findall(r"^  (\w+):$", compose.split("\nservices:\n", 1)[1], re.MULTILINE)
    )
    assert SERVICES["loopbackHosts"] == ["db", "redis", "temporal"]
    assert set(SERVICES["loopbackHosts"]) <= compose_services


def test_every_boot_wait_is_bounded_at_120s_and_tails_that_parts_log():
    waits = boot_waits()
    # No wait outside the bounded shape.
    assert BOOT.count("until ") == len(waits)
    for limit, _, _, _ in waits:
        assert 0 < int(limit) <= 120
    tails = {until: log for _, until, _, log in waits}
    for needle, log in {
        "worker polling task queue sandbox-task-queue": "/tmp/worker.log",
        "poller started": "/tmp/poller.log",
        "msg=listening": "/tmp/backend.log",
        "http://localhost:8082/healthz": "/tmp/backend.log",
        "http://127.0.0.1:9000/": "/tmp/frontend.log",
    }.items():
        assert [tails[u] for u in tails if needle in u] == [log], needle


def run_wait(
    limit: str, until: str, on_fail: str, log: Path
) -> subprocess.CompletedProcess:
    # As written, under the limit `limit`, with the log moved to `log` and every URL closed.
    until = re.sub(r"http://\S+?(?=[;'])", "http://127.0.0.1:1/", until)
    command = f"timeout {limit} sh -c '{until}' \\\n  {on_fail}"
    command = re.sub(r"/tmp/\w+\.log", str(log), command)
    return subprocess.run(
        ["bash", "-c", command],
        check=False,
        capture_output=True,
        text=True,
        timeout=150,
    )


def test_a_boot_wait_that_runs_out_fails_and_prints_its_log_tail(tmp_path):
    log = tmp_path / "part.log"
    lines = [f"log line {n:03}" for n in range(1, 151)]
    for _, until, on_fail, _ in boot_waits():
        log.write_text("\n".join(lines) + "\n")
        # Cut to 1 s: this wait is meant to run out.
        result = run_wait("1", until, on_fail, log)
        assert result.returncode != 0, until
        # One line naming the part, then the log's last 100 lines.
        assert result.stdout.splitlines()[1:] == lines[-100:], until


def test_a_boot_wait_ends_once_its_line_is_logged(tmp_path):
    log = tmp_path / "part.log"
    greps = [w for w in boot_waits() if "grep -q" in w[1]]
    assert len(greps) == 3
    for limit, until, on_fail, _ in greps:
        log.write_text(re.search(r'grep -q "([^"]+)"', until).group(1) + "\n")
        # The playbook's own limit: the wait must end on reading its line, not on a cut limit.
        result = run_wait(limit, until, on_fail, log)
        assert (result.returncode, result.stdout) == (0, ""), until


async def startup_line(part, monkeypatch, caplog) -> str:
    """The first line `part.main()` logs, with the database, Temporal and the stop signal faked."""

    async def nothing(*_args, **_kwargs):
        return None

    stop = asyncio.Event()
    stop.set()
    monkeypatch.delenv("TASK_QUEUE", raising=False)
    monkeypatch.setattr(part.db, "check_owner_role", nothing)
    monkeypatch.setattr(part, "connect", nothing)
    monkeypatch.setattr(part, "stop_event", lambda: stop)
    caplog.clear()
    caplog.set_level(logging.INFO, logger="orchestrator")
    await part.main()
    return caplog.messages[0]


async def test_each_boot_grep_waits_in_its_parts_own_log_for_a_line_that_part_writes(
    monkeypatch, caplog
):
    from orchestrator import poller, worker
    from orchestrator.workflows import DEFAULT_TASK_QUEUE

    needles = {}
    for _, until, _, tailed in boot_waits():
        if grep := re.fullmatch(
            r'until grep -q "([^"]+)" (\S+); do sleep 1; done', until
        ):
            needle, grepped = grep.groups()
            assert grepped == tailed, until
            needles[tailed] = needle

    class Worker:
        def __init__(self, *_args, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

    monkeypatch.setattr(worker, "Worker", Worker)
    worker_line = await startup_line(worker, monkeypatch, caplog)
    poller_line = await startup_line(poller, monkeypatch, caplog)
    # slog's text handler writes a record's message as `msg=<message>`, on the stdout that
    # /tmp/backend.log holds.
    main_go = (ROOT / "backend" / "cmd" / "server" / "main.go").read_text()
    assert "slog.New(slog.NewTextHandler(os.Stdout, nil))" in main_go
    assert 'log.Info("listening", ' in main_go
    assert set(needles) == {"/tmp/worker.log", "/tmp/poller.log", "/tmp/backend.log"}
    assert (
        needles["/tmp/worker.log"]
        == worker_line
        == "worker polling task queue " + DEFAULT_TASK_QUEUE
    )
    assert poller_line.startswith(needles["/tmp/poller.log"]), poller_line
    assert needles["/tmp/backend.log"] == "msg=listening"


def test_boot_checks_rls_user_after_migrating_and_starts_worker_and_poller_before_backend():
    order = [
        "go -C database run ./cmd/migrate up",
        "rolbypassrls",
        "-m orchestrator.worker > /tmp/worker.log",
        "-m orchestrator.poller > /tmp/poller.log",
        "/tmp/sandbox-server > /tmp/backend.log",
    ]
    positions = [BOOT.index(step) for step in order]
    assert positions == sorted(positions)
    assert "go -C backend run" not in BOOT


def test_boot_serves_the_frontend_from_a_build_on_port_9000():
    build = BOOT.index("npm --prefix frontend run build\n")
    preview = BOOT.index(
        "npm --prefix frontend run preview -- --host 127.0.0.1 --port 9000 --strictPort > /tmp/frontend.log"
    )
    assert build < preview
    assert "frontend run dev" not in BOOT


def rls_check() -> tuple[str, str]:
    block = next(
        b
        for b in re.findall(r"```bash\n(.*?)```", BOOT, re.DOTALL)
        if "rolbypassrls" in b
    )
    code, role = re.fullmatch(
        r"\s*\.venv/bin/python -c '(.*)' (\w+)\s*", block, re.DOTALL
    ).groups()
    return re.sub(r"^   ", "", code, flags=re.MULTILINE), role


@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="needs DATABASE_URL")
def test_boot_stops_when_rls_user_is_superuser_or_bypasses_rls():
    import psycopg
    from psycopg import sql

    code, role = rls_check()
    assert role == "rls_user"
    probes = {
        f"qa_probe_{kind}_{uuid.uuid4().hex[:8]}": kind
        for kind in ("plain", "superuser", "bypassrls")
    }
    attributes = {
        "plain": "NOSUPERUSER NOBYPASSRLS",
        "superuser": "SUPERUSER",
        "bypassrls": "BYPASSRLS",
    }
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        try:
            for name, kind in probes.items():
                conn.execute(
                    sql.SQL("CREATE ROLE {} " + attributes[kind]).format(
                        sql.Identifier(name)
                    )
                )
            results = {
                kind: subprocess.run(
                    [sys.executable, "-c", code, name],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                for name, kind in probes.items()
            }
        finally:
            for name in probes:
                conn.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name))
                )
    assert results["plain"].returncode == 0, results["plain"].stderr
    for kind in ("superuser", "bypassrls"):
        assert results[kind].returncode != 0
        assert "stop the round" in results[kind].stderr
