"""Recognise test, lint, type-check and build runs in shell commands and read their result."""

from __future__ import annotations

import os.path
import posixpath
import re
from dataclasses import dataclass

PASSED, FAILED, UNKNOWN = "passed", "failed", "unknown"

_JS_FLAGS = r"(?: (?:--filter|--workspace|--prefix|--cwd|--dir|-w|-F|-C|workspace)[ =]\S+| --?\S+)*"
_JS = rf"(?:npm|pnpm|yarn|bun){_JS_FLAGS}(?: run)?{_JS_FLAGS}"
_RUNNERS = {
    "tests": (
        r"(?:pytest|py\.test|tox|nox|jest|vitest|mocha|rspec|phpunit|pest|gotestsum|ctest|behave|bats|ginkgo)\b|"
        r"\bunittest\b|\b(?:cargo|go|dotnet|swift|flutter|dart|deno|mix|rails|rake|lake|sbt|stack|cabal|bazel|zig build|"
        r"playwright|composer|artisan|react-scripts|forge|hardhat|truffle|anchor|maestro|bun) (?:\S+ )*?(?:test|spec)\b|"
        r"\bcargo nextest\b|\bcypress run\b|\bmanage\.py test\b|\bnode (?:\S+ )*--test\b|"
        rf"\b{_JS} (?:t|tst|test|tests|e2e|spec|unit)(?:[:\-_]\S+)?(?=\s|$)|"
        r"\b(?:gradle|gradlew)\b.*\b(?:\w*[tT]est\w*|check|build)\b|\bmvnw?\b.*\b(?:test|verify|install|package)\b|"
        r"\bxcodebuild\b.*\btest\b|\b(?:make|just|task|turbo|nx|rush|invoke|inv)\b.*\btests?\b|"
        r"^(?:(?:(?:uv|poetry|pdm|hatch) run )?(?:\S*/)?(?:python[\d.]*|node|bash|sh|zsh|ruby|bun|tsx|npx tsx|deno run)\s+(?:-\S+\s+)*)?"
        r"\S*(?:run[-_]?tests?|(?:^|/|\s)tests?|tests?/\S+|\btest[-_]\S+|\S+_test|\S+\.test)\.(?:sh|py|js|mjs|cjs|ts|rb)\b"
    ),
    "lint": (
        r"\bruff (?:check|format .*--check)|\b(?:flake8|pylint|eslint|oxlint|golangci-lint|rubocop|shellcheck|stylelint|"
        r"swiftlint|ktlint|detekt|standardrb|clippy|hadolint|yamllint)\b|\bbiome (?:check|lint|ci)\b|"
        r"\b(?:prettier|black|gofmt|cargo fmt)\b.*(?:--check|-l\b)|\b(?:dart|flutter) analyze\b|\bgo vet\b|\bnext lint\b|"
        rf"\b{_JS} (?:lint|eslint)(?:[:\-_]\S+)?(?=\s|$)|\b(?:make|just|task|turbo|nx)\b.*\blint\b"
    ),
    "types": (
        r"\b(?:mypy|pyright|basedpyright|tsc|vue-tsc|svelte-check|tsgo)\b|\bty check\b|\bcargo check\b|"
        rf"\b{_JS} (?:type-?check|types|check-types|check:types|tsc)(?:[:\-_]\S+)?(?=\s|$)|"
        r"\b(?:make|just|task|turbo|nx)\b.*\btype-?check\b"
    ),
    "build": (
        r"\b(?:cargo|go|swift|flutter|dotnet|next|vite|docker|nuxt|astro|zig|bazel|turbo|nx|forge|expo|eas) "
        r"(?:\S+ )*?build\b|\bcmake --build\b|\bxcodebuild\b(?!.* test)|\b(?:gradle|gradlew)\b.*\b(?:assemble\w*|build|bundle\w*)\b|"
        r"\bmvnw?\b.*\b(?:compile|package|install|verify)\b|\bpython3? -m build\b|\b(?:webpack|esbuild|rollup|tsup)\b|"
        rf"\b{_JS} build(?:[:\-_]\S+)?(?=\s|$)|\b(?:make|just|task) (?:build|all)\b|^make\s*$"
    ),
}
_RUNNER_RE = {k: re.compile(v) for k, v in _RUNNERS.items()}
# One command that usually runs everything.
_EVERYTHING = re.compile(
    rf"\bpre-commit run\b|\b(?:tox|nox)\b|\b{_JS} (?:check|verify|validate|ci|precommit|prepush|qa)(?=\s|$)|"
    r"\b(?:make|just|task) (?:check|ci|verify|validate|all|qa)\b"
)
# Compiled languages: running the tests also proves that the code builds.
_COMPILES = re.compile(r"\b(?:cargo|go|swift|dotnet|flutter|gradle|gradlew|mvn|mvnw|xcodebuild|zig|bazel|sbt)\b")

