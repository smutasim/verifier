# Contributing to Verifier

1. Fork or branch, change the code.
2. Run the unit tests (standard library only): `python -m unittest discover -s app/tests`
3. Run the full self-test, which drives the board in a browser:
   `python app/server.py env`, `python app/server.py add .`, then `python app/server.py finish verifier`
4. Open a pull request. The same checks run on Windows, Linux and macOS
   (`.github/workflows/tests.yml`).

These are the rules a change has to respect:

- The runtime is `app/server.py` and `app/index.html`: standard-library Python 3.9+, no build step,
  no packages, no CDN links, fonts or telemetry. The page must work offline. Test helpers live in
  `app/lib/vkit/` and may use the shared environment's packages (`app/requirements.txt`).
- The server binds to 127.0.0.1 only and keeps the token and Host checks, because it runs the shell
  commands in each project's `verifier.json`. Files are only read from inside a project (pictures:
  inside its `_verify/`).
- `error` (the harness could not run the test) stays distinct from `fail` (the test ran and failed)
  and `skip` (exit code 77: a tool or baseline is missing).
- Never test against a real project; use the temporary projects the existing tests build.
- Add a test in `app/tests/` (or `_verify/` for browser behaviour) for each behaviour change.
- If you change the `verifier.json` format or a command, update `AGENTS.md` in the same change.
  `_verify/test_docs.py` checks that the two agree.
- Keep the launchers working on all three platforms: `Start Verifier.cmd` (CRLF line endings),
  `Start Verifier.command` and `start-verifier.sh` (LF, executable).
