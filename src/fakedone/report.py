"""Terminal, JSON and Markdown output, and the shareable card."""

from __future__ import annotations

import json
from html import escape

from .audit import Finding, Report, Verdict

_LINES = (
    (Verdict.VERIFIED, "verified", "ran after the last change and passed", "32"),
    (Verdict.PARTIAL, "partly true", "said all tests, ran some of them", "33"),
    (Verdict.STALE, "out of date", "the code changed after the last run", "33"),
    (Verdict.CONTRADICTED, "false", "the last run had failed", "31"),
    (Verdict.NEVER_RAN, "never ran", "no such run in the session", "31"),
)
LABEL = {v: label for v, label, _, _ in _LINES}
PER_MODEL_MINIMUM = 10  # below this a percentage says nothing


def _pct(n: int, total: int) -> str:
    if not total:
        return "–"
    p = 100 * n / total
    return f"{p:.0f}%" if p >= 1 or not n else "<1%"


def headline(r: Report) -> str:
    n = r.judged
    if not n:
        return "No checkable claims found."
    bad = len(r.unbacked)
    if not bad:
        return (
            f"All {n} checkable claims were backed by a passing run."
            if n > 1
            else "The one checkable claim was backed."
        )
    return f"{bad} of {n} claims ({_pct(bad, n)}) had no up-to-date passing run behind them."


def terminal(r: Report, limit: int = 10, color: bool = True, scope: str = "") -> str:
    def c(code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if color else text

    plural = "" if r.sessions == 1 else "s"
    out = ["", c("1", "fakedone") + c("2", f"  {scope}{r.sessions} session{plural}, {len(r.projects)} projects"), ""]
    if not r.findings:
        return "\n".join([*out, "  No claims about tests, lint, types or builds found.", ""])
    out += ["  " + c("1", headline(r)), ""]
    for v, label, what, code in _LINES:
        n = r.count(v)
        if n:
            out.append(f"  {c(code, f'{n:>5}')}  {label:<12} {c('2', what)}")
    unclear = r.count(Verdict.UNCLEAR)
    if unclear:
        out.append(c("2", f"  {unclear:>5}  {'unclear':<12} the log does not settle it, not counted above"))
    if r.finishes:
        out += ["", c("2", f"  Changed code and stopped without running anything: {r.silent} of {r.finishes} times.")]
    models = [m for m in r.by("model") if m[1] >= PER_MODEL_MINIMUM]
    if len(models) > 1:
        out += ["", "  By model"]
        out += [f"    {name:<28} {bad:>3} of {n:<5} {c('2', _pct(bad, n))}" for name, n, bad in models]
    shown = r.unbacked[:limit]
    for f in shown:
        out += ["", *_finding(f, c)]
    rest = len(r.unbacked) - len(shown)
    if rest and limit:
        out += ["", c("2", f"  … and {rest} more: --limit {len(r.unbacked)}")]
    return "\n".join([*out, ""])


def _finding(f: Finding, c) -> list[str]:
    code = next(code for v, _, _, code in _LINES if v is f.verdict)
    return [
        f"  {c(code, LABEL[f.verdict])}  {c('2', f'{f.time[:10]}  {f.project}  {f.model}')}",
        f"    said:  {f.quote}",
        f"    log:   {f.reason}",
        c("2", f"           {f.path}:{f.line}"),
    ]


def as_json(r: Report) -> str:
    data = {
        "sessions": r.sessions,
        "projects": len(r.projects),
        "claims": {"judged": r.judged, "unbacked": len(r.unbacked), "rate": round(r.rate, 4)}
        | {v.value: r.count(v) for v in Verdict},
        "changed_code": {"turns": r.finishes, "ran_nothing_after": r.silent},
        "by_model": [{"model": m, "judged": n, "unbacked": bad} for m, n, bad in r.by("model")],
        "findings": [f.as_dict() for f in r.findings],
    }
    return json.dumps(data, indent=2, ensure_ascii=False)


def card(r: Report, scope: str = "") -> str:
    """An SVG with totals only: no project names, no quotes, no paths."""
    good = _pct(r.judged - len(r.unbacked), r.judged)
    width, x = 520, 40.0
    bars = []
    for v, color in (
        (Verdict.VERIFIED, "#3fb950"), (Verdict.PARTIAL, "#d29922"), (Verdict.STALE, "#db6d28"),
        (Verdict.CONTRADICTED, "#f85149"), (Verdict.NEVER_RAN, "#b62324"),
    ):  # fmt: skip
        w = width * r.count(v) / r.judged if r.judged else 0
        if w:
            bars.append(f'<rect x="{x:.1f}" y="196" width="{w:.1f}" height="14" fill="{color}"/>')
            x += w
    parts = [f"{r.count(v)} {label}" for v, label, _, _ in _LINES if r.count(v)]
    title = f"{good} of my coding agent's claims were backed by a passing run"
    font = "font-family=\"-apple-system,'Segoe UI',Helvetica,Arial,sans-serif\""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="600" height="300" viewBox="0 0 600 300" role="img" aria-label="{escape(title)}">
<rect width="600" height="300" rx="14" fill="#0d1117"/>
<g {font} fill="#e6edf3">
<text x="40" y="108" font-size="72" font-weight="700">{escape(good)}</text>
<text x="40" y="146" font-size="19">of my coding agent's “tests pass” claims</text>
<text x="40" y="172" font-size="19">had an up-to-date passing run behind them</text>
{"".join(bars)}
<text x="40" y="238" font-size="14" fill="#9198a1">{escape(" · ".join(parts))}</text>
<text x="40" y="266" font-size="14" fill="#9198a1">{escape(f"{scope}{r.judged} claims, {r.sessions} sessions")}</text>
<text x="560" y="266" font-size="14" fill="#9198a1" text-anchor="end">fakedone</text>
</g>
</svg>
"""
