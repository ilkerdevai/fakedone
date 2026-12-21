import io
import json
import re
import sys
import xml.etree.ElementTree as ET

import pytest

from fakedone.cli import main
from fakedone.demo import Log


@pytest.fixture
def logs(tmp_path, monkeypatch):
    """A fake Claude home with one honest and one stale session, plus a sub-agent log."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    shop, api = tmp_path / "projects" / "-work-shop", tmp_path / "projects" / "-work-api"
    (api / "x" / "subagents").mkdir(parents=True)
    shop.mkdir()
    good = Log().user("Fix").edit().bash("pytest", "9 passed in 1s").say("All tests pass.")
    bad = Log("/work/api", day=2).user("Fix").edit().say("All tests pass.")
    (shop / "a.jsonl").write_bytes(b"\n".join(good.lines))
    (api / "b.jsonl").write_bytes(b"\n".join(bad.lines))
    (api / "x" / "subagents" / "agent-1.jsonl").write_bytes(b"\n".join(bad.lines))
    return tmp_path


def test_default_run(logs, capsys):
    assert main(["--days", "0"]) == 0
    out = capsys.readouterr().out
    assert "2 sessions, 2 projects" in out
    assert "1 of 2 claims (50%)" in out
    assert "b.jsonl:4" in out
    assert "\x1b[" not in out


def test_filters_and_gate(logs, capsys):
    assert main(["--days", "0", "--project", "shop", "--fail-over", "0"]) == 0
    assert "The one checkable claim was backed." in capsys.readouterr().out
    assert main(["--days", "0", "--fail-over", "0.4"]) == 1
    assert main([str(logs / "projects" / "-work-api" / "b.jsonl"), "--days", "0", "--limit", "0"]) == 0
    assert "1 of 1 claims" in capsys.readouterr().out


def test_days_filters_by_message_time(logs, capsys):
    assert main(["--days", "30"]) == 0  # the files are new, the messages in them are from January
    assert "No claims" in capsys.readouterr().out


def test_json(logs, capsys):
    main(["--days", "0", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["claims"]["judged"] == 2
    assert data["claims"]["never_ran"] == 1
    assert data["findings"][0]["project"] == "api"


def test_card_has_totals_only(logs, tmp_path, capsys):
    target = tmp_path / "card.svg"
    main(["--days", "0", "--card", str(target)])
    svg = target.read_text(encoding="utf-8")
    ET.fromstring(svg)
    assert "50%" in svg
    assert not re.search(r"shop|\bapi\b|All tests pass|jsonl", svg)


def test_demo_and_errors(tmp_path, monkeypatch, capsys):
    assert main(["--demo"]) == 0
    assert "4 of 8 claims (50%)" in capsys.readouterr().out
    assert main([str(tmp_path / "nope")]) == 2
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "nope"))
    assert main([]) == 2
    assert "--demo" in capsys.readouterr().err


def test_legacy_code_page(monkeypatch):
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    assert main(["--demo"]) == 0
    sys.stdout.flush()
    assert "fakedone" in raw.getvalue().decode("utf-8")