_WEB = frozenset("js jsx mjs cjs ts tsx mts cts vue svelte astro graphql gql".split())
_STYLE = frozenset("css scss sass less html htm".split())
# Which source files a tool looks at: editing a .ts file does not outdate a pytest run.
_LANGS = (
    (
        r"\b(?:pytest|py\.test|tox|nox|unittest|manage\.py|python[\d.]*|ruff|flake8|pylint|black|mypy|(?:based)?pyright|ty)\b",
        frozenset("py pyi pyx ipynb html sql".split()),
    ),
    (r"\b(?:cargo|clippy)\b", frozenset(["rs", "proto"])),
    (r"\b(?:go (?:test|build|vet)|gotestsum|golangci-lint|ginkgo)\b", frozenset(["go", "s", "proto"])),
    (r"\b(?:swift|xcodebuild|swiftlint)\b", frozenset("swift m mm h c cc cpp".split())),
    (r"\b(?:flutter|dart)\b", frozenset(["dart", "kt", "swift", "java"])),
    (r"\bdotnet\b", frozenset(["cs", "fs"])),
    (r"\b(?:gradlew?|mvnw?)\b", frozenset("java kt kts scala groovy gradle".split())),
    (r"\b(?:rspec|rails|rake|rubocop)\b", frozenset(["rb", "html"])),
    (r"\b(?:phpunit|pest|artisan|composer)\b", frozenset(["php", "html"])),
    (
        r"\b(?:npm|npx|pnpm|yarn|bun|jest|vitest|mocha|tsc|vue-tsc|tsgo|eslint|oxlint|biome|node|next|vite|deno|playwright|cypress)\b",
        _WEB,
    ),
)
_LANG_RE = tuple((re.compile(rx), exts) for rx, exts in _LANGS)

_READ_ONLY = (
    "echo printf grep egrep fgrep rg ag cat less more head tail sed awk git gh glab ls tree find fd cp mv rm mkdir touch "
    "open code vim nano pkill kill ps export alias man diff tee wc sort uniq curl wget test [ which type command cd pwd "
    "pip pip3 pipx brew apt apt-get jq date sleep chmod chown source . true false set unset stat file du df env basename "
    "dirname realpath xxd shasum md5 zip unzip tar history"
).split()
_INSTALL = re.compile(
    r"^(?:npm|pnpm|yarn|bun|uv|poetry|cargo|go|gem|bundle|composer|conda|mamba)\s+"
    r"(?:install|i|add|remove|uninstall|update|upgrade|pip|get|mod|ci|lock|sync|init|publish|view|info|why)\b"
)
_NO_RUN = re.compile(
    r"--(?:version|help|collect-only|co|list|listTests|showConfig|init|no-run|dry-run)\b|\s-(?:h|V)\b|"
    r"\s-(?:version|list|showsdks|showdestinations|showBuildSettings)\b"
)
_PREFIX = re.compile(
    r"^(?:[({!]\s*|(?:if|then|do|else|while|time|nohup|sudo|exec)\s+|\w+=(?:'[^']*'|\"[^\"]*\"|\S*)\s+)+"
)
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?(?:^\s*\2\s*$|\Z)", re.S | re.M)
_WRITES = re.compile(r"\.write(?:_text|FileSync|File)?\(|open\([^)\n]*['\"][wa]\+?b?['\"]")
_REWINDS = re.compile(r"\bgit (?:stash|checkout|restore|reset|revert|apply|worktree|switch|bisect)\b")

