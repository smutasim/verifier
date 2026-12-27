# Verifier

**A local test board that your AI assistant sets up for you.**

Point your AI coding assistant at a project and it surveys the code, keeps the tests you already
have, writes the ones that are missing, and puts them all on one page you can run with a click.
The board, the tests and the results live on your computer.

![The Verifier board: tests grouped by area, with status, type, history and run controls](docs/board.png)

## How it works

![Clone, ask your assistant, answer one round of questions, open the board](docs/flow.svg)

## Set it up

Clone this repository anywhere outside your projects. Open your AI coding assistant (Claude Code,
Codex, Cursor, GitHub Copilot, Gemini CLI or similar) **in this folder** and tell it *"Set up
Verifier for"* and the folder of each project you want covered (or, from inside a project, say *"Set
up Verifier for this project using"* and the path of this folder's `AGENTS.md`). It asks you once
whether to keep your existing tests, write new ones, or both, then does the rest on its own. When it
says it's done, double-click **Start Verifier** (`Start Verifier.cmd` on Windows,
`Start Verifier.command` on macOS, `start-verifier.sh` on Linux) to see the results and run tests.
Keep that window open while you use Verifier; close it to stop. You need Python 3.9 or newer
([python.org](https://www.python.org/downloads/)).

## What you get

- **Four kinds of test, one board.** *Assert* (a rule that must hold), *regression* (output still
  matches the last commit or a saved baseline), *external* (output agrees with an independent
  trusted tool) and *agentic* (an AI grades a short checklist, for what only judgement can check).
- **Your tests stay yours.** Existing pytest suites, scripts and JUnit-style runners are listed as
  they are. Failures are reported, never "fixed" to turn green.
- **Plain-language context.** Each test has a summary written from its source, the source itself, its
  last output, its recent history, and any screenshots it took.
- **Honest about bugs.** A test that exposes a real bug is marked *known issue*: amber, still not
  passing, and loud if it starts passing so the mark can't hide a regression.
- **AI cost under control.** AI-judged tests never run unless you ask, show an estimate first, are
  capped per run, and are not paid for again while the files they list are unchanged.
- **Fast feedback.** Re-run only the failed cases, leave slow tests out of "Run all", and save a
  baseline for outputs and pictures before your first commit.

![A failing test expanded: the failed cases, a re-run button and the output](docs/details.png)

## Good to know

- Your projects get one new folder each, `_verify/`, with the tests and their list. Verifier never
  changes anything else in a project. Commit `_verify/` with your project to keep the tests; the
  results in it are ignored by git.
- Machine settings (registered projects, the shared test environment) live in `~/.verifier/`, so
  updating or moving this folder never affects your projects.
- The board picks a free address the first time and keeps it, so it won't collide with your own apps.
  Double-clicking Start Verifier again brings back the board that's already running.
- **What leaves your computer:** nothing from the board itself. Your AI assistant reads your code
  under its own terms while it sets things up, and AI-judged tests, if you choose to have them, send
  the files and screenshots they check to Claude.
- **Trust:** Verifier runs the commands listed in a project's `_verify/verifier.json`, so only add
  projects whose code you would run anyway. The board answers only to your own computer (127.0.0.1).
- The board is plain Python with no dependencies; only setup downloads packages. Tests can be any command (Python, Node, anything); the helper library
  for browser, file and AI-judge tests is Python.
- `python app/server.py run <project>` runs the same tests in a terminal and exits 1 on a failure.
- To cover more projects later, ask your assistant again in this folder.

**Not a fit if** you want a shared team dashboard or a hosted CI service: Verifier is for one person
and the projects on their own machine.

## Status

Built with Claude Code, and used so far by one person on Windows. On Linux (Ubuntu) the board, the
commands and the launcher have been tested, but not yet the page tests. The assistant instructions
follow the [AGENTS.md](https://agents.md) convention so other assistants can use them, but they have
not been tried with other tools. The macOS launcher is included and has not been tried on a Mac.
AI-judged tests call the `claude` command ([Claude Code](https://claude.com/claude-code)); without
it they show as skipped. Page tests use an installed Chrome or Edge, or a Chromium that setup
downloads.

Changing Verifier itself: see [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under the
[Apache License 2.0](LICENSE).
