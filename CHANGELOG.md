# Changelog

## [0.2.0] - 2026-12-26

- Codex sessions are audited too, from `~/.codex/sessions`: commands, file changes and sub-agents, with the same verdicts. The older logs that Codex compresses need Python 3.14 or newer.
- "Never ran" is no longer said when an earlier step in the session may have been the check. Such a claim is now unclear.
- Results of background commands are used: the exit code Claude Code reports when they end, and their output when the agent reads it back. A claim made before the run ended still counts as unclear.
- Fixed: a command that was moved to the background because it took too long could be read as a finished, passing run.
- `dotnet test` results are read in all 14 languages the .NET SDK prints them in, not only English. Before this, a run on a non-English machine ended up "unclear" whenever its output was piped.

## [0.1.0] - 2026-12-22

First version.

- Finds claims that tests, lint, type checks or builds passed in Claude Code session logs (English and Turkish) and checks them against the commands that ran.
- Terminal and JSON reports, a breakdown by model, a CI-style gate (`--fail-over`) and a shareable card with totals only.
