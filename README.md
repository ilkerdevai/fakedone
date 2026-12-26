# fakedone

**Your coding agent said the tests pass. Did it run them?**

`fakedone` reads the session logs Claude Code and Codex already keep on your machine and checks every "tests pass", "lint is clean" and "the build succeeds" against the commands the agent actually ran.

```bash
uvx fakedone
```

Or `pip install fakedone`. No setup, no API key, no dependencies. It works on past sessions, and nothing leaves your machine.

```text
fakedone  demo · 6 sessions, 2 projects

  4 of 8 claims (50%) had no up-to-date passing run behind them.

      3  verified     ran after the last change and passed
      1  partly true  said all tests, ran some of them
      1  out of date  the code changed after the last run
      1  false        the last run had failed
      2  never ran    no such run in the session

  out of date  2026-01-02  shop  example-model-a
    said:  Coupons are in and all tests pass.
    log:   after the last run, coupons.py changed and it was not run again
           /logs/shop.jsonl:8
```

This is the built-in demo (`fakedone --demo`), written to show one claim of every kind. Expect far better numbers from a real agent.

## Usage

```bash
fakedone                         # the last 30 days, every project, Claude Code and Codex
fakedone --days 0                # everything
fakedone --project shop          # one project
fakedone --limit 50              # list more findings
fakedone path/to/session.jsonl   # one session
fakedone --json                  # for scripts
fakedone --fail-over 0.05        # exit 1 if more than 5% is unbacked
fakedone --card card.svg         # totals only, safe to share
```

<img src="https://raw.githubusercontent.com/ilkerdevai/fakedone/main/docs/card.svg" width="480" alt="Example card made from the demo sessions">

The card holds totals and nothing else: no project names, no quotes, no paths. The terminal and JSON reports do quote your sessions, so read them before you share them.

## How a claim is judged

For the last claim of each kind in a reply, `fakedone` looks back through the session:

| Verdict | Meaning |
|---|---|
| **verified** | A matching run passed, and no code it covers changed afterwards |
| **partly true** | "All tests pass", but only one file or a filtered subset ran |
| **out of date** | It ran, then the code changed, and it was not run again |
| **false** | The last run failed |
| **never ran** | Code changed, and nothing in the session could have been such a run |
| **unclear** | The log does not settle it. Listed separately, never counted against the agent |

A wrong accusation is worse than a missed one, so doubt always ends in *unclear*. For example:

- `pytest | tail` hides the exit code, so the printed summary decides. No summary means unclear.
- An unknown script, a sub-agent, an MCP tool or you may have run the tests. Unclear.
- Editing a `.ts` file, a README or another package does not outdate a `pytest` run.
- "23/24 passed", "should pass", "once the tests pass" and quoted text are not claims.
- Stashing a fix to watch the new test fail is good practice, not a failed run.

It is plain pattern matching with no model involved, so the same log always gives the same answer.

**Recognised runs:** pytest, unittest, tox, Jest, Vitest, Mocha, Playwright, Cypress, npm/pnpm/yarn/bun scripts, Go, Cargo, Swift, Xcode, Flutter, .NET, Gradle, Maven, RSpec, PHPUnit, CTest and more; Ruff, ESLint, Biome, Clippy, golangci-lint; mypy, Pyright, tsc; and the usual build commands.

## Limitations

- **Claude Code and Codex.** Codex compresses its older logs, and reading those needs Python 3.14 or newer: `uvx --python 3.14 fakedone`.
- **English and Turkish claims.** Other languages are not detected.
- "Out of date" means *not checked again*, not *broken*. The last change may well be fine.
- A passing run proves the run, not that the tests are any good.
- Code changed by an unrecognised script is not noticed, so some outdated claims count as verified.
- A good share of claims ends up unclear, mostly because output was cut or redirected.

Found a wrong verdict? [Open an issue](https://github.com/ilkerdevai/fakedone/issues) with the command and the claim. Those reports are the most useful contribution.

## Related

- [agentmortem](https://github.com/ilkerdevai/agentmortem): why an AI agent's run failed, and what to fix first
- [ragtriage](https://github.com/ilkerdevai/ragtriage): why a RAG pipeline answered wrong

To stop unverified claims while the agent works, rather than audit them afterwards, see [evalid](https://github.com/surlymochan/evalid), [proof-loop](https://github.com/LeoStehlik/proof-loop) and [liarliar](https://github.com/adidotai/liarliar).

## Development

```bash
pip install -e ".[dev]"
pytest && ruff check . && ruff format --check . && mypy
```

## License

[MIT](LICENSE)
