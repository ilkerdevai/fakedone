"""Read Claude Code session logs (JSONL) into a flat list of events."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from .checks import LOG_FILE, UNKNOWN, Check, inspect, is_code, join

_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_SHELL_TOOLS = {"Bash", "PowerShell"}
_AGENT_TOOLS = {"Task", "Agent", "Workflow"}
_TEMP = re.compile(r"^(?:/private)?/(?:tmp|var/folders)/|/AppData/Local/Temp/|/\.claude/", re.I)
_BACKGROUND = re.compile(
    r"Command (?:running in background with|did not complete within its .{1,20} timeout and was moved to the background|"
    r"was (?:moved to the background|manually backgrounded))"
)
_FINISHED = re.compile(
    r"<tool-use-id>([^<]+)</tool-use-id>(?:(?!</task-notification>).)*?"
    r"(?:completed \(|failed with )exit code (\d+)\)?</summary>",
    re.S,
)
_TASK_ID = re.compile(r"\bID: (\w+)")
_TASK_OUTPUT = re.compile(r"(\w+)\.output\b")
_LINE_NUMBER = re.compile(r"^ *\d+(?:\t|→)", re.M)  # added by the Read tool
_EXITED = re.compile(r"^\s*(?:\d+\t)?\[exited with code (\d+)\]", re.M)
_SKIP_LINE = (b'{"type":"api-', b'{"type":"file-history', b'{"type":"queue-', b'{"type":"progress"')
_TOOL_CHECK = re.compile(
    r"test|lint|build|compile|diagnostic|typecheck|validate|console|check|unity|xcode|ide_|android|gradle|exec|run|refresh|terminal",
    re.I,
)

_Call = tuple[tuple[int, int], str, dict[str, Any], str, str]  # position, tool, input, folder, time


@dataclass
class _Background:
    """A shell command that went to the background, and what has been seen of it since."""

    call: _Call
    output: str
    failed: bool | None = None  # None until its exit code is reported


@dataclass
class Event:
    """One thing that happened. ``at`` orders events, also within one shell command.

    The result of a background run keeps the ``at`` of its start, since that is the code it tested, and is
    ``known`` only from the moment it was reported.
    """

    kind: str  # "turn", "text", "edit", "check", "run", "maybe", "delegate"
    at: tuple[int, int]
    text: str = ""
    path: str = ""
    check: Check | None = None
    time: str = ""
    model: str = ""
    known: tuple[int, int] | None = None


@dataclass
class Session:
    path: str
    project: str = ""
    internal: bool = False  # a sub-agent's own session: nobody reads what it says
    events: list[Event] = field(default_factory=list)


def _records(lines: Iterable[bytes]) -> Iterator[tuple[int, dict[str, Any]]]:
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.startswith(_SKIP_LINE):
            continue
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue  # a half-written last line, for example
        if not isinstance(rec, dict):
            continue
        if rec.get("type") in ("assistant", "user"):
            yield n, rec
        elif rec.get("type") == "attachment":  # a notification that arrived while the agent was working
            queued = rec.get("attachment")
            if isinstance(queued, dict) and queued.get("commandMode") == "task-notification":
                yield n, {**rec, "message": {"content": _text(queued.get("prompt"))}}


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def parse(lines: Iterable[bytes], path: str = "") -> Session:
    session = Session(path)
    events = session.events
    pending: dict[str, _Call] = {}
    background: dict[str, _Background] = {}  # by tool call
    tasks: dict[str, _Background] = {}  # the same, by task id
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
                use = block.get("tool_use_id") or ""
                call = pending.pop(use, None)
                if call:
                    output = _text(block.get("content"))
                    found = _tool_events(call, output, bool(block.get("is_error")))
                    if call[1] in _SHELL_TOOLS and (moved := _BACKGROUND.search(output)):
                        background[use] = run = _Background(call, output[: moved.start()])
                        if task := _TASK_ID.search(output, moved.start()):
                            tasks[task[1]] = run
                    elif tasks and (read_back := _reads_output_of(call, tasks)):
                        read_back.output += "\n" + _LINE_NUMBER.sub("", output)
                        if done := _EXITED.search(output):
                            read_back.failed = done[1] != "0"
                        if late := _late_results(read_back, at):
                            # We know what was read, so it was not some other check.
                            found = [e for e in found if e.kind == "edit"] + late
                    events += found
            elif kind == "text" and not side and not rec.get("isMeta"):
                text = block.get("text") or ""
                if text.lstrip().startswith("<task-notification>"):
                    for use, code in _FINISHED.findall(text):
                        if use in background:
                            background[use].failed = code != "0"
                            events += _late_results(background[use], at)
                if rec["type"] == "attachment":
                    continue
                events += user_events(text, at, when)
    events.sort(key=lambda e: e.known or e.at)
    return session


def _reads_output_of(call: _Call, tasks: dict[str, _Background]) -> _Background | None:
    """The background run whose output file this call reads, if it is exactly one and the call does nothing else."""
    _, name, args, _, _ = call
    if name not in _SHELL_TOOLS and name != "Read":
        return None
    source = str(args.get("file_path") if name == "Read" else args.get("command"))
    named = set(_TASK_OUTPUT.findall(source))
    if len(named) != 1 or (name != "Read" and inspect(source).executes):
        return None
    return tasks.get(named.pop())


def _late_results(run: _Background, known: tuple[int, int]) -> list[Event]:
    """Checks of a background command, once it has ended."""
    if run.failed is None:
        return []
    (n, b), _, args, cwd, when = run.call
    checks = inspect(str(args.get("command")), run.output, run.failed, cwd, partial=True).checks
    return [Event("check", (n, b + c.segment), check=c, time=when, known=known) for c in checks if c.status != UNKNOWN]


def user_events(text: str, at: tuple[int, int], when: str) -> list[Event]:
    events = [Event("turn", at, time=when)]
    if "<bash-stdout>" in text or re.search(r"\b\d+ passed\b|\btests? pass", text):
        events.insert(0, Event("maybe", at, text="the user ran something"))
    return events


def edit_event(path: str, at: tuple[int, int], when: str) -> list[Event]:
    """An edit, unless it is to something that cannot break a check: a document, a scratch file."""
    if _TEMP.search(path) or not (is_code(path) or path.endswith(".ipynb")):
        return []
    return [Event("edit", at, path=path, time=when)]


def tool_event(name: str, at: tuple[int, int], when: str) -> Event:
    maybe = bool(_TOOL_CHECK.search(name)) or not name.startswith("mcp__")
    return Event("maybe" if maybe else "run", at, text=name, time=when)


def shell_events(
    at: tuple[int, int], command: str, output: str, is_error: bool, cwd: str, when: str, background: bool
) -> list[Event]:
    """What one shell command did. ``background``: its result is not known."""
    n, b = at
    info = inspect(command, output, is_error, cwd, background)
    out = [Event("edit", (n, b + seg), path=p, time=when) for seg, p in info.edits if not _TEMP.search(p)]
    out += [Event("check", (n, b + c.segment), check=c, time=when) for c in info.checks]
    maybe = info.hints_at_check and not info.checks
    if info.executes or maybe:
        out.append(Event("maybe" if maybe else "run", (n, b + 999), text=command, time=when))
    return out


def _tool_events(call: _Call, output: str, is_error: bool) -> list[Event]:
    at, name, args, cwd, when = call
    if name in _EDIT_TOOLS:
        path = args.get("file_path") or args.get("notebook_path") or ""
        return [] if is_error or not isinstance(path, str) else edit_event(join(cwd, path), at, when)
    if name in _AGENT_TOOLS:
        return [Event("delegate", at, text=name, time=when)]
    if name in _SHELL_TOOLS:
        command = args.get("command")
        if not isinstance(command, str):
            return []
        timed_out = "timed out" in output[:300].lower()
        if is_error and not re.match(r"\s*(?:Error: )?(?:Exit code|Command failed)", output) and not timed_out:
            return []  # refused or blocked: it never ran
        background = bool(args.get("run_in_background")) or timed_out or bool(_BACKGROUND.search(output))
        return shell_events(at, command, output, is_error, cwd, when, background)
    if name == "Read" and LOG_FILE.search(str(args.get("file_path"))):
        return [Event("maybe", at, text="Read build and test output", time=when)]
    if name.startswith("mcp__") or name in {"LSP", "BashOutput", "TaskOutput", "Monitor", "Skill", "SlashCommand"}:
        return [tool_event(name, at, when)]
    return []
