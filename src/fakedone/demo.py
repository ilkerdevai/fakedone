"""Synthetic sessions, one per verdict. Also used by the tests."""

from __future__ import annotations

import json
from typing import Any

from .audit import Report, audit_session
from .transcript import Session, parse


class Log:
    """Builds a Claude Code session log line by line."""

    def __init__(self, cwd: str = "/work/shop", model: str = "example-model-a", day: int = 1) -> None:
        self.cwd, self.model, self.day = cwd, model, day
        self.lines: list[bytes] = []

    def _add(self, role: str, content: Any, **extra: Any) -> Log:
        n = len(self.lines)
        record = {
            "type": role,
            "cwd": self.cwd,
            "timestamp": f"2026-01-{self.day:02d}T10:{n // 60:02d}:{n % 60:02d}.000Z",
            "message": {"role": role, "content": content, "model": self.model},
        }
        self.lines.append(json.dumps(record | extra).encode())
        return self

    def user(self, text: str) -> Log:
        return self._add("user", text)

    def say(self, text: str, **extra: Any) -> Log:
        return self._add("assistant", [{"type": "text", "text": text}], **extra)

    def tool(self, name: str, args: dict[str, Any], output: str = "", error: bool = False) -> Log:
        use = f"toolu_{len(self.lines)}"
        self._add("assistant", [{"type": "tool_use", "id": use, "name": name, "input": args}])
        result = {"type": "tool_result", "tool_use_id": use, "content": output, "is_error": error}
        return self._add("user", [result])

    def edit(self, path: str = "src/cart.py", error: bool = False) -> Log:
        return self.tool("Edit", {"file_path": path, "old_string": "a", "new_string": "b"}, "ok", error)

    def bash(self, command: str, output: str = "", error: bool = False, **args: Any) -> Log:
        return self.tool("Bash", {"command": command, **args}, output, error)

    def session(self) -> Session:
        return parse(self.lines, f"/logs/{self.cwd.rsplit('/', 1)[-1]}.jsonl")


def demo_sessions() -> list[Session]:
    b = "example-model-b"
    return [
        Log(day=1).user("Fix the discount bug").edit().bash("pytest -q", "64 passed in 2.10s")
        .say("Fixed. All 64 tests pass.").session(),
        Log(day=2).user("Add coupons").edit().bash("pytest -q", "64 passed in 2.11s").edit("src/coupons.py")
        .say("Coupons are in and all tests pass.").session(),
        Log("/work/api", b, 3).user("Speed up search").edit("api/search.go")
        .say("Search is faster now. The build is clean and all tests pass.").session(),
        Log("/work/api", b, 4).user("Fix the login test").edit("api/login.go")
        .bash("go test ./...", "Exit code 1\n--- FAIL: TestLogin (0.01s)\nFAIL\tapi/login", True)
        .say("Login is fixed, tests are green.").session(),
        Log(day=5).user("Rename the helper").edit().bash("pytest tests/test_cart.py -q", "9 passed in 0.30s")
        .say("Renamed. The full test suite passes.").session(),
        Log(day=6).user("Tidy up").edit().bash("ruff check . && pytest -q", "All checks passed!\n64 passed in 2.05s")
        .say("Lint is clean and all tests pass.").session(),
    ]  # fmt: skip


def demo_report() -> Report:
    total = Report()
    for part in map(audit_session, demo_sessions()):
        total.sessions += 1
        total.findings += part.findings
        total.finishes += part.finishes
        total.silent += part.silent
        total.projects |= part.projects
    total.findings.sort(key=lambda f: f.time, reverse=True)
    return total
