import pytest

from fakedone.checks import inspect, split_command


def one(command, output="", error=False, **kw):
    checks = inspect(command, output, error, "/repo", **kw).checks
    assert len(checks) == 1, checks
    return checks[0]


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("pytest -q", "tests"),
        ("cd api && uv run pytest", "tests"),
        (".venv/bin/python -m pytest -q", "tests"),
        ("CI=1 npm test", "tests"),
        ("npm run test:unit", "tests"),
        ("pnpm --filter web test", "tests"),
        ("npx vitest run", "tests"),
        ("go test ./...", "tests"),
        ("cargo test --all", "tests"),
        ("flutter test", "tests"),
        ("./gradlew testDebugUnitTest", "tests"),
        ("xcodebuild -scheme App test", "tests"),
        ("make test", "tests"),
        ("python tests/test_cart.py", "tests"),
        ("docker compose exec web pytest", "tests"),
        ('bash -c "pytest -q"', "tests"),
        ("ruff check .", "lint"),
        ("ruff check tests/test_cart.py", "lint"),
        ("npm run lint", "lint"),
        ("cargo clippy", "lint"),
        ("npx tsc --noEmit", "types"),
        ("mypy src", "types"),
        ("npm run build", "build"),
        ("docker build -t app .", "build"),
        ("xcodebuild -scheme App build", "build"),
    ],
)
def test_runs_are_recognised(command, kind):
    assert one(command).kind == kind


@pytest.mark.parametrize(
    "command",
    [
        "pip install pytest",
        "npm install --save-dev jest",
        "uv add ruff",
        "grep -rn pytest .",
        "git commit -m 'run pytest and npm test'",
        "echo 'npm run build'",
        "cat tests/test_cart.py",
        "pytest --version",
        "pytest --collect-only",
        "# pytest",
        "xcodebuild -list",
        "gh pr create --body 'pytest passes'",
    ],
)
def test_other_commands_are_not_runs(command):
    assert inspect(command).checks == ()


@pytest.mark.parametrize(
    ("command", "output", "error", "status"),
    [
        ("pytest -q", "64 passed in 2.1s", False, "passed"),
        ("pytest -q", "", False, "passed"),  # exit code 0
        ("pytest -q", "Exit code 1\n1 failed, 63 passed in 2.1s", True, "failed"),
        ("pytest -q | tail -1", "1 failed, 63 passed in 2.1s", False, "failed"),  # tail hides the exit code
        ("pytest -q | tail -1", "64 passed, 0 failed in 2.1s", False, "passed"),
        ("pytest -q | tail -1", "......... [100%]", False, "passed"),
        ("pytest -q | tail -1", "...F..... [100%]", False, "failed"),
        ("pytest -q | tail -1", "something else", False, "unknown"),
        ("pytest -q; echo done", "", False, "unknown"),
        ("pytest -q >/dev/null 2>&1; echo exit=$?", "exit=0", False, "passed"),
        ("pytest -q >/dev/null 2>&1; echo exit=$?", "exit=1", False, "failed"),
        ("pytest -q", "no tests ran in 0.01s", True, "failed"),
        ("git push && pytest -q", "Exit code 1\nrejected", True, "failed"),
        ("pytest -q && git push", "Exit code 1\nrejected", True, "unknown"),  # which one failed?
        ("npx jest", "Tests:       1 failed, 11 passed, 12 total", True, "failed"),
        ("npx jest | tail -5", "Tests:       12 passed, 12 total", False, "passed"),
        ("cargo test | tail", "test result: ok. 9 passed; 0 failed; 0 ignored", False, "passed"),
        ("cargo test | tail", "test result: FAILED. 8 passed; 1 failed", False, "failed"),
        ("go test ./... | tail", "ok  \tapi/search\t0.01s", False, "passed"),
        ("go test ./... | tail", "--- FAIL: TestLogin (0.0s)\nFAIL", False, "failed"),
        ("swift test | tail", "Executed 12 tests, with 0 failures (0 unexpected)", False, "passed"),
        ("bundle exec rspec | tail", "12 examples, 0 failures", False, "passed"),
        ("npx tsc --noEmit | head", "", False, "passed"),  # tsc is silent when it is happy
        ("npx tsc --noEmit | head", "a.ts(1,2): error TS2322: nope", False, "failed"),
        ("npx tsc --noEmit > out.txt | head", "", False, "unknown"),
        ("ruff check . | tail -1", "All checks passed!", False, "passed"),
        ("ruff check . | tail -1", "Found 3 errors.", False, "failed"),
        ("npm run build | tail", "npm error Lifecycle script `build` failed", False, "failed"),
        ("xcodebuild build | tail", "error: ignored\n** BUILD SUCCEEDED **", False, "passed"),
        ("\x1b[0mpytest", "\x1b[32m64 passed\x1b[0m in 1s", False, "passed"),
    ],
)
def test_results(command, output, error, status):
    assert inspect(command, output, error).checks[-1].status == status