CODE_EXT = frozenset(
    "py pyi pyx js jsx mjs cjs ts tsx mts cts vue svelte astro go rs java kt kts scala swift m mm c cc cpp cxx h hh hpp cs "
    "fs rb php ex exs erl clj cljs hs ml mli lua dart zig nim jl r sql sh bash zsh ps1 css scss sass less html htm sol "
    "graphql gql proto tf gradle cu asm s f90 pl pm groovy".split()
)
_FILE = r"[\w@%+=:,./~\-\[\]]+\.(?:" + "|".join(sorted(CODE_EXT, key=len, reverse=True)) + r")\b"
_REDIRECT = re.compile(rf"(?<![0-9&>])>{{1,2}}\s*['\"]?({_FILE})")
_FILE_RE = re.compile(_FILE)
_FILE_LITERAL = re.compile(rf"['\"]({_FILE})['\"]")


@dataclass(frozen=True)
class Check:
    kind: str
    status: str
    command: str
    cwd: str
    segment: int = 0
    scoped: bool = False  # only part of the suite: one file, -k, --filter …
    compiles: bool = False

    def reads(self, path: str) -> bool:
        """Could a change to this file alter the result?"""
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        for rx, exts in _LANG_RE:
            if rx.search(self.command):
                return ext in exts or (ext in _STYLE and exts is _WEB and self.kind in ("lint", "build"))
        return ext not in _STYLE or self.kind in ("lint", "build")


@dataclass(frozen=True)
class CommandInfo:
    checks: tuple[Check, ...] = ()
    edits: tuple[tuple[int, str], ...] = ()  # (segment, path) of code files the command rewrote
    executes: bool = False  # ran something beyond reading files and git
    hints_at_check: bool = False  # not recognised, but might have been a check


def is_code(path: str) -> bool:
    return os.path.splitext(path)[1].lstrip(".").lower() in CODE_EXT


def join(cwd: str, path: str) -> str:
    path = path.replace("\\", "/")
    cwd = cwd.replace("\\", "/")
    if path.startswith("~") or re.match(r"^(?:/|[A-Za-z]:/)", path):
        return posixpath.normpath(path)
    return posixpath.normpath(posixpath.join(cwd or ".", path))


def split_command(command: str) -> list[tuple[str, str]]:
    """Split a shell command into (segment, separator that follows it), respecting quotes."""
    text = _HEREDOC.sub(lambda m: f"<<{m.group(2)}{m.group(3)}\n", command).replace("\\\n", " ")
    out: list[tuple[str, str]] = []
    buf: list[str] = []
    quote = ""
    i = 0

    def flush(sep: str) -> None:
        seg = "".join(buf).strip()
        buf.clear()
        if seg and not seg.startswith("#"):
            out.append((seg, sep))
        elif out and sep not in ("\n", ""):
            out[-1] = (out[-1][0], sep)

    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                i += 1
                buf.append(text[i])
            elif ch == quote:
                quote = ""
        elif ch == "\\" and i + 1 < len(text):
            buf += [ch, text[i + 1]]
            i += 1
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif text[i : i + 2] in ("&&", "||"):
            flush(text[i : i + 2])
            i += 1
        elif ch in "|;\n":
            flush(ch)
        elif ch == "&" and text[i + 1 : i + 2] != ">" and (not buf or buf[-1] != ">"):
            flush("&")
        else:
            buf.append(ch)
        i += 1
    flush("")
    return out


# --- reading results -------------------------------------------------------------------------------------------------

