# Instructions for AI assistants

This folder is **Verifier**, a local test board. A person cloned it and either opened you here, or
opened you in one of their projects and pointed you at this file. When they ask you to **set up
Verifier for one or more projects** ("this project", "these projects", or named folders), follow
"Setting up projects" below from start to finish. If instead they want to change Verifier itself, see "Changing
Verifier itself" at the end.

The person should not have to read any of this, debug anything, or answer more than one round of
questions. Every command below prints what went wrong and how to fix it; act on that yourself.

## How Verifier works (30 seconds)

- **The kit** is this folder: `app/server.py` (board and commands, standard library only),
  `app/index.html` (the page), `app/lib/vkit/` (helpers for tests). Never edit it while setting up a
  project, and never copy it into a project.
- **A project** gets exactly one new folder, `_verify/`, holding `verifier.json` (the list of tests),
  the new test files, and results (git-ignored). Nothing else in the project is ever changed.
- **The machine** keeps the registry, the shared test environment and the board's address in
  `~/.verifier/` (override with `VERIFIER_HOME`).
- Every test is a command that exits 0 to pass, 77 to skip (a tool or baseline is missing), and
  anything else to fail. The board shows a plain-language summary, the source and the last output.

Run every command as `python <kit>/app/server.py <command>`, where `<kit>` is the folder this file
is in; it works from any current folder. Below it is written `python app/server.py` for short. If
`python` is missing or older than 3.9, try `python3`, or `py -3` on Windows. If there is no Python at
all, ask the person to install it from https://www.python.org/downloads/ before anything else.

Some commands run test suites and can take many minutes (`run`, `finish`, `run-all`; `env` downloads
packages). Run them with the longest timeout your tool allows, or in the background, and read the
whole output. If your tool cuts long commands short, split the work with `run <name> --only id,id`.

## Setting up projects

### 1. Find the projects and check the machine

1. Work out which project folders the person means. "This project" is the folder you were opened
   in, if that is not the Verifier folder. If they named none, ask for the folder paths in your one
   round of questions (you may list likely folders next to this one). Accept several at once.
2. You will write to three places: each project's `_verify/` folder, this folder's `app/` only to
   read and run it, and `~/.verifier/` (the shared environment and registry). If your tool limits
   you to one folder, put the access you need into your one round of questions (in Claude Code:
   `/add-dir <path>`).
3. Run `python app/server.py doctor`. For every line marked **FIX**, do the fix it names (usually
   `python app/server.py env`, which creates the shared test environment and makes sure a browser
   is available for page tests). A fix that needs administrator rights (`sudo`, an installer) goes
   into your one round of questions as a command for the person to run; carry on meanwhile, because
   the tests that need it skip with a reason until it is done. Lines marked **note** are optional
   tools; mention them in your final report only if a project needs them.

### 2. Look before you ask

For each project, read its README, layout, dependency files, notes for AI assistants (`AGENTS.md`,
`CLAUDE.md` and the like), and any existing tests. Work out:

- how to run its code: interpreter, virtual environment (`venv`), Node, build steps;
- its existing tests and how to run them (try them once: what passes, what fails, how long);
- what it must never touch: real data folders, saves, live databases, settings files, the Recycle
  Bin, anything outside the project; fixed ports it uses;
- its features, and which matter most (public entry points, what the README promises, bug-prone code).

### 3. Ask once, then work without interrupting

Send **one** message with all your questions for all projects, then do the whole job without
asking again. Keep it short and give your recommendation for each:

1. **Existing tests** (only for projects that have them; say how many you found and how many pass):
   keep them and show them on the board? (Recommended: yes.)
2. **New tests:** write new tests where coverage is missing? (Recommended: yes. Say in one line
   what you would cover.) A project with no tests gets new tests unless they say no.
