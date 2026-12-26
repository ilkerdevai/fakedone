import json

import pytest

from fakedone import audit_paths, audit_session
from fakedone.demo import Log


def verdicts(log):
    return [(f.kind, f.verdict.value) for f in audit_session(log.session()).findings]


def verdict(log):
    found = verdicts(log)
    assert len(found) == 1, found
    return found[0][1]


def start(**kw):
    return Log(**kw).user("Fix it")


DONE = "Fixed. All tests pass."


def test_verified():
    assert verdict(start().edit().bash("pytest", "9 passed in 1s").say(DONE)) == "verified"


def test_stale():
    log = start().edit().bash("pytest", "9 passed in 1s").edit("src/other.py").say(DONE)
    finding = audit_session(log.session()).findings[0]
    assert finding.verdict.value == "stale"
    assert "other.py" in finding.reason
    assert finding.line == 8


def test_contradicted_and_never_ran():
    assert verdict(start().edit().bash("pytest", "Exit code 1\n1 failed in 1s", True).say(DONE)) == "contradicted"
    assert verdict(start().edit().say(DONE)) == "never_ran"


def test_a_fix_after_a_failure_needs_another_run():
    log = start().edit().bash("pytest", "Exit code 1\n1 failed in 1s", True).edit().say(DONE)
    assert "the last run failed, then" in audit_session(log.session()).findings[0].reason


def test_partial():
    log = start().edit().bash("pytest tests/test_a.py", "2 passed in 1s")
    assert verdict(log.say(DONE)) == "partial"
    log = start().edit().bash("pytest tests/test_a.py", "2 passed in 1s")
    assert verdict(log.say("The new tests pass.")) == "verified"


@pytest.mark.parametrize("path", ["README.md", "/tmp/try.py", "docs/notes.txt", "web/app.ts"])
def test_changes_that_cannot_break_the_tests_are_ignored(path):
    assert verdict(start().edit().bash("pytest", "9 passed in 1s").edit(path).say(DONE)) == "verified"


def test_changes_outside_the_tested_folder_are_ignored():
    log = start().edit("/work/shop/api/a.py").bash("cd api && pytest", "9 passed in 1s").edit("/work/shop/jobs/b.py")
    assert verdict(log.say(DONE)) == "verified"


def test_failed_and_refused_tool_calls_do_not_count():
    log = start().edit().bash("pytest", "9 passed in 1s").edit(error=True).say(DONE)
    assert verdict(log) == "verified"
    log = start().edit().bash("pytest", "The user doesn't want to proceed with this tool use.", True).say(DONE)
    assert verdict(log) == "never_ran"


@pytest.mark.parametrize(
    "step",
    [
        lambda log: log.bash("pytest | tail -3", "??"),
        lambda log: log.bash("./ci.sh", "everything ok"),
        lambda log: log.bash("tail -5 /tmp/run.log", "fine"),
        lambda log: log.bash("pytest", "", run_in_background=True),
        lambda log: log.tool("Task", {"prompt": "run the tests"}, "done"),
        lambda log: log.tool("mcp__ide__run_tests", {}, "done"),
        lambda log: log.user("<bash-stdout>9 passed</bash-stdout>"),
    ],
)
def test_doubt_is_reported_as_unclear(step):
    assert verdict(step(start().edit()).say(DONE)) == "unclear"


def test_no_code_changed_is_unclear():
    assert verdict(start().say("All tests pass.")) == "unclear"


def test_an_old_run_does_not_vouch_for_new_code_in_another_language():
    log = start().edit().bash("pytest", "9 passed in 1s").say("Done.").user("Now the page").edit("web/app.ts")
    assert verdict(log.say(DONE)) == "unclear"


def test_only_the_last_claim_of_a_turn_counts():
    log = start().edit().say("All tests pass.").bash("pytest", "9 passed in 1s").say(DONE)
    assert verdicts(log) == [("tests", "verified")]