# `dotnet test` prints its summary in the language of the machine. Wording from microsoft/vstest, where the
# outcome comes first and the number of failed tests second: "Başarılı!  - Başarısız:     0, Başarılı:    12, ...".
_DOTNET_PASSED = (
    r"^\s*(?:Başarılı|Úspěšné|Bestanden|Correctas|Réussi|Superato|成功|통과|Powodzenie|Aprovado|Пройден|已通过|已通過)"
    r"!\s*[-–—:]\D*0\D"
)
_DOTNET_FAILED = (
    r"^\s*(?:Başarısız|Neúspěšné|Fehler|Con error|Échoué|Non superato|失敗|실패|Niepowodzenie|Com falha|Не пройден|失败)"
    r"!\s*[-–—:]\D*[1-9]"
)
_FAIL_LINE = {
    "tests": re.compile(
        r"\b[1-9]\d* (?:tests? |specs? |examples? )?(?:failed|failing|failures?|errored)\b|\b[1-9]\d* errors? in \d|"
        r"\b(?:failures|failed|errors)[:=] ?[1-9]|^FAILED\b|^FAIL\b|^\s*--- FAIL|test result: FAILED|^FAILURES!|"
        r"\bTEST FAILED\b|\bBUILD FAIL(?:ED|URE)\b|^# fail [1-9]|Some tests failed|^[.sxX]*[FE][.sxXFE]*\s+\[\s*\d+%\]|"
        r"\bno tests ran\b|\bNo tests found\b|^error: could not compile|^E\s{2,}\w*(?:Error|assert)|^\s*[✗✘❌✖]|"
        r"^\s*\[FAIL(?:ED)?\]|" + _DOTNET_FAILED,
        re.I,
    ),
    "lint": re.compile(
        r"^Found [1-9]\d* errors?|\b[1-9]\d* (?:problems?|errors?|offenses?|violations?|issues found)\b|would reformat|"
        r"^error(?:\[\w+\])?:",
        re.I,
    ),
    "types": re.compile(r"^Found [1-9]\d* errors?|\berror TS\d+|\b[1-9]\d* errors?\b|^error(?:\[\w+\])?:", re.I),
    "build": re.compile(
        r"\bBUILD FAIL(?:ED|URE)\b|^error(?:\[\w+\])?:|\bFailed to compile\b|\bbuild failed\b|\berror TS\d+|ELIFECYCLE",
        re.I,
    ),
}
_PASS_LINE = {
    "tests": re.compile(
        r"\b[1-9]\d* (?:tests? |specs? )?(?:passed|passing)\b|\bpassed[:=] ?[1-9]|test result: ok|^ok\s+\S+|^OK\b|"
        r"\bTEST SUCCEEDED\b|\bBUILD SUCCESS|^# pass [1-9]|All tests passed|^[.sxX]+\s+\[\s*100%\]|"
        r"\b[1-9]\d* examples?, 0 failures|^\s*\[?PASS(?:ED)?\b|Executed [1-9]\d* tests?, with 0 failures|"
        r"\bALL (?:\d+ )?(?:TESTS? |CHECKS? )?(?:PASSED|PASS|OK|GREEN)\b|\b([1-9]\d*)/\1\b.*\b(?:pass\w*|ok|geçti)\b|"
        r"\b(?:pass\w*|ok|geçti)\b.*\b([1-9]\d*)/\2(?!\d)|^\s*[✓✔✅]|" + _DOTNET_PASSED,
        re.I,
    ),
    "lint": re.compile(
        r"All checks passed|\bno issues found|\b0 (?:errors|problems|issues)\b|no offenses|already formatted|"
        r"left unchanged|All matched files use|^\s*Finished\b|^No fixes",
        re.I,
    ),
    "types": re.compile(r"Success: no issues|\b0 errors\b|^\s*Finished\b|\bFound 0 errors", re.I),
    "build": re.compile(
        r"\bBUILD SUCC|^\s*Finished\b|\bbuilt in\b|Compiled successfully|Successfully built|Build complete|"
        r"Build succeeded|naming to ",
        re.I,
    ),
}
_STRONG_TEST_OUTPUT = re.compile(
    r"^=+ .*\b\d+ (?:passed|failed)\b.* in [\d.]+|^\d+ passed(?:,.*)? in [\d.]+|^test result: |^\s*Tests:?\s+\d+ (?:passed|failed)|"
    r"^Ran \d+ tests? in |^\s*\d+ passing \(",
    re.M,
)
_HINT = re.compile(
    r"\b(?:tests?|specs?|check(?:s|ed)?|verif\w+|validat\w+|assert\w*|pass(?:ed|es)?|smoke|qa|ok)\b", re.I
)
LOG_FILE = re.compile(r"\.(?:log|output|xcresult|trx)\b|junit|test-results", re.I)  # a result read from a file
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