3. **AI-judged tests** (only if `doctor` found `claude`): add a few tests where an AI checks the
   screens or that the docs match the code? Each run costs money (typically $0.02 to $0.10 per
   test); they never run unless the person asks or ticks "Include agentic tests". Say yes or no,
   and whether you may run them once now to check them (give a total cost cap, default $1).
4. **Anything off limits** that you could not tell from the files (optional).
5. Only if needed: folder access your tool must be granted, and commands that need administrator
   rights (from `doctor`), each ready to copy.

If they want old tests only, surface them and write nothing new. If they want new tests only, leave
the existing tests where they are and do not list them. Never ask about individual tests, expected
values or tolerances: decide from the rules below and list your assumptions in the final report.

### 4. Set up each project

```
python app/server.py init <project folder> [--name short-name] [--venv .venv]
```

`init` creates `_verify/` with `verifier.json` and `.gitignore`, and registers the project.
`--venv` names the project's own virtual environment (a folder or a Python executable) so tests can
use `{venv}`; omit it when the project has none. Names must be unique on the machine; `init` says
if one is taken.

**Existing tests.** One entry per test file, or per small meaningful group, not one per function.
Point `file` and `run` at the existing files; never move, copy or edit them. Run pytest suites
through `vkit.pt` so the board can show each case and re-run just the failures:
`"run": "{venv} -m vkit.pt tests/test_filter.py"` (or `{py}` when the project has no environment of
its own). For other runners that can write JUnit XML (jest, vitest, go, ...), set `"junit"` to the
report path. Failing existing tests are reported as they are.

**New tests.** Put them in `_verify/<group>/`. Decide per feature which of the four types fits, and
write the fewest tests that cover each feature once:

| type | Passes when | Use it for |
|---|---|---|
| `assert` | a property holds | anything with a rule that must be true |
| `regression` | output matches the last git commit, or a saved baseline before the first commit | catching unintended changes in results, files or pictures |
| `external` | output matches an independent trusted tool, library or published value | scientific and numerical code, file formats, anything a standard tool can judge |
| `agentic` | an AI grades a short rubric of yes/no items | what only judgement can check: does the screen make sense, do the docs match the code |

Add tests until nothing important is unchecked, and no further. Then write a spec file (anywhere,
for example your scratch folder) and merge it in, which validates everything before saving:

```
python app/server.py define <project folder> spec.json
```

`spec.json` is a list of tests (or `{"venv": ..., "env": ..., "tests": [...]}`); tests with an
existing id are replaced. `--remove id1,id2` deletes tests. `define` refuses a spec with mistakes
and says what to fix; it records which source each summary describes, so the board can flag a
summary that goes stale. Never hand-edit `verifier.json` when `define` can do it.

**Run and triage.** `python app/server.py run <name>` runs the non-agentic, non-slow tests and
prints one line each (`--only id,id`, `--slow`, `--agentic`). It exits 1 if any test fails or cannot
run; known issues and skips do not count. For every result that is not a pass,
decide which of three it is before doing anything else:

1. **Test fault** (most first failures): wrong selector, fixture unlike the real thing, wrong
   expectation. Read the code path, reproduce it in a one-liner, fix the test. If an expectation was
   too strict, say so in the report and why. Never widen a tolerance just to get green.
2. **Environment:** a missing package (`python app/server.py env install <pkg>`), browser, tool or
   data. If it cannot be had, the test skips with a stated reason (`vkit.skip`).
3. **Real bug in the project:** do not fix the project. Keep the test as it is (failing), add
   `"known_issue": "<one line: what is wrong, where>"` to it, and list it in your report. The board
   shows it amber, still not passing, and loudly flags it if it starts passing.

