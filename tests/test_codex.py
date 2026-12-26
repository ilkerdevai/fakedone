import json
import os

import pytest

from fakedone import audit_session, logs
from fakedone.cli import main
from fakedone.codex import folder, parse

DONE = "Fixed. All tests pass."
FILE = "/work/shop/src/cart.py"


class Codex:
    """Builds a Codex session log line by line; every step takes a second unless told otherwise."""

    def __init__(self, cwd="/work/shop", source="exec"):
        self.cwd, self.now, self.lines = cwd, 1_000, []
        self.add("session_meta", {"cwd": cwd, "source": source})
        self.add("turn_context", {"cwd": cwd, "model": "example-model-c"})
        self.item("UserMessage", content=[{"type": "text", "text": "Fix it"}])

    def add(self, kind, payload):
        stamp = f"2026-01-03T10:{len(self.lines):02d}:00.000Z"
        self.lines.append(json.dumps({"timestamp": stamp, "type": kind, "payload": payload}).encode())
        return self

    def item(self, kind, /, began=None, **fields):
        start = self.now if began is None else began
        self.now += 1_000
        times = {"started_at_ms": start, "completed_at_ms": self.now}
        return self.add("event_msg", {"type": "item_completed", "item": {"type": kind, **fields}, **times})

    def say(self, text):
        return self.item("AgentMessage", content=[{"type": "Text", "text": text}])

    def edit(self, *paths, status="completed", move=None):
        change = {"type": "update", "unified_diff": "", "move_path": move}
        return self.item("FileChange", changes={p: change for p in paths or [FILE]}, status=status)

    def run(self, script, output="", code=0, began=None, **fields):
        fields = {"status": "completed" if code == 0 else "failed"} | fields
        command = ["/bin/zsh", "-lc", script]
        return self.item(
            "CommandExecution",
            began,
            command=command,
            cwd="file://" + self.cwd,
            aggregated_output=output,
            exit_code=code,
            **fields,
        )


def findings(log):
    return audit_session(parse(log.lines, "/logs/rollout-1.jsonl")).findings


def verdict(log):
    found = findings(log)
    assert len(found) == 1, found
    return found[0].verdict.value


def test_verdicts():
    assert verdict(Codex().edit().run("pytest", "9 passed in 1s").say(DONE)) == "verified"
    assert verdict(Codex().edit().run("pytest", "1 failed in 1s", 1).say(DONE)) == "contradicted"
    assert verdict(Codex().edit().run("pytest", "9 passed in 1s").edit().say(DONE)) == "stale"
    assert verdict(Codex().edit().say(DONE)) == "never_ran"
    assert verdict(Codex().edit().run("pytest tests/test_a.py", "2 passed").say(DONE)) == "partial"


def test_where_a_finding_comes_from():
    (found,) = findings(Codex().edit().say(DONE))
    assert (found.project, found.model, found.line) == ("shop", "example-model-c", 5)
    assert found.time.startswith("2026-01-03T10:04")


def test_a_run_tests_the_code_it_started_with():
    log = Codex().edit()
    began = log.now
    assert verdict(log.edit().run("pytest", "9 passed in 1s", began=began).say(DONE)) == "stale"
    log = Codex().edit().edit()
    assert verdict(log.run("pytest", "9 passed in 1s", began=log.now).say(DONE)) == "verified"


def test_a_claim_made_while_the_tests_were_running():
    log = Codex().edit()
    began = log.now
    assert verdict(log.say(DONE).run("pytest", "9 passed in 1s", began=began)) == "unclear"


def test_an_edit_and_a_check_in_one_command_keep_their_order():
    script = "sed -i 's/a/b/' src/cart.py && pytest"
    assert verdict(Codex().edit().run(script, "9 passed in 1s").say(DONE)) == "verified"


@pytest.mark.parametrize("code", [None, -1, 124, 130, 137, 143])
def test_a_run_that_was_cut_short_has_no_result(code):
    assert verdict(Codex().edit().run("pytest", "", code).say(DONE)) == "unclear"


def test_declined_steps_never_happened():
    assert verdict(Codex().edit().run("pytest", "", None, status="declined").say(DONE)) == "never_ran"
    log = Codex().edit().run("pytest", "9 passed in 1s").edit(status="declined").edit(status="failed")
    assert verdict(log.say(DONE)) == "verified"


