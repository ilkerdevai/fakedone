"""Read Codex session logs (JSONL, from ``~/.codex/sessions``) into the same events as Claude Code logs.

Codex records every finished step as an ``item_completed`` event, with the command, its output and its exit code.
A step is written down when it ends, so a command that ran alongside others can appear after later work.
"""

from __future__ import annotations

import json
import re
import shlex
from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import replace
from typing import Any
from urllib.parse import unquote, urlsplit

from .transcript import Event, Session, edit_event, shell_events, tool_event, user_events

_WANTED = (b'"item_completed"', b'"session_meta"', b'"turn_context"')
_SHELL_FLAG = re.compile(r"-\w*c|-command|/c", re.I)  # bash -lc "…", powershell -Command "…", cmd /c "…"
_KILLED = {None, -1, 124, 130, 137, 143}  # never started, timed out or interrupted: no result either way
_NEUTRAL = {
    "Reasoning",
    "Plan",
    "HookPrompt",
    "FunctionCallOutput",
    "WebSearch",
    "ImageView",
    "ImageGeneration",
    "EnteredReviewMode",
    "ExitedReviewMode",
    "ContextCompaction",
}
_NEUTRAL_EXTENSIONS = {"web.search", "clock.sleep"}


def folder(uri: Any) -> str:
    """``file:///work/my%20shop`` or a plain path, as a plain path."""
    if not isinstance(uri, str):
        return ""
    if not uri.startswith("file:"):
        return uri
    path = unquote(urlsplit(uri).path)
    return path[1:] if re.match(r"/[A-Za-z]:", path) else path


def _script(command: Any) -> str:
    words = [str(w) for w in command] if isinstance(command, list) else [str(command or "")]
    if len(words) > 2 and _SHELL_FLAG.fullmatch(words[-2]):
        return words[-1]
    return shlex.join(words) if len(words) > 1 else words[0]


def _text(content: Any) -> str:
    return "\n".join(str(c.get("text") or "") for c in content or [] if isinstance(c, dict))


def parse(lines: Iterable[bytes], path: str = "") -> Session:
    session = Session(path)
    model = ""
    ended: list[int] = []  # when each step so far ended, and the line that says so
    ended_line: list[int] = []
    seen_meta = False
    for n, line in enumerate(lines, 1):
        if not any(w in line for w in _WANTED):
            continue
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue  # a half-written last line, for example
        payload = rec.get("payload") if isinstance(rec, dict) else None
        if not isinstance(payload, dict):
            continue
        if rec.get("type") == "session_meta" and not seen_meta:
            seen_meta = True  # a forked session repeats the one it came from
            session.project = folder(payload.get("cwd")).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            source = payload.get("source")
            session.internal = isinstance(source, dict) and ("subagent" in source or "internal" in source)
        elif rec.get("type") == "turn_context":
            model = str(payload.get("model") or model)
        elif payload.get("type") == "item_completed" and isinstance(payload.get("item"), dict):
            began = payload.get("started_at_ms")
            k = bisect_right(ended, began) if isinstance(began, int) else len(ended)
            # Right after the last step that had ended when this one began; unique, and in order of completion.
            start = (ended_line[k - 1] if k else 0, n * 1000)
            session.events += _item_events(payload["item"], start, n, rec.get("timestamp") or "", model)
            now = payload.get("completed_at_ms")
            ended.append(max(now if isinstance(now, int) else 0, ended[-1] if ended else 0))
            ended_line.append(n)
    session.events.sort(key=lambda e: e.known or e.at)
    return session


def _item_events(item: dict[str, Any], start: tuple[int, int], n: int, when: str, model: str) -> list[Event]:
    kind, at = item.get("type"), (n, 0)
    if kind == "AgentMessage":
        return [Event("text", at, text=_text(item.get("content")), time=when, model=model)]
    if kind == "UserMessage":
        return user_events(_text(item.get("content")), at, when)
    if kind == "CommandExecution":
        if item.get("status") == "declined":
            return []
        code = item.get("exit_code")
        output = str(item.get("aggregated_output") or "")
        cwd = folder(item.get("cwd"))
        script = _script(item.get("command"))
        # Until it ended, all there was to see is that it was running.
        running = [replace(e, known=start) for e in shell_events(start, script, "", False, cwd, when, True) if e.check]
        found = shell_events(start, script, output, bool(code), cwd, when, code in _KILLED)
        return running + [replace(e, known=at) for e in found]
    if kind == "FileChange":
        changes = item.get("changes")
        if item.get("status") in ("failed", "declined") or not isinstance(changes, dict):
            return []
        moved = [c.get("move_path") for c in changes.values() if isinstance(c, dict)]
        return [e for p in [*changes, *moved] if p for e in edit_event(folder(p), at, when)]
    if kind in ("McpToolCall", "DynamicToolCall"):
        name = f"mcp__{item.get('server') or item.get('namespace') or 'codex'}__{item.get('tool')}"
        return [tool_event(name, at, when)]
    if kind in _NEUTRAL or (kind == "Extension" and item.get("kind") in _NEUTRAL_EXTENSIONS):
        return []
    return [Event("delegate", at, text=str(kind), time=when)]  # a sub-agent, or something newer than this code