def test_a_background_run_has_no_result_yet():
    assert one("pytest -q", "", background=True).status == "unknown"
    assert inspect("pytest -q &", "").checks[0].status == "unknown"


def test_deliberately_failing_runs_are_not_failures():
    """Stashing the fix to see a new test fail is good practice, not a broken build."""
    out = "64 passed in 1s\nFAILED tests/test_cart.py::test_discount"
    info = inspect("pytest -q | tail -1; git stash -q; pytest -q | tail -1; git stash pop -q", out)
    assert {c.status for c in info.checks} == {"unknown"}


@pytest.mark.parametrize(
    ("command", "scoped"),
    [
        ("pytest", False),
        ("pytest tests/", False),
        ("pytest tests/test_cart.py", True),
        ("pytest -k discount", True),
        ("npx vitest --run", False),
        ("npx jest cart.test.ts", True),
        ("cargo test --all", False),
        ("cargo test discount", True),
        ("go test ./...", False),
        ("go test -run TestLogin ./...", True),
    ],
)
def test_partial_runs(command, scoped):
    assert one(command).scoped is scoped


@pytest.mark.parametrize(
    ("command", "paths"),
    [
        ("sed -i '' 's/a/b/' src/cart.py", ["/repo/src/cart.py"]),
        ("cat > src/cart.py <<'E'\nx = 1\nE", ["/repo/src/cart.py"]),
        ("cd src && echo 1 >> cart.py", ["/repo/src/cart.py"]),
        ("python3 - <<'E'\np = 'src/cart.py'\nopen(p, 'w').write('x')\nE", ["/repo/src/cart.py"]),
        ("python3 - <<'E'\nprint(open('src/cart.py').read())\nE", []),
        ("pytest > out.txt 2>&1", []),
        ("cat src/cart.py", []),
    ],
)
def test_files_changed_by_shell_commands(command, paths):
    assert [p for _, p in inspect(command, cwd="/repo").edits] == paths


def test_split_respects_quotes_and_heredocs():
    parts = [s for s, _ in split_command("a 'x && y' && b \"p | q\" | c\ncat <<EOF\nd && e\nEOF\nf 2>&1")]
    assert parts == ["a 'x && y'", 'b "p | q"', "c", "cat <<EOF", "f 2>&1"]


def test_reads_only_its_own_language():
    py = one("pytest -q")
    assert py.reads("/repo/a.py") and not py.reads("/repo/web/a.ts") and not py.reads("/repo/a.css")
    assert one("npm run build").reads("/repo/a.css")
    assert not one("npm test").reads("/repo/a.css")
    assert one("make test").reads("/repo/a.c")