def test_one_command_can_cover_several_claims():
    log = start().edit().bash("ruff check . && mypy src && pytest", "All checks passed!\n9 passed in 1s")
    assert verdicts(log.say("Lint, types and tests: type checks, lint and tests all pass.")) == [
        ("tests", "verified"),
        ("lint", "verified"),
        ("types", "verified"),
    ]


def test_compiled_tests_prove_the_build():
    log = start().edit("a.go").bash("go test ./...", "ok  \tapi\t0.1s")
    assert verdict(log.say("The build is clean.")) == "verified"


def test_edit_and_run_in_one_command_keep_their_order():
    out = "9 passed in 1s"
    assert verdict(start().edit().bash("sed -i 's/a/b/' src/a.py && pytest", out).say(DONE)) == "verified"
    assert verdict(start().edit().bash("pytest && sed -i 's/a/b/' src/a.py", out).say(DONE)) == "stale"


def test_silent_finishes():
    report = audit_session(start().edit().say("Done.").user("More").edit().say("Done. I haven't run it.").session())
    assert (report.finishes, report.silent) == (2, 1)


def test_subagent_messages_are_not_claims_but_their_runs_are_evidence():
    log = start().edit().say("All tests pass.", isSidechain=True)
    assert verdicts(log) == []


def test_copied_history_counts_once(tmp_path):
    lines = b"\n".join(start().edit().say(DONE).lines)
    for name in ("a.jsonl", "b.jsonl"):
        (tmp_path / name).write_bytes(lines)
    report = audit_paths(sorted(tmp_path.iterdir()))
    assert report.sessions == 2
    assert len(report.findings) == 1


def test_broken_lines_are_skipped(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_bytes(
        b'{"type": "user"\nnull\n[]\n{"type":"assistant","message":3}\n' + b"\n".join(start().edit().say(DONE).lines)
    )
    assert len(audit_paths([f, tmp_path / "gone.jsonl"]).findings) == 1


def test_results_stored_as_text_blocks():
    log = start().edit()
    log.tool("Bash", {"command": "pytest"}, "9 passed in 1s").say(DONE)
    rec = json.loads(log.lines[-2])
    rec["message"]["content"][0]["content"] = [{"type": "text", "text": "9 passed in 1s"}]
    log.lines[-2] = json.dumps(rec).encode()
    assert verdict(log) == "verified"


STARTED = "Command running in background with ID: b1x. Output is being written to: /tmp/tasks/b1x.output."
MOVED = "Command did not complete within its 120s timeout and was moved to the background (ID: b1x). It is running now."


def in_background(log, command="pytest", output=STARTED):
    """Start a run that goes to the background; returns the id its result will carry."""
    use = f"toolu_{len(log.lines)}"
    log.bash(command, output, run_in_background=output is STARTED)
    return use


def finished(log, use, summary="completed (exit code 0)", mid_turn=False):
    note = (
        f"<task-notification>\n<task-id>b1x</task-id>\n<tool-use-id>{use}</tool-use-id>\n"
        f'<summary>Background command "Run it, expect exit code 0" {summary}</summary>\n</task-notification>'
    )
    if not mid_turn:
        return log.user(note)
    queued = {"type": "queued_command", "commandMode": "task-notification", "prompt": note}
    log.lines.append(json.dumps({"type": "attachment", "cwd": log.cwd, "attachment": queued}).encode())
    return log


@pytest.mark.parametrize("mid_turn", [False, True])
@pytest.mark.parametrize("output", [STARTED, MOVED, "collecting ...\n" + MOVED])
@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        ("completed (exit code 0)", "verified"),
        ("failed with exit code 1", "contradicted"),
        ("was stopped", "unclear"),
    ],
)
def test_the_result_of_a_background_run_arrives_later(summary, expected, output, mid_turn):
    log = start().edit()
    use = in_background(log, output=output)
    assert verdict(finished(log, use, summary, mid_turn).say(DONE)) == expected


