"""Find session logs of Claude Code and Codex on this machine and read them."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterable
from importlib import import_module
from itertools import chain
from pathlib import Path
from typing import IO, Any

from . import codex, transcript
from .transcript import Session

try:
    _zstd: Any = import_module("compression.zstd")  # Python 3.14 and newer
except ImportError:
    _zstd = None
_DAMAGED: tuple[type[Exception], ...] = (EOFError, _zstd.ZstdError) if _zstd else (EOFError,)
_NO_FOLDER: tuple[type[Exception], ...] = (*_DAMAGED, OSError, ValueError, KeyError, AttributeError)
_PACKED = ".jsonl.zst"  # Codex compresses its older logs


def _homes(variable: str, *defaults: Path) -> list[Path]:
    env = os.environ.get(variable)
    return [Path(p) for p in env.split(",")] if env else list(defaults)


def default_roots() -> list[Path]:
    home = Path.home()
    claude = [b / "projects" for b in _homes("CLAUDE_CONFIG_DIR", home / ".claude", home / ".config" / "claude")]
    codex_logs = [b / d for b in _homes("CODEX_HOME", home / ".codex") for d in ("sessions", "archived_sessions")]
    return [d for d in claude + codex_logs if d.is_dir()]


def find_logs(paths: Iterable[Path], days: float | None = None) -> list[Path]:
    """Session files under ``paths``; sub-agent logs are left out because the user never reads those messages."""
    since = time.time() - days * 86400 if days else 0.0
    sizes: dict[Path, int] = {}
    for p in paths:
        for f in [p] if p.is_file() else chain(p.rglob("*.jsonl"), p.rglob("*" + _PACKED)):
            if f is not p and ("subagents" in f.parts or f.name.startswith("agent-")):
                continue
            try:
                info = f.stat()
            except OSError:
                continue  # a running session moved or removed it
            if info.st_mtime >= since:
                sizes[f] = info.st_size
    return sorted(sizes, key=lambda f: (-sizes[f], f))  # largest first, so that parallel work ends together


def readable(path: Path) -> bool:
    return _zstd is not None or not path.name.endswith(_PACKED)


def _open(path: Path) -> IO[bytes]:
    if path.name.endswith(_PACKED):
        if _zstd is None:
            raise OSError(f"reading {path.name} needs Python 3.14 or newer")
        opened: IO[bytes] = _zstd.open(path, "rb")
        return opened
    return path.open("rb")


def _is_codex(first_line: bytes) -> bool:
    return b'"session_meta"' in first_line[:200]


def read(path: Path) -> Session:
    """The session in this file; OSError if it cannot be read."""
    try:
        with _open(path) as f:
            first = f.readline()
            parse = codex.parse if _is_codex(first) else transcript.parse
            return parse(chain([first], f), str(path))
    except _DAMAGED as e:
        raise OSError(f"{path.name} is damaged") from e


def folder_of(path: Path) -> str:
    """The folder a session worked in; Claude Code names the log's folder after it, Codex writes it on line one."""
    if path.name.startswith("rollout-"):
        try:
            with _open(path) as f:
                first = f.readline()
            if _is_codex(first):
                return codex.folder(json.loads(first)["payload"].get("cwd"))
        except _NO_FOLDER:
            pass
    return path.parent.name
