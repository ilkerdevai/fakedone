"""Command line: ``fakedone``."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .audit import Report, audit_paths
from .demo import demo_report
from .logs import default_roots, find_logs, folder_of, readable
from .report import as_json, card, terminal


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fakedone",
        description="Check your coding agent's 'tests pass' claims against what its session logs show it ran. "
        "Reads Claude Code and Codex logs on this machine; nothing leaves it.",
    )
    p.add_argument(
        "paths", nargs="*", type=Path, help="log files or folders (default: everything Claude Code and Codex keep)"
    )
    p.add_argument("-d", "--days", type=float, default=30, help="how far back to look (default: 30, 0 for everything)")
    p.add_argument("-p", "--project", metavar="TEXT", help="only sessions whose folder name contains TEXT")
    p.add_argument("-n", "--limit", type=int, default=5, help="how many findings to list (default: 5)")
    p.add_argument("--json", action="store_true", help="print everything as JSON")
    p.add_argument("--card", type=Path, metavar="FILE.svg", help="write a shareable card with totals only")
    p.add_argument(
        "--fail-over", type=float, metavar="RATE", help="exit 1 if more than this share is unbacked, e.g. 0.05"
    )
    p.add_argument("--demo", action="store_true", help="run on built-in example sessions")
    p.add_argument("--version", action="version", version=f"fakedone {__version__}")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8" and hasattr(
            stream, "reconfigure"
        ):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    scope = ""
    if args.demo:
        report: Report = demo_report()
        scope = "demo · "
    else:
        missing = [str(p) for p in args.paths if not p.exists()]
        if missing:
            print(f"error: not found: {', '.join(missing)}", file=sys.stderr)
            return 2
        roots = args.paths or default_roots()
        if not roots:
            print(
                "error: no logs found in ~/.claude/projects or ~/.codex/sessions. Pass a path, or try --demo.",
                file=sys.stderr,
            )
            return 2
        files = find_logs(roots, args.days or None)
        if args.project:
            files = [f for f in files if args.project.lower() in folder_of(f).lower()]
        packed = len(files)
        files = [f for f in files if readable(f)]
        packed -= len(files)
        if packed:
            print(
                f"Skipped {packed} compressed Codex log{'s' * (packed != 1)}: reading them needs Python 3.14 or newer, "
                "for example: uvx --python 3.14 fakedone",
                file=sys.stderr,
            )
        size = sum(f.stat().st_size for f in files if f.exists())
        workers = min(4, os.cpu_count() or 1) if size > 100_000_000 else 1
        if size > 500_000_000 and sys.stderr.isatty():
            print(f"Reading {len(files)} sessions ({size / 1e9:.1f} GB)…", file=sys.stderr)
        report = audit_paths(files, args.days or None, workers)
        scope = f"last {args.days:g} days · " if args.days else "all time · "

    if args.card:
        args.card.write_text(card(report, scope), encoding="utf-8")
    if args.json:
        print(as_json(report))
    else:
        color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        print(terminal(report, args.limit, color, scope))
        if args.card:
            print(f"  Card written to {args.card}\n")
    return 1 if args.fail_over is not None and report.rate > args.fail_over else 0