Regression tests skip until there is a baseline. In a project without git commits, save one once
you trust the current output: `python app/server.py snapshot <name>` (it writes
`_verify/baseline/`, which belongs in the project's repository).

If the person approved AI-judged tests, run them once within the cap:
`python app/server.py run <name> --only <ids> --max-usd <cap>`; tests whose estimate would pass the
cap are held back. Haiku verdicts on borderline layout items vary
between runs; open the screenshot yourself before calling something a bug.

### 5. Finish

```
python app/server.py finish <name>
```

`finish` validates the manifest, runs every non-agentic test (slow ones included) so the board
opens with results, and exits non-zero if any test could not run at all (status `error`: a setup
problem you must fix, not a finding). Repeat until it ends with "Ready". Then, if the code changed
under you during setup, run `finish` once more: results must be from the final code.

### 6. Report to the person

One short message:

- per project: what was surfaced and what was added (by group), what passes, what fails and why,
  known issues found (the bugs), what was skipped and why, and the assumptions you made;
- AI spend so far, if any;
- then exactly: **"Double-click Start Verifier in the Verifier folder to see the results and run
  tests"** (`Start Verifier.cmd` on Windows, `Start Verifier.command` on macOS, `start-verifier.sh`
  on Linux). It opens the board in their browser; keeping its window open keeps Verifier running.

Do not commit or push anything in the project unless asked.

## Writing good tests (lessons from covering 36 real projects)

**Never test in place.** Almost every project writes somewhere it should not: a data folder next
to the code, an output folder that holds something installed, a live database, a settings file, the
Recycle Bin. Build in a throwaway copy (`vkit.work_copy`), point data at the copy with an environment
variable or argument, replace anything external with a stand-in (`vkit.fixtures.fake_server`, a fake
module, `page.route` in the browser), and wrap the run in `vkit.guard.untouched([real paths])` so
the test fails if real data changed.

**Never run an app on its usual fixed port.** Use `ui.free_port()` and pass it in. If the app only
supports a fixed port, check `ui.port_free(port)` first and skip with a reason when it is taken:
some apps kill whatever else holds "their" port, and on Windows two servers can share one port.

**Use the world's own judge for `external`.** The game's own data reports and loader, ExifRead for
EXIF, SciPy for image geometry, Astropy for positions, TA-Lib for indicators, LibRaw for raw files, a
reference routing engine. Set the test up even if the tool is not installed (it skips with the install
command). Stored copies of reference data go stale: one test should compare the stored copy with
what the tool produces today.

**Docs drift is the commonest real bug.** README says 512 and the code makes 509; a guide lists
commands that moved. A cheap `assert` test that parses the doc and checks it against the code finds
these every time. An agentic test can do the same for prose; give the judge every file its rubric
names, or it fails for lack of evidence.

**Fixtures must be realistic.** Synthetic scenes that share one background, EXIF numbers written
as floats where cameras write rationals, a "bright" pixel darker than the "dark" one: each produced
false failures. `vkit.fixtures.photo()` writes camera-style EXIF on a varied random scene.

**State leaks between tests.** A test that saves something to the app shifts every later test.
Undo at the end of each test, or give each test its own app instance when that is cheap.

**Slow builds multiply.** Put everything that shares one expensive build into one entry (pytest
cases in one file can share a module fixture), and mark truly slow tests `"slow": true` with
`"est_seconds"`, so Run all stays quick. Give every test a realistic `timeout`.

