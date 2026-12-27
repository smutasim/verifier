"""AI judge for agentic tests. Claude reads files or screenshots and grades a short rubric.

    from vkit import agent
    agent.judge("Check that the README's usage matches the code.",
                {"commands": "Every command in README.md exists in cli.py", ...},
                files=["README.md", "cli.py"])

Read-only tools, small model, hard per-run budget. Prints VERIFIER_COST_USD for the board.
A judgement that passed is not paid for again while the task, rubric and every listed file are
unchanged (VERIFIER_FORCE=1, or the board's "Run again anyway", re-runs it).
Set VERIFIER_CLAUDE_CMD to test without spending, VERIFIER_MODEL / VERIFIER_BUDGET_USD to change limits.
`python -m vkit.agent --which` prints the claude command, for runners written in other languages.
"""
import hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path
from vkit import skip, project_root

IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


def locate_claude():
    """The Claude Code command, or None: VERIFIER_CLAUDE_CMD, PATH, the native installer's folders,
    then the copy bundled with the VS Code, Cursor or Windsurf extension."""
    cmd = os.environ.get("VERIFIER_CLAUDE_CMD")
    if cmd:
        return cmd
    exe = shutil.which("claude")
    if exe:
        return exe
    home = Path.home()
    for p in (home / ".local/bin/claude.exe", home / ".local/bin/claude", home / ".claude/local/claude.exe",
              home / ".claude/local/claude"):
        if p.is_file():
            return str(p)
    found = []
    for ext in (".vscode", ".cursor", ".windsurf", ".vscode-insiders"):
        found += (home / ext / "extensions").glob("anthropic.claude-code-*/resources/native-binary/claude*")
    found.sort(key=lambda p: [int(n) for n in re.findall(r"\d+", p.parts[-4])])
    return str(found[-1]) if found else None


def find_claude():
    exe = locate_claude()
    if not exe:
        skip("the claude command (Claude Code) is not installed, so AI-judged tests cannot run on this machine")
    return exe


def _cache_key(task, rubric, files, model, max_turns):
    h = hashlib.sha256(json.dumps([task, rubric, model, max_turns], sort_keys=True).encode())
    for f in files:
        h.update(str(f).encode())
        try:
            h.update(Path(f).read_bytes())
        except OSError:
            h.update(b"<missing>")
    return h.hexdigest()[:24]


def _cache():
    return project_root() / "_verify" / ".judge-cache.json"


def judge(task, rubric, files=(), max_turns=12, cache=True):
    files = [str(f) for f in files]
    for f in files:
        if Path(f).suffix.lower() in IMAGES:
            print("VERIFIER_SHOWN=" + str(Path(f).resolve()), flush=True)   # the board shows what the AI looked at
    model = os.environ.get("VERIFIER_MODEL", "haiku")
    key = _cache_key(task, rubric, files, model, max_turns)
    cached = {}
    if cache:
        try:
            cached = json.loads(_cache().read_text("utf-8"))
        except (OSError, ValueError):
            cached = {}
        if key in cached and os.environ.get("VERIFIER_FORCE") != "1":
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(cached[key].get("at", 0)))
            print("VERIFIER_CACHED=1")
            print(f"Not re-run: the task, the rubric and all {len(files)} files it reads are unchanged since it passed "
                  f"on {when}, so nothing was spent. Use 'Run again anyway' on the board to judge it again.")
            return
    items = "\n".join(f'- "{k}": {v}' for k, v in rubric.items())
    prompt = (f"You are a strict tester. {task}\n\n"
              + ("Read these files (paths relative to the current folder) with the Read tool:\n"
                 + "\n".join(f"- {f}" for f in files) + "\n\n" if files else "")
              + "Grade each item below on evidence you actually saw. An item passes only if it is clearly true.\n"
              + items
              + '\n\nReply with ONLY this JSON, no other text:\n'
              + '{"items":[{"id":"<item id>","pass":true,"evidence":"<one sentence>"}]}')
    exe = find_claude()
    cmd = [exe, "-p", "--output-format", "json", "--model", model,
           "--max-turns", str(max_turns), "--max-budget-usd", os.environ.get("VERIFIER_BUDGET_USD", "0.30"),
           "--allowedTools", "Read,Glob,Grep", "--disallowedTools", "Bash,PowerShell,Edit,Write,NotebookEdit,WebFetch,WebSearch,Agent",
           "--strict-mcp-config", "--setting-sources", ""]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDECODE", "CLAUDE_CODE"))}
    shell = bool(os.environ.get("VERIFIER_CLAUDE_CMD"))
    r = subprocess.run(exe + " " + subprocess.list2cmdline(cmd[1:]) if shell else cmd,
                       input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=600, env=env, shell=shell)
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print("VERIFIER_ERROR=1")            # nothing was judged: shown as "error", not as a failed check
        sys.exit(f"ERROR: unreadable reply from claude (exit {r.returncode}):\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
    if out.get("total_cost_usd") is not None:
        print("VERIFIER_COST_USD=" + str(round(out["total_cost_usd"], 4)))
    text = out.get("result") or ""
    m = re.search(r"\{.*\}", text, re.S)
    try:
        graded = {i["id"]: i for i in json.loads(m.group(0))["items"]}
    except Exception:
        print("VERIFIER_ERROR=1")
        sys.exit(f"ERROR: no verdict ({out.get('subtype')}): {text[:1500]}")
    failed = 0
    for key_, want in rubric.items():
        g = graded.get(key_, {"pass": False, "evidence": "not graded"})
        ok = g.get("pass") is True
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {key_}: {g.get('evidence', '')}")
        if not ok:
            print(f"     expected: {want}")
    if failed:
        sys.exit(1)
    print(f"all {len(rubric)} items passed")
    if cache:
        cached[key] = {"at": time.time()}
        cached = dict(sorted(cached.items(), key=lambda kv: kv[1].get("at", 0))[-200:])
        try:
            _cache().parent.mkdir(parents=True, exist_ok=True)
            _cache().write_text(json.dumps(cached), "utf-8")
        except OSError:
            pass


if __name__ == "__main__":
    if sys.argv[1:] == ["--which"]:
        exe = locate_claude()
        print(exe or "")
        sys.exit(0 if exe else 1)
    sys.exit("usage: python -m vkit.agent --which")
