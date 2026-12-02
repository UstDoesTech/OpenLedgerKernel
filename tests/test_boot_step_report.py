"""Each boot step on the API machine says on the console how it went (report.sh).

The AWS machine has no SSH key and no SSM, so "Get system log" is the only view in. Output the units wrote
to the console did not show there, so a failing role or schema step left nothing to read. `report.sh` writes
to the kernel log, which always reaches the console, and keeps the step's own exit status.
"""
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ROOT / "infra" / "modules" / "api-boot" / "files"
SCRIPT = FILES / "report.sh"


def run(tmp_path, *command):
    sink = tmp_path / "sink"
    sink.touch()
    done = subprocess.run(["bash", str(SCRIPT), *command], capture_output=True, text=True, env={**os.environ, "LEDGER_REPORT_SINK": str(sink)})
    return done, sink.read_text()


def test_a_step_that_works_says_so_and_prints_what_it_printed(tmp_path):
    done, sink = run(tmp_path, "pull", "bash", "-c", "echo hello")
    assert done.returncode == 0 and "hello" in done.stdout
    assert sink == "<3>ledger-api: step pull ok\n"


def test_a_step_that_fails_keeps_its_status_and_says_why(tmp_path):
    done, sink = run(tmp_path, "migrate", "bash", "-c", "echo 'connection refused' >&2; exit 7")
    assert done.returncode == 7
    assert "<3>ledger-api: step migrate failed with status 7" in sink
    assert "<3>ledger-api: migrate: connection refused" in sink


def test_only_the_last_six_lines_are_reported_and_each_is_cut_short(tmp_path):
    done, sink = run(tmp_path, "role", "bash", "-c", "for i in 1 2 3 4 5 6 7 8; do echo line$i; done; printf 'x%.0s' $(seq 1 500); echo; exit 1")
    lines = [line for line in sink.splitlines() if line.startswith("<3>ledger-api: role: ")]
    assert len(lines) == 6
    assert "line3" not in sink and "line4" in sink
    assert all(len(line) <= len("<3>ledger-api: role: ") + 300 for line in lines)


def test_addresses_passwords_and_tokens_are_hidden(tmp_path):
    text = "postgres://app:hunter2@db.example:5432/x password=hunter2 token: abc123 Authorization: Bearer abc123 key=abc123"
    done, sink = run(tmp_path, "migrate", "bash", "-c", f"echo '{text}' >&2; exit 1")
    assert "hunter2" not in sink and "abc123" not in sink and "db.example" not in sink
    assert "[address hidden]" in sink and "[hidden]" in sink


def test_a_missing_sink_cannot_change_the_result(tmp_path):
    done = subprocess.run(["bash", str(SCRIPT), "pull", "true"], capture_output=True, text=True, env={**os.environ, "LEDGER_REPORT_SINK": str(tmp_path / "no" / "such" / "dir")})
    assert done.returncode == 0


def test_every_step_in_the_api_units_that_can_fail_goes_through_it():
    for name in ["ledger-api", "ledger-api-migrate", "ledger-api-managed-role"]:
        text = (FILES / (name + ".service.tpl")).read_text()
        for line in text.splitlines():
            if re.match(r"ExecStartPre=/", line) or (line.startswith("ExecStart=") and name != "ledger-api"):
                assert line.split("=", 1)[1].startswith("/opt/ledger-api/report.sh "), (name, line[:80])


def test_the_long_running_api_is_not_wrapped_because_that_would_hide_its_output_until_it_stops():
    text = (FILES / "ledger-api.service.tpl").read_text()
    assert re.search(r"^ExecStart=/usr/bin/docker run ", text, re.M)


def test_the_module_writes_the_script_to_the_machine():
    main = (ROOT / "infra" / "modules" / "api-boot" / "main.tf").read_text()
    assert 'files/report.sh' in main and '"/opt/ledger-api/report.sh"' in main
