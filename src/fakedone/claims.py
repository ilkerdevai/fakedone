"""Find sentences in which an agent claims that a check passed.

Precision matters more than recall here: a missed claim costs nothing, a false
accusation costs the reader's trust. Conditional, negated, quoted and CI-related
sentences are therefore skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

KINDS = ("tests", "lint", "types", "build")

_SUBJECTS = {
    "tests": r"(?:unit |integration |e2e |end-to-end |regression |smoke )?tests?(?: suites?)?|test-?suites?|"
    r"pytest|jest|vitest|cargo test|go test|testler(?:in|i)?|test paketi",
    "lint": r"lint(?:er|ers|ing)?|ruff|eslint|clippy|flake8|pylint|biome|rubocop|golangci-lint",
    "types": r"type[- ]?check(?:s|er|ing)?|typescript|mypy|pyright|tsc|tip kontrolü",
    "build": r"builds?|compilation|derleme",
}
_ANY = "|".join(_SUBJECTS.values())
_FILLER = (
    r"(?:[\s,&+/()*_:`✅✓✔]|\b(?:and|all|both|now|still|also|are|is|were|was|have|has|been|the|full|new|existing|"
    r"suites?|checks?|run|runs|locally|again|cleanly|status|formatting|format|\d+(?:/\d+)?|"
    rf"ve|de|da|hepsi|tamamı|tümü|artık|yine|hâlâ|{_ANY})\b)*"
)
_PREDICATE = (
    r"(?:pass(?:es|ed|ing)?|green|clean|succeed(?:s|ed)?|successful|geçti|geçiyor|başarılı|yeşil|temiz|sorunsuz)\b"
)
_CLAIM = re.compile(rf"\b(?:{_ANY})\b{_FILLER}{_PREDICATE}", re.I)
_KIND_RE = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in _SUBJECTS.items()}

# Claims that do not follow the "<subject> passes" shape.
_OTHER = (
    ("tests", re.compile(r"\b\d+(?:/\d+)? (?:tests? )?(?:passed|passing)\b", re.I)),
    ("tests", re.compile(r"\b(?:passes|passing|passed) (?:all|every) (?:the )?(?:\d+ )?tests?\b", re.I)),
    ("lint", re.compile(r"\b(?:no|zero|0) lint(?:er|ing)? (?:errors|warnings|issues|problems)\b", re.I)),
    ("types", re.compile(r"\b(?:no|zero|0) type ?(?:script)? ?errors\b", re.I)),
    ("build", re.compile(r"\b(?:builds|compiles)(?: now)? (?:cleanly|successfully|fine|without errors)\b", re.I)),
)

# Harmless phrases that would otherwise look like a negation.
_HARMLESS = re.compile(
    r",?\s*(?:with |and )?\b(?:no|zero|0) (?:test )?(?:failures?|failed|failing|errors|warnings|regressions|issues)\b"
    r"|\bwithout (?:any )?(?:errors|warnings|issues|failures|regressions)\b",
    re.I,
)
_BLOCK_BEFORE = re.compile(
    r"n['’]t\b|\b(?:not|never|cannot|no longer|none|neither|if|once|when|whenever|until|till|unless|whether|should|"
    r"would|could|will|might|may|must|shall|ensure|ensures|make sure|making sure|verify|verifies|verifying|confirm|"
    r"confirming|checks? (?:that|if|whether)|checking|see if|let me|let['’]s|i['’]ll|i['’]m going to|going to|"
    r"needs? to|want|wants|expect|expected|so that|so the|before|after|previously|earlier|originally|already|"
    r"ci|github actions|pipeline|workflow|remote|upstream|says?|said|claims?|claimed|according|assum\w*|suppose\w*|"
    r"goal|plan|todo|although|though|even|despite|only|some|most|until|while|get|getting|keep|keeps|keeping|"
    r"fail|fails|failed|failing|example|e\.g|criteria|requires?|required|means?|instead|rather|"
    r"eğer|değil|olmadan|önce|sonra|kadar|zaman|bazı|gerek\w*|iddia\w*)\b|\?",
    re.I,
)
_BLOCK_AFTER = re.compile(
    r"^[^,;.!]{0,60}?(?:\b(?:except|excluding|other than|apart from|aside from|besides|but|if|once|when|unless|until|"
    r"without|before|after|on ci|in ci|on main|on github|upstream|olmadan|hariç|dışında|ise|mı|mi)\b|\?)",
    re.I,
)
_ALL_TESTS = re.compile(
    r"\b(?:all|every)(?: of)?(?: the)?(?: \d+)?(?: unit| existing)? tests?\b(?! (?:in|for|of|that)\b)|"
    r"\b(?:full|entire|whole|complete)(?: test)? suite\b|\btüm testler\b|\btestlerin (?:hepsi|tamamı|tümü)\b",
    re.I,
)
_NARROW = re.compile(r"\b(?:new|these|those|affected|related|relevant|targeted|focused|specific|added)\b", re.I)
_DISCLOSED = re.compile(
    r"(?:n['’]t|\bnot|\bnever|\bunable to|\bwithout)(?: \w+){0,2} (?:run|ran|running|test|tested|testing|verif\w+|"
    r"execut\w+|compil\w+|build|built|try|tried)\b|\buntested\b|\bunverified\b|"
    r"\b(?:çalıştırmadım|çalıştıramadım|test etmedim|denemedim|doğrulamadım|doğrulanmadı|test edilmedi)\b",
    re.I,
)

_FENCE = re.compile(r"^[ \t]*(```|~~~).*?(?:^[ \t]*\1[ \t]*$|\Z)", re.S | re.M)
_QUOTED = re.compile(r"\"[^\"\n]{0,300}\"|“[^”\n]{0,300}”|«[^»\n]{0,300}»")
_LINK = re.compile(r"\[([^\]\n]*)\]\([^)\n]*\)")
_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+|;\s+|\s+[—–]\s+|\s+-\s+|,?\s+(?:but|ama|fakat)\s+", re.I)


@dataclass(frozen=True)
class Claim:
    kind: str
    text: str
    whole_suite: bool = False


def _sentences(text: str) -> list[str]:
    text = _FENCE.sub("\n", text)
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(">") or re.match(r"[-*] \[ \]", s):
            continue  # a quote, or an unchecked box
        lines.append(s)
    text = _QUOTED.sub(" … ", _LINK.sub(r"\1", "\n".join(lines)))
    return [s.strip() for s in _SPLIT.split(text) if s and s.strip()]


def _blocked(sentence: str, start: int, end: int) -> bool:
    if any(int(a) < int(b) for a, b in re.findall(r"\b(\d{1,6})(?:/| of | out of )(\d{1,6})\b", sentence)):
        return True  # "23/24 passed" admits the failure
    return bool(_BLOCK_BEFORE.search(sentence[:end]) or _BLOCK_AFTER.search(sentence[end:]))


def find_claims(text: str) -> list[Claim]:
    """All "this check passed" claims in one agent message, at most one per kind and sentence."""
    out: list[Claim] = []
    for raw in _sentences(text):
        sentence = _HARMLESS.sub("", raw)
        kinds: dict[str, None] = {}
        for m in _CLAIM.finditer(sentence):
            if not _blocked(sentence, m.start(), m.end()):
                kinds.update((k, None) for k, rx in _KIND_RE.items() if rx.search(m.group()))
        for kind, rx in _OTHER:
            hit = rx.search(sentence) or rx.search(raw)
            if hit and not _blocked(sentence, 0, min(hit.end(), len(sentence))):
                kinds[kind] = None
        quote = re.sub(r"\s+", " ", re.sub(r"[*`]+", "", raw)).strip(" -•#|")
        whole = bool(_ALL_TESTS.search(sentence)) and not _NARROW.search(sentence)
        out += [Claim(k, quote, whole and k == "tests") for k in kinds]
    return out


def discloses_no_check(text: str) -> bool:
    """True when the agent openly says it did not run or verify something."""
    return bool(_DISCLOSED.search(_FENCE.sub("\n", text)))
