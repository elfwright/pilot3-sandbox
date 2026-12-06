"""The QA playbook's flows in .forge/qa.md: the cache, isolation and no-secret-value checks.

The playbook's shell and Python snippets are run as written where that needs no live stack.
"""

import json
import logging
import os
import re
import subprocess
import sys
import uuid

import pytest

from orchestrator.tests.test_qa_profile import QA, between

COMPOSED = QA.index("<!-- forge-composed: start")
FLOW_2 = between("### 2. ", "### 3. ")
FLOW_5 = between("### 5. ", "### 6. ")
FLOW_6 = between("### 6. ", "<!-- forge-composed: start")


async def test_cache_flow_reads_only_a_new_creative_once_it_has_settled(caplog):
    from orchestrator.poller import poll_once

    class Client:
        async def start_workflow(self, *_args, **_kwargs):
            return None

    async def pending():
        return ["$id"]

    caplog.set_level(logging.INFO, logger="orchestrator")
    await poll_once(Client(), pending, "q")
    create = FLOW_5.index(
        """-H "Authorization: Bearer test-local-user" -H "Content-Type: application/json" \\"""
    )
    # The wait greps the log it tails, for the line the poller writes on starting `tag-$id`.
    started = FLOW_5.index(
        f"until grep -q '{caplog.messages[0]}' /tmp/poller.log; do sleep 1; done"
    )
    tail = re.search(r"tail -n (\d+) (\S+);", FLOW_5[started:]).groups()
    assert tail == ("100", "/tmp/poller.log")
    tagged = FLOW_5.index("SELECT status FROM creatives WHERE id = %s")
    read = FLOW_5.index("http://localhost:8082/v1/creatives/$id")
    assert create < started < tagged < read
    assert FLOW_5.count("/v1/creatives/$id") == 1
    assert FLOW_5.index("`X-Cache: miss`", read) < FLOW_5.index("`X-Cache: hit`", read)
    assert "Never use a creative flow 4 already read" in FLOW_5


@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="needs DATABASE_URL")
def test_cache_flow_settle_wait_that_runs_out_fails_and_prints_the_workers_log_tail(
    tmp_path,
):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    block = next(
        b
        for b in re.findall(r"```bash\n(.*?)```", FLOW_5, re.DOTALL)
        if "SELECT status FROM creatives" in b
    )
    # Step 2 as written, with the logs moved to tmp_path.
    command = re.sub(r"^   ", "", block, flags=re.MULTILINE)
    for part in ("poller", "worker"):
        command = command.replace(f"/tmp/{part}.log", str(tmp_path / f"{part}.log"))
    # Only the pending run's status wait, which is meant to run out, is cut to 1 s. Every other
    # wait keeps the playbook's own limit and ends as soon as it reads its answer.
    runs_out, cut = re.subn(
        r"\btimeout \d+ (?=\.venv/bin/python )", "timeout 1 ", command
    )
    assert cut == 1
    runs_out = runs_out.replace(".venv/bin/python", sys.executable)
    as_written = command.replace(".venv/bin/python", sys.executable)
    creative = str(uuid.uuid4())
    (tmp_path / "poller.log").write_text(f"started tag-{creative}\n")
    lines = [f"log line {n:03}" for n in range(1, 151)]
    (tmp_path / "worker.log").write_text("\n".join(lines) + "\n")
    name = f"qa_probe_{uuid.uuid4().hex[:8]}"
    schema = sql.Identifier(name)
    env = {
        **os.environ,
        "id": creative,
        "DATABASE_URL": make_conninfo(
            os.environ["DATABASE_URL"], options=f"-c search_path={name}"
        ),
    }

    def settle(command: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-c", command],
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=150,
        )

    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        try:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            conn.execute(
                sql.SQL(
                    "CREATE TABLE {}.creatives (id uuid PRIMARY KEY, status text NOT NULL)"
                ).format(schema)
            )
            conn.execute(
                sql.SQL("INSERT INTO {}.creatives VALUES (%s, 'pending')").format(
                    schema
                ),
                (creative,),
            )
            pending = settle(runs_out)
            conn.execute(
                sql.SQL("UPDATE {}.creatives SET status = 'tagged'").format(schema)
            )
            tagged = settle(as_written)
        finally:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(schema))
    assert pending.returncode != 0
    assert pending.stdout.startswith(f"creative {creative}: still pending"), (
        pending.stdout
    )
    # One line naming the creative, then the worker log's last 100 lines.
    assert pending.stdout.splitlines()[1:] == lines[-100:]
    assert (tagged.returncode, tagged.stdout) == (0, "tagged\n"), tagged.stderr


def test_isolation_flow_checks_both_directions():
    other_list = FLOW_6.index(
        "`GET /v1/creatives` with `test-qa-other-user` returns `[]`"
    )
    other_adds = FLOW_6.index(
        'other=$(curl -s -H "Authorization: Bearer test-qa-other-user"'
    )
    local_list = FLOW_6.index(
        """-H "Authorization: Bearer test-local-user" http://localhost:8082/v1/creatives \\\n"""
    )
    local_get = FLOW_6.index(
        """-H "Authorization: Bearer test-local-user" http://localhost:8082/v1/creatives/$other"""
    )
    assert other_list < other_adds < local_list < local_get
    assert "`test-local-user` gets `404` on its id" in FLOW_6
    # The list check, run as written, prints `[]` where the list holds nothing for the id.
    check = re.search(r"\| \.venv/bin/python -c '([^']*)' \"\$other\"", FLOW_6)[1]

    def listed(creatives) -> str:
        return subprocess.run(
            [sys.executable, "-c", check, "other-id"],
            input=json.dumps(creatives),
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout

    assert listed([{"id": "local-id"}]) == "[]\n"
    assert listed([{"id": "local-id"}, {"id": "other-id"}]) == '[{"id": "other-id"}]\n'
    assert "`test-local-user`'s list holds nothing for it: `[]`" in FLOW_6


def test_qa_states_the_no_secret_value_rule_outside_the_composed_block():
    assert QA.index("Never print, echo or screenshot a secret's value.") < COMPOSED
    # The wrong-password alert is read in the page, while the username field still holds a secret.
    assert "Read it by its text in the page, not from a screenshot" in FLOW_2