_ZERO = re.compile(r"\b(?:0|no) (?:tests? )?(?:failed|failing|failures?|errors?|errored|problems?)\b,?", re.I)
_SCRIPT_ERROR = re.compile(
    r"^npm (?:ERR!|error)|\bELIFECYCLE\b|^error Command failed with exit code|^error: script \".*\" exited"
)
_FINAL_WORD = re.compile(r"\*\* (?:BUILD|TEST) SUCCEEDED \*\*|^BUILD SUCCESSFUL", re.M)
# Tools that print something whenever they fail, so quiet output means success.
_QUIET = re.compile(r"\b(?:tsc|vue-tsc|tsgo|eslint)\b|^\s*(?:npm|pnpm|yarn)(?: --?\S+)* run\b")
_PAGERS = re.compile(r"^(?:head|tail|cat|tee)\b")
_EXIT_ECHO = re.compile(r"^(?:echo|printf)\b.*\$(?:\?|\{?(?:PIPESTATUS|pipestatus)\b)")
_EXIT_VALUE = re.compile(r"(?:exit|rc|code|status|ret|sonuc|çıkış)\w*(?: code| status)?\s*[:=]?\s*(\d+)\b", re.I)


def _echoed_exit(rest: list[str], output: str) -> str:
    """Result of ``check; echo "exit $?"``."""
    if not rest or not _EXIT_ECHO.search(rest[0]) or sum("$?" in s or "ipestatus" in s.lower() for s in rest) != 1:
        return UNKNOWN
    values = set(_EXIT_VALUE.findall(output))
    return UNKNOWN if len(values) != 1 else PASSED if values == {"0"} else FAILED


def _quiet_success(seg: str, rest: list[str], output: str) -> bool:
    if not _QUIET.search(seg) or re.search(r"(?<!2)>\s*\S|&>", seg.replace("2>&1", "")) or "2>/dev/null" in seg:
        return False
    return all(_PAGERS.search(s) for s in rest) and "error" not in _ZERO.sub("", output).lower()


def _read_output(kind: str, output: str, runs: int, is_error: bool) -> str:
    """What the tool printed about its own result."""
    failed = passed = False
    for line in output.splitlines():
        if _SCRIPT_ERROR.search(line) or _FAIL_LINE[kind].search(_ZERO.sub("", line)):
            failed = True
        elif _PASS_LINE[kind].search(line):
            passed = True
    if passed and runs == 1 and _FINAL_WORD.search(output):
        return PASSED  # Xcode and Gradle print "error:" lines on the way to a successful build
    if failed and passed and runs > 1 and not is_error:
        return UNKNOWN  # several runs in one command with different results
    return FAILED if failed else PASSED if passed else UNKNOWN


def _scoped(segment: str) -> bool:
    m = re.search(r"\b(?:pytest|py\.test|jest|vitest|mocha|rspec|phpunit|playwright test|test)\b(.*)", segment)
    rest = m.group(1) if m else ""
    if re.search(
        r"\s(?:-k|-t|-g|--lf|--last-failed|-run|--run|--grep|--filter|--testNamePattern|--testPathPattern\w*)[ =]",
        rest + " ",
    ):
        return not re.search(r"\bvitest\b.*--run\s", segment + " ") or bool(_FILE_RE.search(rest))
    if re.search(r"\bcargo test (?:--\S+ )*[a-z_]\w*", segment):
        return True
    return bool(_FILE_RE.search(rest) or "::" in rest)


