# Changelog

## Unreleased

- `dotnet test` results are read in all 14 languages the .NET SDK prints them in, not only English. Before this, a run on a non-English machine ended up "unclear" whenever its output was piped.

## [0.1.0] - 2026-12-22

First version.

- Finds claims that tests, lint, type checks or builds passed in Claude Code session logs (English and Turkish) and checks them against the commands that ran.
- Terminal and JSON reports, a breakdown by model, a CI-style gate (`--fail-over`) and a shareable card with totals only.