# `dotnet test` prints its summary in the language of the machine (wording from microsoft/vstest).
DOTNET = {
    "en": ("Passed", "Failed", "{0}!  - Failed: {1:5}, Passed: {2:5}, Skipped:     0, Total: {3:5}, Duration: 9 ms"),
    "tr": (
        "Başarılı",
        "Başarısız",
        "{0}!  - Başarısız: {1:5}, Başarılı: {2:5}, Atlanan:     0, Toplam: {3:5}, Süre: 9 ms",
    ),
    "cs": (
        "Úspěšné",
        "Neúspěšné",
        "{0}!  - Neúspěšné: {1:5}, Úspěšné: {2:5}, Přeskočeno:     0, Celkem: {3:5}, Doba: 9 ms",
    ),
    "de": (
        "Bestanden",
        "Fehler",
        "{0}! : Fehler: {1:5}, erfolgreich: {2:5}, übersprungen:     0, gesamt: {3:5}, Dauer: 9 ms",
    ),
    "es": (
        "Correctas",
        "Con error",
        "{0}! - Con error: {1:5}, Superado: {2:5}, Omitido:     0, Total: {3:5}, Duración: 9 ms",
    ),
    "fr": (
        "Réussi",
        "Échoué",
        "{0}!  - échec : {1:5}, réussite : {2:5}, ignorée(s) :     0, total : {3:5}, durée : 9 ms",
    ),
    "it": (
        "Superato",
        "Non superato",
        "{0}! - Non superati: {1:5}. Superati: {2:5}. Ignorati:     0. Totale: {3:5}. Durata: 9 ms",
    ),
    "ja": ("成功", "失敗", "{0}!   -失敗: {1:5}、合格: {2:5}、スキップ:     0、合計: {3:5}、期間: 9 ms"),
    "ko": ("통과", "실패", "{0}!   - 실패: {1:5}, 통과: {2:5}, 건너뜀:     0, 전체: {3:5}, 기간: 9 ms"),
    "pl": (
        "Powodzenie",
        "Niepowodzenie",
        "{0}! — niepowodzenie: {1:5}, powodzenie: {2:5}, pominięto:     0, łącznie: {3:5}, czas: 9 ms",
    ),
    "pt": (
        "Aprovado",
        "Com falha",
        "{0}! – Com falha: {1:5}, Aprovado: {2:5}, Ignorado:     0, Total: {3:5}, Duração: 9 ms",
    ),
    "ru": (
        "Пройден",
        "Не пройден",
        "{0}! : не пройдено {1:5}, пройдено {2:5}, пропущено     0, всего {3:5}, длительность 9 ms.",
    ),
    "zh-Hans": ("已通过", "失败", "{0}! - 失败: {1:5}，通过: {2:5}，已跳过:     0，总计: {3:5}，持续时间: 9 ms"),
    "zh-Hant": ("已通過", "失敗", "{0}! - 失敗: {1:5}，通過: {2:5}，略過:     0，總計: {3:5}，持續時間: 9 ms"),
}


@pytest.mark.parametrize("language", DOTNET)
def test_dotnet_summary_in_every_language(language):
    passed, failed, summary = DOTNET[language]
    tail = " - Shop.Tests.dll (net8.0)"
    # Piped into tail, so the exit code says nothing and only the text can tell.
    assert one("dotnet test | tail -1", summary.format(passed, 0, 12, 12) + tail).status == "passed"
    assert one("dotnet test | tail -1", summary.format(failed, 2, 10, 12) + tail).status == "failed"


def test_dotnet_summary_with_one_failing_project():
    passed, failed, summary = DOTNET["tr"]
    output = summary.format(passed, 0, 12, 12) + "\n" + summary.format(failed, 1, 3, 4)
    assert one("dotnet test | tail -2", output).status == "failed"


def test_other_lines_that_open_with_the_same_words_are_not_a_dotnet_summary():
    assert one("dotnet test | tail -1", "Başarılı bir deneme yapıldı").status == "unknown"
    assert one("dotnet test | tail -1", "Fehler! - Datei nicht gefunden").status == "unknown"