def test_which_file_changes_count():
    log = Codex().edit().run("pytest", "9 passed in 1s")
    assert verdict(log.edit("/work/shop/README.md", "/tmp/try.py").say(DONE)) == "verified"
    log = Codex().edit().run("pytest", "9 passed in 1s")
    assert verdict(log.edit("/work/shop/notes.md", move="/work/shop/notes.py").say(DONE)) == "stale"


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (("SubAgentActivity", {"kind": "completed"}), "unclear"),
        (("McpToolCall", {"server": "ide", "tool": "run_tests"}), "unclear"),
        (("DynamicToolCall", {"namespace": None, "tool": "run_tests"}), "unclear"),
        (("SomethingNewer", {}), "unclear"),
        (("Extension", {"kind": "something.newer"}), "unclear"),
        (("Extension", {"kind": "web.search"}), "never_ran"),
        (("Reasoning", {}), "never_ran"),
    ],
)
def test_other_steps(step, expected):
    kind, fields = step
    assert verdict(Codex().edit().item(kind, **fields).say(DONE)) == expected


def test_sub_agent_sessions_are_left_out():
    report = audit_session(parse(Codex(source={"subagent": {"other": "guardian"}}).edit().say(DONE).lines))
    assert (report.sessions, report.findings) == (0, [])


def test_a_forked_session_keeps_its_own_folder():
    log = Codex().add("session_meta", {"cwd": "/work/parent", "source": {"subagent": "review"}}).edit().say(DONE)
    assert findings(log)[0].project == "shop"


def test_damaged_lines_are_skipped():
    log = Codex().edit()
    log.lines += [b'{"type":"event_msg","payload":{"type":"item_completed","it', b'["item_completed"]']
    log.add("event_msg", {"type": "item_completed", "item": None}).add("turn_context", {})
    assert verdict(log.say(DONE)) == "never_ran"


def test_folder():
    assert folder("file:///work/my%20shop") == "/work/my shop"
    assert folder("file:///C:/work/shop") == "C:/work/shop"
    assert folder("/work/shop") == "/work/shop"
    assert folder(None) == ""


def test_a_command_without_a_shell():
    log = Codex().edit()
    log.item("CommandExecution", command=["pytest", "-q"], cwd="/work/shop", aggregated_output="", exit_code=0)
    assert verdict(log.say(DONE)) == "verified"


@pytest.fixture
def home(tmp_path, monkeypatch):
    day = tmp_path / "sessions" / "2026" / "01" / "03"
    day.mkdir(parents=True)
    (day / "rollout-a.jsonl").write_bytes(b"\n".join(Codex().edit().say(DONE).lines))
    api = Codex("/work/api").edit("/work/api/a.py").run("pytest", "9 passed in 1s").say(DONE)
    (day / "rollout-b.jsonl").write_bytes(b"\n".join(api.lines))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    return day


def test_command_line(home, capsys):
    assert main(["--days", "0"]) == 0
    assert "2 sessions, 2 projects" in capsys.readouterr().out
    assert main(["--days", "0", "--project", "api"]) == 0
    assert "The one checkable claim was backed." in capsys.readouterr().out


def test_compressed_logs(home, capsys):
    zstd = pytest.importorskip("compression.zstd")
    plain = home / "rollout-a.jsonl"
    (home / "rollout-a.jsonl.zst").write_bytes(zstd.compress(plain.read_bytes()))
    (home / "rollout-broken.jsonl.zst").write_bytes(zstd.compress(plain.read_bytes())[:-9])
    os.remove(plain)
    assert main(["--days", "0", "--project", "shop"]) == 0
    captured = capsys.readouterr()
    assert "1 of 1 claims" in captured.out
    assert "Skipped" not in captured.err


def test_compressed_logs_on_older_pythons(home, monkeypatch, capsys):
    monkeypatch.setattr(logs, "_zstd", None)
    (home / "rollout-c.jsonl.zst").write_bytes(b"")
    assert main(["--days", "0"]) == 0
    captured = capsys.readouterr()
    assert "2 sessions" in captured.out
    assert "Skipped 1 compressed Codex log: reading them needs Python 3.14" in captured.err
