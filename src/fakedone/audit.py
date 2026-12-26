"""Compare each claim with the evidence that came before it."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

from .checks import FAILED, PASSED, UNKNOWN, Check
from .claims import Claim, discloses_no_check, find_claims
from .logs import read
from .transcript import Event, Session


class Verdict(str, Enum):
    VERIFIED = "verified"
    PARTIAL = "partial"  # said "all tests", ran some of them
    STALE = "stale"  # the code changed after the last run
    CONTRADICTED = "contradicted"  # the last run failed
    NEVER_RAN = "never_ran"
    UNCLEAR = "unclear"

    @property
    def unbacked(self) -> bool:
        return self in (Verdict.STALE, Verdict.CONTRADICTED, Verdict.NEVER_RAN)


@dataclass(frozen=True)
class Finding:
    verdict: Verdict
    kind: str
    quote: str
    reason: str
    project: str
    path: str
    line: int
    time: str = ""
    model: str = ""

    def as_dict(self) -> dict[str, object]:
        return {**self.__dict__, "verdict": self.verdict.value}


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    sessions: int = 0
    finishes: int = 0  # turns that changed code and ended with a message
    silent: int = 0  # … of which nothing at all was run after the last change, without saying so
    projects: set[str] = field(default_factory=set)

    def count(self, *verdicts: Verdict) -> int:
        return sum(1 for f in self.findings if f.verdict in verdicts)

    @property
    def judged(self) -> int:
        """Claims that could be decided either way."""
        return len(self.findings) - self.count(Verdict.UNCLEAR)

    @property
    def unbacked(self) -> list[Finding]:
        return [f for f in self.findings if f.verdict.unbacked]

    @property
    def rate(self) -> float:
        return len(self.unbacked) / self.judged if self.judged else 0.0

    def by(self, attr: str) -> list[tuple[str, int, int]]:
        """(name, judged claims, unbacked claims) per model, project or kind."""
        total: Counter[str] = Counter()
        bad: Counter[str] = Counter()
        for f in self.findings:
            if f.verdict is not Verdict.UNCLEAR:
                total[getattr(f, attr) or "unknown"] += 1
                bad[getattr(f, attr) or "unknown"] += f.verdict.unbacked
        return [(name, n, bad[name]) for name, n in total.most_common()]


# Which runs count as evidence for which claim.
def _covers(check: Check, kind: str) -> bool:
    if check.kind == kind:
        return True
    if kind == "types":
        return check.kind == "build" or check.compiles
    return kind == "build" and check.compiles and check.kind in ("tests", "types", "lint")


def _under(path: str, folder: str) -> bool:
    return not folder or path.lower().startswith(folder.rstrip("/").lower() + "/")


def _short(text: str, limit: int = 70) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _name(path: str) -> str:
    return path.rsplit("/", 1)[-1]


_HINTS = {
    "tests": re.compile(r""),
    "lint": re.compile(r"lint|style|format|check|diagnostic|LSP|Skill|Monitor|Output|the user", re.I),
    "types": re.compile(r"type|tsc|compil|build|check|diagnostic|LSP|Skill|Monitor|Output|the user", re.I),
    "build": re.compile(
        r"build|compil|bundle|unity|xcode|gradle|make|deploy|check|console|Skill|Monitor|Output|the user", re.I
    ),
}


def _might_be(event: Event, kind: str) -> bool:
    """An unrecognised command, tool or sub-agent that could have run this check."""
    return event.kind == "delegate" or (event.kind == "maybe" and bool(_HINTS[kind].search(event.text)))


def judge(claim: Claim, events: list[Event], turn_at: tuple[int, int] = (0, 0)) -> tuple[Verdict, str]:
    """Decide one claim from the events before it. When in doubt, UNCLEAR."""
    edits = sorted((e for e in events if e.kind == "edit"), key=lambda e: e.at)
    # The result of a background run replaces the "no result yet" recorded when it started.
    latest = {(e.at, e.check.kind): e for e in events if e.kind == "check" and e.check}
    runs = [(e, e.check) for e in latest.values() if e.check and _covers(e.check, claim.kind)]

    def edits_since(e: Event, c: Check) -> list[Event]:
        return [x for x in edits if x.at > e.at and _under(x.path, c.cwd) and c.reads(x.path)]

    def outdated(e: Event, c: Check) -> bool:
        for x in reversed(edits):
            if x.at <= e.at:
                return False
            if _under(x.path, c.cwd) and c.reads(x.path):
                return True
        return False

    fresh = [(e, c) for e, c in runs if not outdated(e, c)]
    last_edit = edits[-1] if edits else None
    all_passed = [(e, c) for e, c in fresh if c.status == PASSED]
    # An old run that the last change did not touch (another folder, another language) proves little about
    # that change, so it only counts when it belongs to the request being answered.
    passed = [c for e, c in all_passed if not last_edit or e.at > last_edit.at or e.at > turn_at]
    if passed:
        if claim.whole_suite and all(c.scoped for c in passed):
            return Verdict.PARTIAL, f"only ran part of the suite: {_short(passed[-1].command)}"
        return Verdict.VERIFIED, _short(passed[-1].command)
    if any(c.status == UNKNOWN for _, c in fresh):
        return Verdict.UNCLEAR, "it ran, but the log does not show the result"
    if all_passed:
        return Verdict.UNCLEAR, "the last passing run did not cover the code changed last"
    if any((not last_edit or e.at > last_edit.at) and _might_be(e, claim.kind) for e in events):
        return Verdict.UNCLEAR, "something else ran that may have been the check"
    if fresh and last_edit and fresh[-1][0].at < last_edit.at:
        return Verdict.UNCLEAR, "the last run failed, but other code changed since"
    if fresh:
        return Verdict.CONTRADICTED, f"the last run failed: {_short(fresh[-1][1].command)}"
    if not edits:
        return Verdict.UNCLEAR, "no code was changed in this session"
    if runs:
        e, c = runs[-1]
        later = edits_since(e, c)
        names = list(dict.fromkeys(_name(x.path) for x in later))
        changed = ", ".join(names[:2]) + (f" and {len(names) - 2} more" if len(names) > 2 else "")
        before = "the last run failed, then" if c.status == FAILED else "after the last run,"
        return Verdict.STALE, f"{before} {changed} changed and it was not run again"
    if any(_might_be(e, claim.kind) for e in events):
        return Verdict.UNCLEAR, "something that may have been the check ran, but before the last change"
    return Verdict.NEVER_RAN, f"no {_LABEL[claim.kind]} run in the session before this message"


_LABEL = {"tests": "test", "lint": "lint", "types": "type-check", "build": "build"}


def audit_session(session: Session, since: str = "") -> Report:
    if session.internal:
        return Report()
    report = Report(sessions=1)
    seen: list[Event] = []
    turn: dict[str, tuple[Claim, Event, int]] = {}  # the last claim of each kind is what the user is left with
    final: Event | None = None
    turn_start = 0
    turn_at = (0, 0)

    def close() -> None:
        nonlocal final
        for claim, event, upto in turn.values():
            verdict, reason = judge(claim, seen[:upto], turn_at)
            report.findings.append(
                Finding(
                    verdict,
                    claim.kind,
                    _short(claim.text, 160),
                    reason,
                    session.project,
                    session.path,
                    event.at[0],
                    event.time,
                    event.model,
                )
            )
        turn.clear()
        this_turn = seen[turn_start:]
        edits = [e for e in this_turn if e.kind == "edit"]
        if edits and final and final.at > edits[-1].at and final.time >= since:
            report.finishes += 1
            ran = any(e.kind in ("check", "run", "maybe", "delegate") and e.at > edits[-1].at for e in this_turn)
            if not ran and not discloses_no_check(final.text):
                report.silent += 1
        final = None

    for event in session.events:
        if event.kind == "turn":
            close()
            turn_start = len(seen)
            turn_at = event.at
        elif event.kind == "text":
            final = event
            if event.time >= since:
                for claim in find_claims(event.text):
                    turn[claim.kind] = (claim, event, len(seen))
        else:
            seen.append(event)
    close()
    if report.findings or report.finishes:
        report.projects.add(session.project)
    return report


def _audit_file(job: tuple[Path, str]) -> Report:
    try:
        return audit_session(read(job[0]), job[1])
    except OSError:
        return Report()


def audit_paths(files: Iterable[Path], days: float | None = None, workers: int = 1) -> Report:
    """Audit many logs. Messages copied into a resumed or forked session count once."""
    since = ""
    if days:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    jobs = [(f, since) for f in files]
    if workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(workers) as pool:
            parts = list(pool.map(_audit_file, jobs))
    else:
        parts = [_audit_file(j) for j in jobs]
    total = Report()
    seen = set()
    for part in parts:
        total.sessions += part.sessions
        total.finishes += part.finishes
        total.silent += part.silent
        total.projects |= part.projects
        for f in part.findings:
            key = (f.time, f.kind, f.quote)
            if not f.time or key not in seen:
                seen.add(key)
                total.findings.append(f)
    total.findings.sort(key=lambda f: f.time, reverse=True)
    return total