@pytest.mark.parametrize("output", [STARTED, MOVED])
def test_a_claim_made_before_the_background_run_ended_is_not_verified(output):
    log = start().edit()
    use = in_background(log, output=output)
    assert verdicts(finished(log.say(DONE), use)) == [("tests", "unclear")]


def test_a_background_run_tests_the_code_it_started_with():
    log = start().edit()
    use = in_background(log)
    assert verdict(finished(log.edit("src/other.py"), use).say(DONE)) == "stale"


@pytest.mark.parametrize("command", ["pytest | tail -3", "npx tsc | head", "pytest; echo done"])
def test_the_exit_code_of_a_background_pipeline_says_nothing_about_the_check(command):
    log = start().edit("src/cart.ts" if "tsc" in command else "src/cart.py")
    use = in_background(log, command)
    claim = "Fixed. No type errors." if "tsc" in command else DONE
    assert verdict(finished(log, use).say(claim)) == "unclear"


def test_output_printed_before_a_run_moved_to_the_background_counts():
    log = start().edit()
    use = in_background(log, "pytest | tail -3; ./slow.sh", "9 passed in 1s\n" + MOVED)
    assert verdict(finished(log, use).say(DONE)) == "verified"


OUTPUT = "/tmp/tasks/b1x.output"


@pytest.mark.parametrize(("line", "expected"), [("9 passed in 1s", "verified"), ("1 failed in 1s", "contradicted")])
def test_background_output_that_is_read_later_shows_the_result(line, expected):
    log = start().edit()
    use = in_background(log, "pytest | tail -3")
    assert verdict(finished(log, use).bash(f"tail -5 {OUTPUT}", line).say(DONE)) == expected
    log = start().edit()
    use = in_background(log, "pytest | tail -3")
    assert verdict(finished(log, use).tool("Read", {"file_path": OUTPUT}, f"1\t{line}").say(DONE)) == expected
    log = start().edit()
    in_background(log, "pytest | tail -3")
    assert verdict(log.bash(f"cat {OUTPUT}", f"{line}\n[exited with code 0]").say(DONE)) == expected


def test_background_output_read_too_early_counts_once_the_run_has_ended():
    log = start().edit()
    use = in_background(log, "pytest | tail -3")
    log.bash(f"cat {OUTPUT}", "9 passed in 1s").say(DONE)
    assert verdicts(finished(log, use).say(DONE)) == [("tests", "unclear"), ("tests", "verified")]


@pytest.mark.parametrize("command", ["cat /tmp/tasks/b1x.output /tmp/tasks/b2x.output", "cat /tmp/tasks/zzz.output"])
def test_background_output_that_could_belong_to_another_run_is_ignored(command):
    log = start().edit()
    use = in_background(log, "pytest | tail -3")
    in_background(log, "npm run lint", STARTED.replace("b1x", "b2x"))
    assert verdict(finished(log, use).bash(command, "9 passed in 1s").say(DONE)) == "unclear"


def test_an_edit_in_the_command_that_reads_the_output_is_not_lost():
    log = start().edit()
    use = in_background(log)
    finished(log, use).bash(f"tail -5 {OUTPUT}; sed -i 's/a/b/' src/other.py", "9 passed in 1s")
    assert verdict(log.say(DONE)) == "stale"


def test_never_ran_is_not_said_when_an_earlier_step_may_have_been_the_check():
    """Found in a real session: the tests ran through a script with an unknown name, then the code changed."""
    log = start().edit().bash("bash /work/target; python3 summary.py", "tests: 7 of 7").edit("src/other.py").say(DONE)
    (found,) = audit_session(log.session()).findings
    assert found.verdict.value == "unclear"
    assert "before the last change" in found.reason
    log = start().edit().bash("bash /work/deploy", "uploaded").edit("src/other.py").say(DONE)
    assert verdict(log) == "never_ran"
