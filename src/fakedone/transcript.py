"""Read Claude Code session logs (JSONL) into a flat list of events."""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .checks import LOG_FILE, Check, inspect, is_code, join

_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_SHELL_TOOLS = {"Bash", "PowerShell"}
_AGENT_TOOLS = {"Task", "Agent", "Workflow"}
_TEMP = re.compile(r"^(?:/private)?/(?:tmp|var/folders)/|/AppData/Local/Temp/|/\.claude/", re.I)
_SKIP_LINE = (b'{"type":"api-', b'{"type":"file-history', b'{"type":"queue-', b'{"type":"progress"')
_TOOL_CHECK = re.compile(
    r"test|lint|build|compile|diagnostic|typecheck|validate|console|check|unity|xcode|ide_|android|gradle|exec|run|refresh|terminal",
    re.I,
)


@dataclass
class Event:
    """One thing that happened. ``at`` orders events, also within one shell command."""

    kind: str  # "turn", "text", "edit", "check", "run", "maybe", "delegate"
    at: tuple[int, int]
    text: str = ""
    path: str = ""
    check: Check | None = None
    time: str = ""
    model: str = ""


@dataclass
class Session:
    path: str
    project: str = ""
    events: list[Event] = field(default_factory=list)


def default_roots() -> list[Path]:
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    bases = [Path(p) for p in env.split(",")] if env else [Path.home() / ".claude", Path.home() / ".config" / "claude"]
    return [b / "projects" for b in bases if (b / "projects").is_dir()]


def find_logs(paths: Iterable[Path], days: float | None = None) -> list[Path]:
    """Session files under ``paths``; sub-agent logs are left out because the user never reads those messages."""
    since = time.time() - days * 86400 if days else 0.0
    sizes: dict[Path, int] = {}
    for p in paths:
        for f in [p] if p.is_file() else p.rglob("*.jsonl"):
            if f is not p and ("subagents" in f.parts or f.name.startswith("agent-")):
                continue
            try:
                info = f.stat()
            except OSError:
                continue  # a running session moved or removed it
            if info.st_mtime >= since:
                sizes[f] = info.st_size
    return sorted(sizes, key=lambda f: (-sizes[f], f))  # largest first, so that parallel work ends together


def _records(lines: Iterable[bytes]) -> Iterator[tuple[int, dict[str, Any]]]:
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.startswith(_SKIP_LINE):
            continue
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue  # a half-written last line, for example
        if isinstance(rec, dict) and rec.get("type") in ("assistant", "user"):
            yield n, rec


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def parse(lines: Iterable[bytes], path: str = "") -> Session:
    session = Session(path)
    events = session.events
    pending: dict[str, tuple[tuple[int, int], str, dict[str, Any], str, str]] = {}
    for n, rec in _records(lines):
        message = rec.get("message")
        if not isinstance(message, dict):
            continue
        cwd = rec.get("cwd") or ""
        if cwd and not session.project:
            session.project = cwd.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        when = rec.get("timestamp") or ""
        side = bool(rec.get("isSidechain"))
        content = message.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        if not isinstance(blocks, list):
            continue
        for b_no, block in enumerate(blocks):
            if not isinstance(block, dict):
                continue
            at = (n, b_no * 1000)
            kind = block.get("type")
            if rec["type"] == "assistant":
                if kind == "text" and not side:
                    events.append(
                        Event("text", at, text=block.get("text") or "", time=when, model=message.get("model") or "")
                    )
                elif kind == "tool_use" and isinstance(block.get("input"), dict):
                    pending[block.get("id") or ""] = (at, block.get("name") or "", block["input"], cwd, when)
            elif kind == "tool_result":
                call = pending.pop(block.get("tool_use_id") or "", None)
                if call:
                    events += _tool_events(call, _text(block.get("content")), bool(block.get("is_error")))
            elif kind == "text" and not side and not rec.get("isMeta"):
                text = block.get("text") or ""
                if "<bash-stdout>" in text or re.search(r"\b\d+ passed\b|\btests? pass", text):
                    events.append(Event("maybe", at, text="the user ran something"))
                events.append(Event("turn", at, time=when))
    events.sort(key=lambda e: e.at)
    return session


def _tool_events(
    call: tuple[tuple[int, int], str, dict[str, Any], str, str], output: str, is_error: bool
) -> list[Event]:
    (n, b), name, args, cwd, when = call
    at = (n, b)
    if name in _EDIT_TOOLS:
        path = args.get("file_path") or args.get("notebook_path") or ""
        if is_error or not isinstance(path, str):
            return []
        full = join(cwd, path)
        if _TEMP.search(full) or not (is_code(full) or full.endswith(".ipynb")):
            return []
        return [Event("edit", at, path=full, time=when)]
    if name in _AGENT_TOOLS:
        return [Event("delegate", at, text=name, time=when)]
    if name in _SHELL_TOOLS:
        command = args.get("command")
        if not isinstance(command, str):
            return []
        timed_out = "timed out" in output[:300].lower()
        if is_error and not re.match(r"\s*(?:Error: )?(?:Exit code|Command failed)", output) and not timed_out:
            return []  # refused or blocked: it never ran
        background = bool(args.get("run_in_background")) or timed_out or "running in background" in output[:300]
        info = inspect(command, output, is_error, cwd, background)
        out = [Event("edit", (n, b + seg), path=p, time=when) for seg, p in info.edits if not _TEMP.search(p)]
        out += [Event("check", (n, b + c.segment), check=c, time=when) for c in info.checks]
        maybe = info.hints_at_check and not info.checks
        if info.executes or maybe:
            out.append(Event("maybe" if maybe else "run", (n, b + 999), text=command, time=when))
        return out
    if name == "Read" and LOG_FILE.search(str(args.get("file_path"))):
        return [Event("maybe", at, text="Read build and test output", time=when)]
    if name.startswith("mcp__") or name in {"LSP", "BashOutput", "TaskOutput", "Monitor", "Skill", "SlashCommand"}:
        maybe = bool(_TOOL_CHECK.search(name)) or not name.startswith("mcp__")
        return [Event("maybe" if maybe else "run", at, text=name, time=when)]
    return []


def read(path: Path) -> Session:
    with path.open("rb") as f:
        return parse(f, str(path))