def inspect(
    command: str,
    output: str = "",
    is_error: bool = False,
    cwd: str = "",
    background: bool = False,
    partial: bool = False,
) -> CommandInfo:
    """Read one shell command and its output. ``partial``: some of the output may be missing."""
    if len(output) > 60_000:  # results are printed at the end; the start shows how the command went wrong
        output = output[:10_000] + "\n" + output[-50_000:]
    output = _ANSI.sub("", output)
    segments = split_command(command)
    pipefail = "pipefail" in command
    heredocs = [m.group(0) for m in _HEREDOC.finditer(command)]
    where = cwd
    found: list[tuple[int, str, str, str]] = []  # segment index, kind, text, cwd
    edits: list[tuple[int, str]] = []
    executes = reads_log = False
    for i, (raw, _sep) in enumerate(segments):
        seg = _PREFIX.sub("", raw).strip()
        word = seg.split(None, 1)[0] if seg else ""
        name = word.rsplit("/", 1)[-1]
        edits += [(i, join(where, p)) for p in _REDIRECT.findall(seg)]
        if "<<" in seg and heredocs:
            script = heredocs.pop(0)
            if re.match(r"(?:python[\d.]*|node|ruby|perl|bun)$", name) and _WRITES.search(script):
                edits += [(i, join(where, p)) for p in dict.fromkeys(_FILE_LITERAL.findall(script))]
        if name == "cd":
            target = seg[2:].strip().strip("'\"")
            if target and not target.startswith(("-", "$")):
                where = join(where, target)
            continue
        if name == "sed" and re.search(r"\s(?:-\w*i|--in-place)", seg):
            edits += [(i, join(where, p)) for p in _FILE_RE.findall(re.sub(r"'[^']*'|\"[^\"]*\"", "", seg))]
        if not seg or name in _READ_ONLY or _INSTALL.match(seg):
            reads_log = reads_log or bool(LOG_FILE.search(seg))
            continue
        executes = True
        if _NO_RUN.search(seg):
            continue
        kinds = [k for k, rx in _RUNNER_RE.items() if rx.search(seg)]
        if _EVERYTHING.search(seg):
            kinds = list(_RUNNERS)
        found += [(i, k, seg, where) for k in kinds]

    checks: list[Check] = []
    rewinds = bool(_REWINDS.search(command))
    for i, kind, seg, at in found:
        runs = sum(1 for f in found if f[1] == kind)
        status = _read_output(kind, output, runs, is_error)
        after = [s for _, s in segments[i:-1]]
        masked = any(s != "&&" and not (s == "|" and pipefail) for s in after)
        last = i == len(segments) - 1
        if background or segments[i][1] == "&":
            status = UNKNOWN
        elif status == UNKNOWN and runs == 1 and masked:
            rest = [s for s, _ in segments[i + 1 :]]
            piped = [s for (s, _), (_, sep) in zip(segments[i + 1 :], segments[i:], strict=False) if sep == "|"]
            status = _echoed_exit(rest[len(piped) :], output) if "pipefail" in command or not piped else UNKNOWN
            quiet = len(piped) == len(rest) and not is_error and not partial
            if status == UNKNOWN and quiet and _quiet_success(seg, rest, output):
                status = PASSED
        elif status == UNKNOWN and not masked and runs == 1:
            status = PASSED if not is_error else FAILED if last else UNKNOWN
        elif status == PASSED and is_error and last and not masked:
            status = FAILED
        if status == FAILED and rewinds:
            status = UNKNOWN  # probably checking that a test fails without the change
        checks.append(Check(kind, status, seg, at, i, kind == "tests" and _scoped(seg), bool(_COMPILES.search(seg))))

    if not any(c.kind == "tests" for c in checks) and _STRONG_TEST_OUTPUT.search(output) and executes:
        status = _read_output("tests", output, 1, is_error)
        checks.append(Check("tests", status if status == PASSED else UNKNOWN, command.strip(), where, len(segments)))
    hint = reads_log or (
        executes and bool(_HINT.search(command) or _HINT.search(output[:2000]) or _HINT.search(output[-2000:]))
    )
    return CommandInfo(tuple(checks), tuple(edits), executes, hint)