**Pages and pictures.** `vkit.ui` drives the installed Chrome or Edge (or Playwright's Chromium).
Fail on any page error (`ui.no_errors`). A canvas can be busy and still wrong: compare with a saved
picture (`ui.same_as_baseline`, in its own test function, type `regression`) rather than only
checking it is not blank. GPU pages need `ui.page(..., gpu=True)`. One Playwright per process.

**Desktop apps.** Qt runs offscreen with `vkit.qt_env()`, which also sets the font folder;
without it text renders as boxes and an AI judge reads nothing.

**A skip that hides a failure is worse than a failure.** Skip only for a stated, expected reason
(no Docker, no installed game, no commit yet). Never catch an unexpected exception and skip.

**Platform traps.** Use a list for `run` (`["{venv}", "-m", "vkit.pt", "..."]`) when arguments
hold spaces or quotes; `cmd` quoting breaks long strings. Remove junctions with `os.rmdir`, never
`rmtree` (`work_copy` does this). Microsoft Store Python redirects new `%APPDATA%` folders, so pass
data locations explicitly. Output is UTF-8 (`PYTHONIOENCODING` is set for every test). `localhost`
and `127.0.0.1` are different hosts to an app's host check.

**Agentic tests** use `vkit.agent.judge(task, rubric, files)`: a one-line task, a rubric of
observable yes/no items, and the few files or screenshots (`ui.shot`) it needs. Small model,
read-only tools, a hard budget per run, and a passed judgement is not paid for again while its
files are unchanged. Set `"type": "agentic"` and `"est_cost_usd"`. Develop them against
`vkit.fixtures.fake_claude` first, at no cost. A runner written in another language finds the
claude command with `python -m vkit.agent --which`. Cost is read only from the
`VERIFIER_COST_USD=` lines the judge prints; a line `VERIFIER_ERROR=1` says nothing could be judged
(shown as `error`, not `fail`). The listed files are sent to Claude: never list private or real data.

**Write the summary from the code you read:** 2 to 4 sentences on what the test checks, why it
matters and what a failure most likely means. Not a restatement of the title.

## Reference

### verifier.json

```json
{
  "name": "my-project",
  "venv": ".venv",
  "env": {"MY_APP_DATA": "{root}/_verify/tmpdata"},
  "tests": [
    {
      "id": "solver_converges",
      "group": "algorithmic",
      "type": "assert",
      "title": "Solver converges on the unit case",
      "summary": "2 to 4 sentences written after reading the source.",
      "file": "_verify/algorithmic/test_solver.py",
      "run": ["{venv}", "-m", "vkit.pt", "_verify/algorithmic/test_solver.py"],
      "timeout": 120
    }
  ]
}
```

| Key | Rule |
|---|---|
| `name` | Shown in the board's project list. Unique on the machine. |
| `venv` | Optional. The project's own environment (folder or Python executable), relative to the project. |
| `env` | Optional. Environment variables for every test (a test's own `env` adds to it). |
| `id` | Unique, stable: letters, digits, `_ . -`. |
| `group` | Free-form area heading: `algorithmic`, `backend`, `data`, `ui`, `ai`, ... |
| `type` | `assert` (default), `regression`, `external` or `agentic`. |
| `title`, `description` | Short and plain. `description` is optional. |
| `summary` | Your own words, after reading the source. |
| `file` | The source the board shows. Inside the project. |
| `run` | A shell command string, or a list of arguments (no shell). Run from the project folder. |
| `cwd` | Optional. Folder to run in, relative to the project. |
| `timeout` | Seconds, default 120. Past it the test is stopped and shown as `error`. |
| `slow` | `true` leaves it out of Run all unless "Include slow tests" is ticked. Add `est_seconds`. |
| `est_seconds` | Optional. Expected run time, used for time estimates until the test has run once. |
| `known_issue` | A reported bug this test exposes, in one line. Shown amber; loud when it passes. |
| `est_cost_usd` | Agentic tests: your estimate of one run's cost. |
| `junit` | Optional. A JUnit XML report the command writes, for per-case results. |

Placeholders in `run`, `cwd` and `env`: `{py}` the shared test Python (pytest, Playwright, Pillow,
plus whatever `env install` added), `{venv}` the project's own Python, `{root}` the project folder,
`{kit}` Verifier's `app` folder. The kit's `vkit` package is importable from every test. Do not
create an environment per project; use the project's own or the shared one.

### Commands

| Command | What it does |
|---|---|
| `doctor [--json]` | Checks Python, the shared environment, a browser, git, Node, claude and the registered projects; prints a fix for each problem. |
| `env` / `env install PKG ...` | Creates the shared environment (with a browser for page tests) / adds packages to it. |
| `init PROJECT [--name N] [--venv DIR]` | Creates `_verify/` and registers the project. |
| `define PROJECT SPEC [--remove IDS]` | Adds or replaces tests by id after validating them. `SPEC` may be `-` for stdin. |
| `check [PROJECT]` | Validates one manifest, or every registered one. |
| `run PROJECT [--only IDS] [--agentic] [--slow] [--max-usd N]` | Runs tests in the terminal, one line each. Exits 1 on a failure. Agentic tests are held back past the spend cap (default $2). |
| `run-all [--agentic] [--slow] [--max-usd N] [--json FILE]` | The same for every registered project, with one cap for all of them. |
| `snapshot PROJECT [--only IDS]` | Saves baselines for regression tests (explicit, never automatic). |
| `finish PROJECT` | Validates, runs everything but agentic tests, and says whether setup is done. |
| `add PROJECT`, `stamp PROJECT`, `remove NAME`, `list` | Register an existing `_verify/`, refresh summary stamps, unregister, list. |
| *(no command)* `[--open] [--port N]` | Starts the board, or shows the one already running. |

`PROJECT` is a registered name or a folder.

### vkit helpers

- `vkit.skip(reason)`, `vkit.need("module", ...)`: end as skipped, with the reason.
- `python -m vkit.pt <pytest args>`: pytest with per-case results and failed-case re-runs.
- `python -m vkit.regress _verify/probe.py [--link node_modules] [--tol 1e-9] [--python PATH]`: the
  probe prints one JSON value; compared with the last commit, else with `_verify/baseline/`.
- `vkit.work_copy(paths, link=(), root=".")`: temporary copy; `link` folders are linked, never deleted.
- `vkit.guard.untouched(paths, hash=False)`: fails if anything under those paths changed.
- `vkit.fixtures`: `photo(path, exif=...)`, `fake_server(routes)`, `fake_claude(folder, items=...)`,
  `git_repo(files)`.
- `vkit.ui`: `static(folder)`, `server(cmd, url)` (kills the whole process tree afterwards),
  `free_port()`, `port_free(port)`, `page(url, width=, height=, offline=, gpu=, init=)`,
  `no_errors(page)`, `no_overflow(page)`, `canvas_varies(page, selector)`, `shot(page, name)` (saved to
  `_verify/.shots/`, shown on the board), `same_as_baseline(page, name, selector=None, tol=0.02)`.
- `vkit.site.broken_links(folder)`, `vkit.site.check_pages(folder, pages)`: every static site.
- `vkit.node(...)`, `vkit.node_json(code)`: run Node, or ES-module code returning JSON.
- `vkit.gltf.validate(files)`: Khronos glTF validator (`npm install --prefix ~/.verifier/node gltf-validator`).
- `vkit.agent.judge(task, rubric, files)`: the AI judge. `vkit.qt_env()`: offscreen Qt with fonts.
- `vkit.project_root()`, `vkit.snapshot_mode()`: for helpers of your own.

### Rules

- A failing test is the board working. Never loosen a tolerance, edit an expectation or delete a
  test to turn it green.
- Do not invent expected values. Take them from the project's docs, a trusted tool, or a property
  that must hold; list anything you assumed.
- Only `_verify/` is added to a project. No dependencies are added to the project for Verifier.
- No real or sensitive data in tests, no network unless the project is about the network (then
  stand-ins), fixed random seeds.
- Do not commit or push unless asked. The board stays on 127.0.0.1.

### Keeping it current

When a test file changes, update its `summary` in the same change and run `define` (or `stamp`).
When a bug is found, add the test first, watch it fail, then fix the code. To cover another project,
repeat "Setting up projects" for it. When the person moves a project, run `init` in its new place;
that updates the existing entry.

## Changing Verifier itself

Read `CONTRIBUTING.md`. In short: the runtime is standard-library Python 3.9+ and one HTML file with
no build step, no packages, no network; run `python -m unittest discover -s app/tests`, and the full
self-test with `python app/server.py add .` then `python app/server.py finish verifier`.
