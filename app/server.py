#!/usr/bin/env python3
"""Verifier: a local test board for any project. Standard library only, Python 3.9 or newer.

Start the board, or show the one already running:
    python app/server.py [--open] [--port N]

Set up projects (what an AI assistant runs while following AGENTS.md):
    python app/server.py doctor [--json]               what this machine has and lacks, with a fix for each
    python app/server.py env [install PKG ...]         create the shared test environment, or add packages to it
    python app/server.py init PROJECT [--name N] [--venv DIR]
    python app/server.py define PROJECT SPEC.json [--remove ID,ID]
    python app/server.py check [PROJECT]
    python app/server.py snapshot PROJECT [--only ID,ID]
    python app/server.py finish PROJECT

Run tests without the board:
    python app/server.py run PROJECT [--only ID,ID] [--agentic] [--slow] [--max-usd N]
    python app/server.py run-all [--agentic] [--slow] [--max-usd N] [--json FILE]

Registry:
    python app/server.py add PROJECT | stamp PROJECT | remove NAME | list

PROJECT is a registered name or a project folder. In a test's "run", {py} is the shared test
Python, {venv} the project's own (the manifest's "venv"), {root} the project folder and {kit}
this folder. Exit code 77 means "skipped". run and run-all exit 1 when a test fails or cannot run
(known issues and skips do not count), so they work in scripts and CI. The server binds to 127.0.0.1 only and needs a
per-launch token, because it runs the commands in each project's verifier.json.
"""
import argparse, hashlib, json, os, queue, re, secrets, shutil, signal, socket, socketserver, subprocess, sys, tempfile, \
    threading, time, webbrowser, urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

HERE = Path(__file__).resolve().parent
LIB = HERE / "lib"                # only this goes on tests' PYTHONPATH: vkit, and nothing a project could mistake for its own module
VERSION = "2.0.0"
SKIP_CODE = 77
TYPES = ("assert", "regression", "external", "agentic")
HISTORY = 10                     # runs kept per test, for the history dots and flaky detection
OUT_READ = 4_000_000             # bytes of output searched for costs and pictures
OUT_TAIL = 6000                  # characters of output kept per run
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
TEST_KEYS = {"id", "group", "type", "title", "description", "summary", "summary_of", "file", "run", "cwd", "env",
             "timeout", "slow", "est_seconds", "known_issue", "est_cost_usd", "junit"}
TOP_KEYS = {"name", "description", "venv", "env", "tests"}
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
GITIGNORE = [".results.json", ".shots/", ".judge-cache.json", "__pycache__/"]
MISSING = {
    "py": "Verifier's shared test environment is not set up. Run: python app/server.py env  (in the Verifier folder)",
    "venv": "The project's own environment (\"venv\" in verifier.json) was not found. Create it, or fix the \"venv\" entry.",
}


class SetupError(Exception):
    """The harness could not run the test: reported as status "error", never as "fail"."""


# ---------------------------------------------------------------------------- places

def home():
    """Machine-wide Verifier data: registry, shared environment, server.json. Never inside the kit,
    so pulling or switching branches here cannot touch it. Override with VERIFIER_HOME."""
    h = Path(os.environ.get("VERIFIER_HOME") or Path.home() / ".verifier")
    h.mkdir(parents=True, exist_ok=True)
    return h


def reg_path():
    return home() / "projects.json"


def server_file():
    return home() / "server.json"


def env_dir():
    return Path(os.environ.get("VERIFIER_ENV") or home() / "env")


def env_python(d=None):
    d = Path(d or env_dir())
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def shared_python():
    """The shared test Python, or None when it has not been set up yet (python app/server.py env)."""
    if os.environ.get("VERIFIER_PY"):
        return os.environ["VERIFIER_PY"]
    py = env_python()
    return str(py) if py.exists() else None


def read_json(path, default=None):
    for _ in range(20):
        try:
            return json.loads(Path(path).read_text("utf-8"))
        except (FileNotFoundError, ValueError):
            return default
        except PermissionError:      # Windows: another process is replacing the file this instant
            time.sleep(0.05)
    return default


def write_json(path, data, indent=None):
    """Write via a temporary file and an atomic rename, so a reader never sees half a file and two
    writers (the board and a terminal run) never leave a corrupt one."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=indent), "utf-8")
    for _ in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------- registry and manifests

def registry():
    return read_json(reg_path(), {}) or {}


def save_registry(reg):
    write_json(reg_path(), reg, indent=2)


def root_of(name):
    p = registry().get(name)
    return Path(p) if p else None


def manifest_path(root):
    return Path(root) / "_verify" / "verifier.json"


def manifest(root):
    return json.loads(manifest_path(root).read_text("utf-8-sig"))      # -sig: Windows editors may add a BOM


def manifest_or_exit(root):
    """The manifest for a terminal command, or a plain message instead of a traceback."""
    try:
        m = manifest(root)
    except FileNotFoundError:
        sys.exit(f"No _verify/verifier.json in {root}. Run init first: python app/server.py init \"{root}\"")
    except (OSError, ValueError) as e:
        sys.exit(f"Cannot read {manifest_path(root)}: {e}")
    if not isinstance(m, dict) or not isinstance(m.get("tests"), list):
        sys.exit(f"{manifest_path(root)} must be an object with a \"tests\" list.")
    return m


def usable_tests(m):
    """The entries that can be listed and run; check_manifest reports the others."""
    tests = m.get("tests") if isinstance(m, dict) else None
    return [t for t in tests if isinstance(t, dict) and isinstance(t.get("id"), str)] if isinstance(tests, list) else []


def save_manifest(root, m):
    write_json(manifest_path(root), m, indent=2)


def results_file(root):
    return Path(root) / "_verify" / ".results.json"


def load_results(root):
    r = read_json(results_file(root), {})
    return r if isinstance(r, dict) else {}


def src_hashes(root, rel):
    """(hash, hash of the raw bytes). The first ignores line endings, which git changes between machines."""
    try:
        raw = (Path(root) / rel).read_bytes()
    except (OSError, TypeError, ValueError):
        return None, None
    return tuple(hashlib.sha1(b).hexdigest()[:10] for b in (raw.replace(b"\r\n", b"\n"), raw))


def src_hash(root, rel):
    return src_hashes(root, rel)[0]


def summary_is_stale(root, t):
    """The source changed after its summary was written. Raw hashes are what older versions stored."""
    now = src_hashes(root, t.get("file"))
    return bool(t.get("summary") and t.get("summary_of") and now[0] and t["summary_of"] not in now)


def resolve_project(arg):
    """A registered name or a folder -> (name, root). Raises SystemExit with a plain message."""
    if not arg:
        sys.exit("Name a project: its registered name or its folder.")
    reg = registry()
    if arg in reg:
        return arg, Path(reg[arg])
    root = Path(arg).expanduser().resolve()
    if manifest_path(root).exists():
        return manifest_or_exit(root).get("name") or root.name, root
    known = ", ".join(sorted(reg)) or "none yet"
    sys.exit(f"No project called '{arg}' and no _verify/verifier.json in that folder. Registered: {known}")


def register(root, name):
    """Add name -> root to the registry, replacing any earlier name of the same folder. Refuses a name
    that already belongs to another live folder."""
    root = Path(root).resolve()
    reg = registry()
    old = reg.get(name)
    if old and Path(old).resolve() != root and manifest_path(old).exists():
        sys.exit(f"The name '{name}' is already used by {old}. Give this project another name "
                 f"(the \"name\" in its verifier.json, or --name).")
    reg = {k: v for k, v in reg.items() if k == name or Path(v).resolve() != root}
    reg[name] = str(root)
    save_registry(reg)


def ensure_gitignore(root):
    gi = Path(root) / "_verify" / ".gitignore"
    have = gi.read_text("utf-8").splitlines() if gi.exists() else []
    add = [x for x in GITIGNORE if x not in have]
    if add:
        gi.write_text("\n".join([*have, *add]) + "\n", "utf-8")


# ---------------------------------------------------------------------------- validation

def venv_python(root, m):
    v = m.get("venv")
    if not v or not isinstance(v, str):
        return None
    p = (Path(root) / v)
    if p.is_file():
        return str(p)
    for c in ("Scripts/python.exe", "bin/python", "python.exe", "bin/python3"):
        if (p / c).exists():
            return str(p / c)
    return None


def check_manifest(root, m=None):
    """(errors, warnings) for a project's verifier.json. Errors stop a test from running at all."""
    root = Path(root)
    errors, warnings = [], []
    if m is None:
        if not root.is_dir():
            return [f"the project folder {root} does not exist"], []
        try:
            m = manifest(root)
        except FileNotFoundError:
            return ["_verify/verifier.json is missing"], []
        except ValueError as e:
            return [f"_verify/verifier.json is not valid JSON: {e}"], []
    if not isinstance(m, dict) or not isinstance(m.get("tests"), list):
        return ["verifier.json must be an object with a \"tests\" list"], []
    if not isinstance(m.get("name"), str) or not m["name"].strip():
        errors.append("\"name\" is missing")
    for k in set(m) - TOP_KEYS:
        warnings.append(f"unknown top-level key \"{k}\" (typo?)")
    if m.get("venv") and not venv_python(root, m):
        errors.append(f"\"venv\": no Python found in {m['venv']}")
    if "env" in m and not (isinstance(m["env"], dict) and all(isinstance(v, str) for v in m["env"].values())):
        errors.append("\"env\" must map names to strings")
    seen = set()
    for i, t in enumerate(m["tests"]):
        if not isinstance(t, dict):
            errors.append(f"tests[{i}] is not an object")
            continue
        tid = t.get("id")
        w = f"test {tid or '#' + str(i)}"
        if not isinstance(tid, str) or not ID_RE.match(tid):
            tid = None
            errors.append(f"{w}: \"id\" must be letters, digits, _ . - (not starting with _ . or -)")
        elif tid in seen:
            errors.append(f"{w}: id used twice")
        seen.add(tid)
        for k in set(t) - TEST_KEYS:
            warnings.append(f"{w}: unknown key \"{k}\" (typo?)")
        if t.get("type", "assert") not in TYPES:
            errors.append(f"{w}: \"type\" must be one of {', '.join(TYPES)}")
        run = t.get("run")
        if isinstance(run, list):
            ok = bool(run) and all(isinstance(a, str) for a in run)
            text = " ".join(run) if ok else ""
        else:
            ok = isinstance(run, str) and bool(run.strip())
            text = run if ok else ""
        if not ok:
            errors.append(f"{w}: \"run\" must be a command string or a list of arguments")
        if "{venv}" in text and not m.get("venv"):
            errors.append(f"{w}: uses {{venv}} but verifier.json has no \"venv\"")
        if "{py}" in text and not shared_python():
            warnings.append(f"{w}: uses {{py}}, and the shared test environment is not set up (python app/server.py env)")
        f = t.get("file")
        if not f:
            warnings.append(f"{w}: no \"file\", so the board has no source to show")
        elif not isinstance(f, str):
            errors.append(f"{w}: \"file\" must be a path inside the project")
        else:
            p = (root / f).resolve()
            try:
                p.relative_to(root.resolve())
                if not p.is_file():
                    errors.append(f"{w}: file {f} does not exist")
            except ValueError:
                errors.append(f"{w}: file {f} is outside the project")
        if "cwd" in t and not (isinstance(t["cwd"], str) and (root / t["cwd"].replace("{root}", str(root))).is_dir()):
            errors.append(f"{w}: cwd {t.get('cwd')} is not a folder in the project")
        if "env" in t and not (isinstance(t["env"], dict) and all(isinstance(v, str) for v in t["env"].values())):
            errors.append(f"{w}: \"env\" must map names to strings")
        for k in ("timeout", "est_seconds", "est_cost_usd"):
            if k in t and not (isinstance(t[k], (int, float)) and not isinstance(t[k], bool) and t[k] > 0):
                errors.append(f"{w}: \"{k}\" must be a positive number")
        if "slow" in t and not isinstance(t["slow"], bool):
            errors.append(f"{w}: \"slow\" must be true or false")
        if "known_issue" in t and not (isinstance(t["known_issue"], str) and t["known_issue"].strip()):
            errors.append(f"{w}: \"known_issue\" must be a short note saying what is wrong")
        if t.get("type") == "agentic" and "est_cost_usd" not in t:
            warnings.append(f"{w}: agentic test without \"est_cost_usd\"; the board will guess $0.50 a run")
        if not t.get("summary"):
            warnings.append(f"{w}: no \"summary\"")
    return errors, warnings


# ---------------------------------------------------------------------------- running a test

TOKEN = secrets.token_urlsafe(16)
LOCK = threading.Lock()
JOBS = queue.Queue()
BUSY = {"running": None, "queued": []}  # entries are [project, test id]
PENDING = {}                            # (project, id) -> its queued job, so Stop can cancel exactly that job
PROC = {"p": None, "cancel": False}     # the running test process
IGNORED = set()                         # projects whose _verify/.gitignore was brought up to date
GIT_CACHE = {}                          # root -> (time, info); git is asked at most every 5 s
PORT = 0
SERVER = None                           # the running board's server, so it can be shut down (tests)


def kill_tree(p):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def git_info(root, fresh=False):
    hit = GIT_CACHE.get(str(root))
    if hit and not fresh and time.time() - hit[0] < 5:
        return hit[1]
    info = _git_info(root)
    GIT_CACHE[str(root)] = (time.time(), info)
    return info


def _git_info(root):
    def g(*a):                          # no optional locks: polling must never get in the way of the user's own git
        return subprocess.run(["git", "--no-optional-locks", *a], cwd=root, capture_output=True, text=True, timeout=10)
    try:
        sha = g("rev-parse", "--short", "HEAD")
        if sha.returncode:
            return None
        return {"sha": sha.stdout.strip(), "dirty": bool(g("status", "--porcelain").stdout.strip())}
    except Exception:
        return None


def test_env(root=None, tid=None):
    env = dict(os.environ)
    for k in ("VERIFIER_SNAPSHOT", "VERIFIER_FORCE", "VERIFIER_PT_SELECT", "VERIFIER_CASES"):
        env.pop(k, None)                # run modes are set per run, never inherited
    env["PYTHONPATH"] = os.pathsep.join(x for x in [str(LIB), env.get("PYTHONPATH")] if x)
    env.update(VERIFIER_KIT=str(HERE), PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
               PYTHONNOUSERSITE="1")
    py = shared_python()
    if py:
        env["VERIFIER_PY"] = py
    if root:
        env["VERIFIER_ROOT"] = str(root)
    if tid:
        env["VERIFIER_TEST_ID"] = tid
    env.pop("PYTHONUSERBASE", None)     # Microsoft Store Python sets this; it shadows a project's own packages
    for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMBA_NUM_THREADS"):
        env.setdefault(k, "2")          # tests must not take over the machine
    node = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs"
    if os.name == "nt" and node.is_dir():
        env["PATH"] = env.get("PATH", "") + os.pathsep + str(node)
    return env


def expand(value, ph, quote):
    def rep(mt):
        v = ph[mt.group(1)]
        if v is None:
            raise SetupError(MISSING[mt.group(1)])
        return f'"{v}"' if quote else v
    return re.sub(r"\{(py|venv|root|kit)\}", rep, value)


def command(root, m, test):
    """(argv or shell string, use shell, cwd, env) for a test. A list "run" never goes through a shell,
    so paths with spaces and quotes survive on every platform."""
    root = Path(root)
    ph = {"py": shared_python(), "venv": venv_python(root, m), "root": str(root), "kit": str(HERE)}
    run = test["run"]
    env = test_env(root, test["id"])
    for k, v in {**(m.get("env") or {}), **(test.get("env") or {})}.items():
        env[k] = expand(str(v), ph, False)
    if isinstance(run, list):
        cmd = [expand(str(a), ph, False) for a in run]
        exe = shutil.which(cmd[0], path=env.get("PATH")) if not os.path.dirname(cmd[0]) else None
        if exe:
            cmd[0] = exe                # finds npm.cmd and friends on Windows
        shell = False
    else:
        cmd, shell = expand(run, ph, True), True
    cwd = root / expand(test.get("cwd", "."), ph, False)
    if not cwd.is_dir():
        raise SetupError(f"cwd {cwd} does not exist")
    return cmd, shell, cwd, env


def shot_times(root):
    d = Path(root) / "_verify" / ".shots"
    try:
        return {p.relative_to(root).as_posix(): p.stat().st_mtime_ns for p in d.rglob("*") if p.suffix.lower() in IMAGES}
    except OSError:
        return {}


def read_junit(path):
    """Per-case results from a JUnit XML report (pytest, jest, vitest, go-junit-report, ...)."""
    tree = ET.parse(path)
    passed, failed, skipped = [], [], []
    for tc in tree.iter("testcase"):
        name = "::".join(x for x in (tc.get("classname"), tc.get("name")) if x)
        kids = {c.tag for c in tc}
        (failed if kids & {"failure", "error"} else skipped if "skipped" in kids else passed).append(name)
    return {"passed": passed, "failed": failed, "skipped": skipped}


def merge_rerun(old, select, cases, code):
    """Cases and status after re-running only the failed cases `select`. A case counts as fixed only if it
    really ran and passed: one that was renamed, removed or never reached stays failed."""
    failed, skipped = set(cases.get("failed", [])), set(cases.get("skipped", []))
    passed = set(cases.get("passed", [])) - failed
    still = [i for i in select if i not in passed and i not in skipped] + sorted(failed - set(select))
    gone = [i for i in select if i not in passed | skipped | failed]
    now_skipped = len([i for i in select if i in skipped and i not in passed | failed])
    out = {"total": old.get("total", len(select)), "passed": old.get("passed", 0) + len([i for i in select if i in passed]),
           "failed": len(still), "skipped": old.get("skipped", 0) + now_skipped, "failed_ids": still, "rerun": True}
    return out, "pass" if not still and code in (0, SKIP_CODE) else "fail", gone


def summarize_cases(c):
    failed = list(dict.fromkeys(c.get("failed", [])))
    passed = [x for x in dict.fromkeys(c.get("passed", [])) if x not in failed]
    skipped = [x for x in dict.fromkeys(c.get("skipped", [])) if x not in failed and x not in passed]
    out = {"total": len(failed) + len(passed) + len(skipped), "passed": len(passed), "failed": len(failed),
           "skipped": len(skipped), "failed_ids": failed[:200]}
    if c.get("rerun"):
        out["rerun"] = True
    return out


def run_test(name, tid, opts=None, root=None):
    """Run one test and store its result. opts: cases (re-run only the failed cases), force (agentic:
    ignore the cache), snapshot (save baselines instead of comparing)."""
    opts = opts or {}
    root = Path(root) if root else root_of(name)
    t0, rec = time.time(), {"at": time.time()}
    test, prev, select, cases_file, shots_before = None, {}, None, None, {}
    try:
        if root is None or not manifest_path(root).exists():
            raise SetupError(f"The project folder for '{name}' was not found ({root}). If it moved, register it again.")
        prev = load_results(root).get(tid) or {}
        shots_before = shot_times(root)
        m = manifest(root)
        test = next((t for t in usable_tests(m) if t["id"] == tid), None)
        if not test:
            raise SetupError(f"There is no test '{tid}' in verifier.json.")
        cmd, shell, cwd, env = command(root, m, test)
        fd, cases_file = tempfile.mkstemp(prefix="verifier-cases-", suffix=".json")
        os.close(fd)
        env["VERIFIER_CASES"] = cases_file
        if opts.get("cases"):
            old = prev.get("cases") or {}
            select = old.get("failed_ids") if old.get("rerun") else None
            if not select:
                raise SetupError("There are no failed cases to re-run.")
            if len(select) < old.get("failed", 0) or any(i.endswith("(could not be collected)") for i in select):
                select = None           # not every failure can be picked by name: run the whole test
            else:
                env["VERIFIER_PT_SELECT"] = json.dumps(select)
        if opts.get("force"):
            env["VERIFIER_FORCE"] = "1"
        if opts.get("snapshot"):
            env["VERIFIER_SNAPSHOT"] = "1"
        if test.get("junit"):
            (root / test["junit"]).unlink(missing_ok=True)      # never read a report left by an earlier run
        kw = ({"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {"start_new_session": True})
        timeout = float(test.get("timeout", 120))
        # Output goes to a file, not a pipe: a process the test leaves behind would hold a pipe open and block us.
        with tempfile.TemporaryFile() as log:
            p = subprocess.Popen(cmd, shell=shell, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, **kw)
            PROC["p"] = p
            if PROC["cancel"]:              # Stop was pressed while the process was starting
                kill_tree(p)
            try:
                p.wait(timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_tree(p)
                p.wait(30)
            log.seek(max(0, log.seek(0, os.SEEK_END) - OUT_READ))
            out = log.read().decode("utf-8", "replace").replace("\r\n", "\n")
        if not timed_out:
            status = {0: "pass", SKIP_CODE: "skip"}.get(p.returncode, "fail")
            if status == "fail" and re.search(r"^VERIFIER_ERROR=1\s*$", out, re.M):
                status = "error"            # the test says it could not judge anything
            rec.update(status=status, code=p.returncode, out=out[-OUT_TAIL:])
        else:
            rec.update(status="error", out=(f"Timed out after {timeout:g} s and was stopped. If the test is just slow, raise its "
                                            f"\"timeout\" (and mark it \"slow\").\n\n" + out[-OUT_TAIL:]))
        # agentic tests report what the AI cost by printing VERIFIER_COST_USD=<number>
        costs = re.findall(r"VERIFIER_COST_USD=([0-9]*\.?[0-9]+)", out)
        if costs:
            rec["cost"] = round(sum(float(c) for c in costs), 4)
        if "VERIFIER_CACHED=1" in out:
            rec["cached"] = True
        cases = None
        if os.path.getsize(cases_file):
            cases = read_json(cases_file)
            if cases:
                cases["rerun"] = True       # ids are pytest node ids that vkit.pt can select again
        elif test.get("junit") and (root / test["junit"]).exists():
            try:
                cases = read_junit(root / test["junit"])
            except ET.ParseError:
                pass
        if cases:
            rec["cases"] = summarize_cases(cases)
        shown = []
        for line in re.findall(r"VERIFIER_SHOWN=(.+)", out):
            f = (cwd / line.strip()).resolve()
            try:
                if f.suffix.lower() in IMAGES and f.is_file():
                    shown.append(f.relative_to(Path(root).resolve()).as_posix())
            except ValueError:
                pass
        after = shot_times(root)
        made = [k for k, v in after.items() if shots_before.get(k) != v]
        if made or shown:
            rec["shots"] = list(dict.fromkeys(shown + sorted(made)))[:40]
        if select and cases and rec["status"] != "error":
            rec["cases"], rec["status"], gone = merge_rerun(prev.get("cases") or {}, select, cases, rec["code"])
            if gone:
                rec["out"] = (f"{len(gone)} of the failed cases did not run (renamed, removed, or the run stopped early), so they "
                              f"still count as failed. Run the whole test to refresh the list.\n\n" + rec["out"])
            rec["partial"] = len(select)
            if not rec.get("shots") and prev.get("shots"):
                rec["shots"] = prev["shots"]
    except SetupError as e:
        rec.update(status="error", out=str(e))
    except Exception as e:  # harness problem, not a test failure
        rec.update(status="error", out=f"{type(e).__name__}: {e}")
    finally:
        PROC["p"] = None
        if cases_file:
            try:
                os.unlink(cases_file)
            except OSError:
                pass
    if PROC["cancel"] or root is None or not manifest_path(root).exists():   # cancelled: keep the previous result
        return rec
    rec["dur"] = round(time.time() - t0, 2)
    rec["git"] = git_info(root, fresh=True)
    point = {"at": rec["at"], "s": rec["status"], "dur": rec["dur"]}
    if test and test.get("file"):
        point["src"] = src_hash(root, test["file"])
    if "cost" in rec:
        point["cost"] = rec["cost"]
    rec["hist"] = ((prev.get("hist") or []) + [point])[-HISTORY:]

    def save(res):
        res[tid] = rec
        if rec.get("cost"):
            meta = res.setdefault("_meta", {})
            meta["spent"] = round(meta.get("spent", 0) + rec["cost"], 4)
    with LOCK:
        res = load_results(root)
        save(res)
        write_json(results_file(root), res)
        if str(root) not in IGNORED:      # projects set up by older versions get the newer ignore lines
            IGNORED.add(str(root))
            try:
                ensure_gitignore(root)
            except OSError:
                pass
    return rec


def worker():
    while True:
        job = JOBS.get()
        key = (job["p"], job["id"])
        with LOCK:
            if job["cancelled"]:
                continue
            PENDING.pop(key, None)
            BUSY["running"] = list(key)
            BUSY["queued"].remove(list(key))
            PROC["cancel"] = False
        try:
            run_test(*key, job["opts"])
        except Exception as e:              # e.g. a full disk: say so and keep serving the queue
            print(f"Could not store the result of {key[1]} ({key[0]}): {type(e).__name__}: {e}", flush=True)
        finally:
            with LOCK:
                BUSY["running"] = None
                PROC["p"] = None


# ---------------------------------------------------------------------------- web server

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if not ctype.startswith("image/") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")        # no other site may show the board and steal clicks
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def guard(self, api, query_token=None):
        if self.headers.get("Host", "") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            self.send(403, {"error": "bad host"})
            return False
        if api and TOKEN not in (self.headers.get("X-Verifier-Token"), query_token):
            self.send(403, {"error": "bad token"})
            return False
        return True

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/hello":                     # lets a second launch recognise a running board
            if self.guard(False):
                self.send(200, {"app": "verifier", "version": VERSION, "pid": os.getpid()})
            return
        if not self.guard(u.path != "/", q.get("t") if u.path == "/api/shot" else None):
            return
        if u.path == "/":
            page = (HERE / "index.html").read_text("utf-8").replace("__TOKEN__", TOKEN)
            return self.send(200, page, "text/html")
        if u.path == "/api/projects":
            out = []
            for name, p in registry().items():
                try:
                    out.append({"name": name, "tests": len(usable_tests(manifest(Path(p)))), "missing": False})
                except FileNotFoundError:
                    out.append({"name": name, "tests": None, "missing": True, "path": p})
                except Exception:
                    out.append({"name": name, "tests": None, "missing": False})
            return self.send(200, out)
        name = q.get("p", "")
        root = root_of(name)
        if not root:
            return self.send(404, {"error": "unknown project"})
        if u.path == "/api/state":
            if not manifest_path(root).exists():
                return self.send(200, {"error": f"The folder of '{name}' is gone or moved ({root}). If it moved, ask your AI "
                                                f"assistant to set Verifier up there again; to drop it from this list run "
                                                f"python app/server.py remove \"{name}\" in the Verifier folder."})
            try:
                m = manifest(root)
            except Exception as e:
                return self.send(200, {"error": f"Cannot read _verify/verifier.json: {e}"})
            errors, warnings = check_manifest(root, m)
            if not isinstance(m, dict) or not isinstance(m.get("tests"), list):
                return self.send(200, {"error": "Cannot use _verify/verifier.json: " + "; ".join(errors)})
            m["tests"] = usable_tests(m)
            with LOCK:
                busy = json.loads(json.dumps(BUSY))
            res = load_results(root)
            hashes = {t["id"]: src_hash(root, t["file"]) for t in m["tests"] if "file" in t}
            stale = [t["id"] for t in m["tests"] if summary_is_stale(root, t)]
            return self.send(200, {"manifest": m, "results": res, "busy": busy, "git": git_info(root), "hashes": hashes, "stale": stale,
                                   "problems": {"errors": errors, "warnings": warnings},
                                   "spent": (res.get("_meta") or {}).get("spent", 0)})
        if u.path == "/api/source":
            try:
                test = next(t for t in usable_tests(manifest(root)) if t["id"] == q.get("id"))
                f = (root / test["file"]).resolve()
                f.relative_to(root.resolve())          # must stay inside the project
                return self.send(200, {"file": test["file"], "text": f.read_text("utf-8", "replace")[:200_000]})
            except Exception as e:
                return self.send(404, {"error": str(e)})
        if u.path == "/api/shot":
            try:
                f = (root / q.get("f", "")).resolve()
                f.relative_to((root / "_verify").resolve())   # only pictures the tests saved
                if f.suffix.lower() not in IMAGES:
                    raise ValueError("not an image")
                ctype = "image/" + {"jpg": "jpeg"}.get(f.suffix.lower()[1:], f.suffix.lower()[1:])
                return self.send(200, f.read_bytes(), ctype)
            except Exception as e:
                return self.send(404, {"error": str(e)})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        if not self.guard(True):
            return
        if path not in ("/api/run", "/api/cancel"):
            return self.send(404, {"error": "not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            name = body["p"]
            ids = [t["id"] for t in usable_tests(manifest(root_of(name)))]
            want = [i for i in (body.get("ids") or ids) if i in ids]
            opts = {k: True for k in ("cases", "force", "snapshot") if (body.get("opts") or {}).get(k) is True}
        except Exception as e:
            return self.send(400, {"error": str(e)})
        with LOCK:
            if path == "/api/cancel":
                for q in [q for q in BUSY["queued"] if q[0] == name and q[1] in want]:
                    BUSY["queued"].remove(q)
                    PENDING.pop(tuple(q))["cancelled"] = True
                if BUSY["running"] and BUSY["running"][0] == name and BUSY["running"][1] in want:
                    PROC["cancel"] = True
                    if PROC["p"]:
                        kill_tree(PROC["p"])
                return self.send(200, {"ok": True})
            for tid in want:
                if [name, tid] not in BUSY["queued"] and BUSY["running"] != [name, tid]:
                    job = PENDING[(name, tid)] = {"p": name, "id": tid, "opts": opts, "cancelled": False}
                    BUSY["queued"].append([name, tid])
                    JOBS.put(job)
        self.send(200, {"queued": len(want)})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"   # on Windows this would let two servers share one port

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)   # nobody can bind over us
        socketserver.TCPServer.server_bind(self)          # skips HTTPServer's getfqdn(), which can hang for seconds
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


def bind(port):
    try:
        return Server(("127.0.0.1", int(port)), Handler)
    except (OSError, OverflowError, ValueError):
        return None


def hello(port, timeout=2.0):
    """The running Verifier on this port, or None (nothing there, or another program)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/api/hello", timeout=timeout) as r:
            d = json.loads(r.read(4000))
            return d if isinstance(d, dict) and d.get("app") == "verifier" else None
    except Exception:
        return None


def open_url(url):
    if os.environ.get("VERIFIER_NO_BROWSER"):
        return
    try:
        webbrowser.open(url)
    except Exception:
        pass


def serve(port=None, open_browser=False):
    """Start the board. Reuses a board that is already running; otherwise binds the port it used last
    time (so the address and the page's settings stay the same) or, if another program now has it,
    a free port the system picks. Writes the address to ~/.verifier/server.json."""
    global PORT, SERVER
    info = read_json(server_file(), {}) or {}
    for p in ([port] if port else [info.get("port")]):
        if p and hello(p):
            url = f"http://127.0.0.1:{p}/"
            print("Verifier is already running at", url)
            if open_browser:
                open_url(url)
            return 0
    if port:
        srv = bind(port)
        if not srv:
            print(f"Port {port} is in use by another program. Start Verifier without --port and it picks a free one.")
            return 1
    else:
        srv = (info.get("port") and bind(info["port"])) or bind(0)
    PORT, SERVER = srv.server_address[1], srv
    url = f"http://127.0.0.1:{PORT}/"
    write_json(server_file(), {"port": PORT, "pid": os.getpid(), "url": url, "kit": str(HERE), "version": VERSION})
    threading.Thread(target=worker, daemon=True).start()
    print(f"Verifier is running at {url}\nKeep this window open while you use it. Close it (or press Ctrl+C) to stop Verifier.",
          flush=True)
    if open_browser:
        open_url(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if PROC["p"]:
            kill_tree(PROC["p"])
        now = read_json(server_file(), {}) or {}
        if now.get("pid") == os.getpid():
            now["pid"] = None
            write_json(server_file(), now)
        srv.server_close()
    return 0


# ---------------------------------------------------------------------------- terminal commands

def shown_status(test, rec):
    s = (rec or {}).get("status", "never")
    return "known" if test.get("known_issue") and s in ("fail", "error") else s


def print_result(test, rec):
    s = shown_status(test, rec)
    extra = []
    if "cost" in rec:
        extra.append(f"${rec['cost']}")
    if rec.get("cached"):
        extra.append("unchanged since it passed, not re-run")
    c = rec.get("cases")
    if c:
        extra.append(f"{c['failed']} of {c['total']} cases failed" if c["failed"] else f"{c['total']} cases")
    print(f"{s:6} {test['id']}  ({rec.get('dur', 0)}s)" + ("  " + ", ".join(extra) if extra else ""), flush=True)
    if test.get("known_issue"):
        if s == "pass":
            print("       KNOWN ISSUE NOW PASSES: if it is fixed, remove \"known_issue\" from this test.")
        else:
            print("       known issue:", test["known_issue"])
    elif s != "pass":
        tail = (rec.get("out") or "").strip()[-1500:]
        print("       " + tail.replace("\n", "\n       "), flush=True)


def pick_tests(tests, only=(), agentic=False, slow=False):
    if only:
        missing = [i for i in only if i not in {t["id"] for t in tests}]
        if missing:
            sys.exit("No such test: " + ", ".join(missing))
        return [t for t in tests if t["id"] in only]
    return [t for t in tests if (agentic or t.get("type") != "agentic") and (slow or not t.get("slow"))]


def est_cost(test, rec):
    if rec and rec.get("cost") is not None:
        return rec["cost"]
    return test.get("est_cost_usd", 0.5)


def run_many(name, root, tests, opts=None, budget=None):
    """Run tests in order, printing a line each. budget = {"max": usd, "spent": usd} holds back
    agentic tests that would pass the cap. Returns {status: count}."""
    counts = {}
    for t in tests:
        if t.get("type") == "agentic" and budget is not None:
            e = est_cost(t, load_results(root).get(t["id"]))
            if budget["spent"] + e > budget["max"] + 1e-9:
                print(f"{'held':6} {t['id']}  (about ${e:.2f}; would pass the ${budget['max']:.2f} spend cap)")
                counts["held"] = counts.get("held", 0) + 1
                continue
        PROC["cancel"] = False
        run_test(name, t["id"], opts, root=root)
        rec = load_results(root).get(t["id"], {})
        if budget is not None and rec.get("cost"):
            budget["spent"] += rec["cost"]
        s = shown_status(t, rec)
        counts[s] = counts.get(s, 0) + 1
        print_result(t, rec)
    return counts


def cmd_run(a):
    name, root = resolve_project(a.arg)
    errors, _ = check_manifest(root)
    if errors:
        print("verifier.json has problems:\n  " + "\n  ".join(errors))
        return 1
    tests = pick_tests(manifest(root)["tests"], split_ids(a.only), a.agentic, a.slow)
    budget = {"max": a.max_usd, "spent": 0.0} if any(t.get("type") == "agentic" for t in tests) else None
    counts = run_many(name, root, tests, budget=budget)
    print(name, counts)
    if budget:
        print(f"AI spend this run: ${budget['spent']:.2f} (cap ${budget['max']:.2f})")
    return exit_code(counts)


def exit_code(counts):
    return 1 if counts.get("fail") or counts.get("error") else 0


def cmd_run_all(a):
    budget = {"max": a.max_usd, "spent": 0.0} if a.agentic else None
    bad = 0
    summary = {"at": time.time(), "projects": {}}
    for name, p in registry().items():
        root = Path(p)
        if not manifest_path(root).exists():
            print(f"== {name}: folder missing ({p}); skipped")
            summary["projects"][name] = {"missing": True}
            continue
        errors, _ = check_manifest(root)
        if errors:
            print(f"== {name}: verifier.json has problems; skipped\n  " + "\n  ".join(errors))
            summary["projects"][name] = {"errors": errors}
            bad = 1
            continue
        print(f"== {name}")
        counts = run_many(name, root, pick_tests(manifest(root)["tests"], (), a.agentic, a.slow), budget=budget)
        summary["projects"][name] = {"counts": counts}
        bad = bad or exit_code(counts)
    if budget:
        summary["spent_usd"] = round(budget["spent"], 4)
        print(f"AI spend this run: ${budget['spent']:.2f} (cap ${budget['max']:.2f})")
    out = Path(a.json) if a.json else home() / "last-run-all.json"
    write_json(out, summary, indent=2)
    print("Summary written to", out)
    return bad


def split_ids(s):
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def cmd_init(a):
    root = Path(a.arg or ".").expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"{root} is not a folder.")
    if HERE.parent.resolve() == root or HERE.parent.resolve() in root.parents:
        sys.exit("That folder is inside Verifier itself. Point init at the project, not at the Verifier folder.")
    (root / "_verify").mkdir(exist_ok=True)
    if manifest_path(root).exists():
        m = manifest_or_exit(root)
        if a.name and a.name != m.get("name"):
            m["name"] = a.name
        if a.venv:
            m["venv"] = a.venv
        save_manifest(root, m)
    else:
        m = {"name": a.name or root.name, "tests": []}
        if a.venv:
            m["venv"] = a.venv
        save_manifest(root, m)
    ensure_gitignore(root)
    m.setdefault("name", root.name)
    register(root, m["name"])
    print(f"ready: {root / '_verify'} (project name '{m['name']}', {len(m['tests'])} tests so far)")
    if a.venv and not venv_python(root, m):
        print(f"warning: no Python found in {a.venv} yet")
    return 0


def cmd_define(a):
    root = Path(registry().get(a.arg) or Path(a.arg or ".").expanduser()).resolve()
    if not manifest_path(root).exists():
        sys.exit(f"Run init first: python app/server.py init \"{root}\"")
    if a.spec:
        try:
            raw = sys.stdin.buffer.read() if a.spec == "-" else Path(a.spec).read_bytes()
            spec = json.loads(raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"))
        except OSError as e:
            sys.exit(f"Cannot read the spec: {e}")
        except ValueError as e:
            sys.exit(f"The spec {a.spec} is not valid JSON in UTF-8: {e}")
    else:
        spec = {"tests": []}
    if isinstance(spec, list):
        spec = {"tests": spec}
    if not isinstance(spec, dict) or not isinstance(spec.get("tests", []), list):
        sys.exit("The spec must be a list of tests, or an object with a \"tests\" list.")
    m = manifest_or_exit(root)
    for k in ("name", "venv", "env", "description"):
        if k in spec:
            m[k] = spec[k]
    index = {t["id"]: i for i, t in enumerate(m["tests"]) if isinstance(t, dict) and isinstance(t.get("id"), str)}
    new = replaced = 0
    for t in spec.get("tests", []):
        if not isinstance(t, dict):
            sys.exit("Every test in the spec must be an object.")
        if not isinstance(t.get("id"), str):
            sys.exit(f"Every test in the spec needs a text \"id\": {json.dumps(t)[:120]}")
        if t.get("summary") and t.get("file"):
            t["summary_of"] = src_hash(root, t["file"])
        if t["id"] in index:
            m["tests"][index[t["id"]]] = t
            replaced += 1
        else:
            index[t["id"]] = len(m["tests"])
            m["tests"].append(t)
            new += 1
    gone = split_ids(a.remove)
    m["tests"] = [t for t in m["tests"] if not (isinstance(t, dict) and t.get("id") in gone)]
    errors, warnings = check_manifest(root, m)
    if errors:
        print("Not saved. Fix these and run define again:\n  " + "\n  ".join(errors))
        return 1
    save_manifest(root, m)
    ensure_gitignore(root)
    register(root, m["name"])
    print(f"saved: {new} new, {replaced} replaced, {len(gone)} removed; '{m['name']}' now has {len(m['tests'])} tests")
    for w in warnings:
        print("  note:", w)
    return 0


def cmd_check(a):
    targets = [resolve_project(a.arg)] if a.arg else list(registry().items())
    bad = 0
    for name, root in targets:
        errors, warnings = check_manifest(Path(root))
        print(f"{'ok ' if not errors else 'BAD'} {name}  ({root})")
        for e in errors:
            print("    error:", e)
        for w in warnings:
            print("    note: ", w)
        bad += bool(errors)
    return 1 if bad else 0


def cmd_snapshot(a):
    name, root = resolve_project(a.arg)
    tests = manifest_or_exit(root)["tests"]
    only = split_ids(a.only)
    tests = pick_tests(tests, only) if only else [t for t in tests if t.get("type") == "regression"]
    if not tests:
        print("No regression tests to save baselines for.")
        return 0
    counts = run_many(name, root, tests, {"snapshot": True})
    print(name, counts, "(baselines are in _verify/baseline/; commit them with the project)")
    return 0


def cmd_finish(a):
    name, root = resolve_project(a.arg)
    errors, warnings = check_manifest(root)
    if errors:
        print("verifier.json has problems; fix them first:\n  " + "\n  ".join(errors))
        return 1
    for w in warnings:
        print("note:", w)
    tests = pick_tests(manifest(root)["tests"], (), agentic=False, slow=True)
    counts = run_many(name, root, tests)
    res = load_results(root)
    broken = [t["id"] for t in tests if (res.get(t["id"]) or {}).get("status") == "error" and not t.get("known_issue")]
    print(name, counts)
    if broken:
        print("\nThese could not run (status error). That is a setup problem, not a finding. Fix them and run finish again:\n  "
              + "\n  ".join(broken))
        return 1
    ag = [t["id"] for t in manifest(root)["tests"] if t.get("type") == "agentic"]
    if ag:
        print(f"\nAgentic tests not run (they cost money): {', '.join(ag)}. "
              f"Run them with: python app/server.py run {name} --only {','.join(ag)}")
    print(f"\nReady. The user can see these results by double-clicking Start Verifier in {HERE.parent}.")
    return 0


def stamp(root, m, every):
    """Record which source each summary describes; every=False only fills in missing stamps."""
    todo = [t for t in usable_tests(m) if t.get("summary") and "file" in t and (every or "summary_of" not in t)]
    for t in todo:
        t["summary_of"] = src_hash(root, t["file"])
    if todo:
        save_manifest(root, m)
    return len(todo)


def cmd_add(a):
    root = Path(a.arg or ".").expanduser().resolve()
    m = manifest_or_exit(root)
    m.setdefault("name", root.name)
    stamp(root, m, every=False)
    ensure_gitignore(root)
    register(root, m["name"])
    print(f"registered {m['name']} -> {root}")
    return 0


def cmd_stamp(a):
    _, root = resolve_project(a.arg or ".")
    print("stamped", stamp(root, manifest_or_exit(root), every=True), "summaries")
    return 0


def cmd_remove(a):
    reg = registry()
    if a.arg not in reg:
        print(f"'{a.arg}' is not registered.")
        return 1
    reg.pop(a.arg)
    save_registry(reg)
    print("removed", a.arg, "(its _verify folder was left in place)")
    return 0


def cmd_list(a):
    reg = registry()
    for k, v in reg.items():
        print(f"{k}  {v}" + ("" if manifest_path(v).exists() else "  (missing)"))
    if not reg:
        print("no projects registered")
    return 0


# ---- shared environment and machine check

def requirements():
    return [l.strip() for l in (HERE / "requirements.txt").read_text("utf-8").splitlines()
            if l.strip() and not l.lstrip().startswith("#")]


def sh(cmd, timeout=900):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(cmd, 1, "", str(e))


BROWSER_CHECK = r"""
import sys
from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    for ch in ("chrome", "msedge", None):
        try:
            b = pw.chromium.launch(channel=ch, headless=True)
            b.close()
            print(ch or "chromium")
            sys.exit(0)
        except Exception as e:
            err = e
print(str(err)[:300])
sys.exit(1)
"""


def pip_install(py, pkgs):
    uv = shutil.which("uv")
    if uv:
        r = sh([uv, "pip", "install", "--python", str(py), *pkgs])
        if r.returncode == 0:
            return r
    if sh([str(py), "-m", "pip", "--version"]).returncode:
        sh([str(py), "-m", "ensurepip", "--upgrade"])
    return sh([str(py), "-m", "pip", "install", "--disable-pip-version-check", "--quiet", *pkgs])


def cmd_env(a):
    d, py = env_dir(), env_python()
    if a.action not in (None, "install"):
        sys.exit("Use: env  or  env install PKG ...")
    if not py.exists():
        print("Creating the shared test environment in", d, flush=True)
        attempts = []
        if shutil.which("uv"):
            attempts.append([shutil.which("uv"), "venv", "--seed", "--python", sys.executable, str(d)])
        attempts.append([sys.executable, "-m", "venv", str(d)])
        last = None
        for c in attempts:
            last = sh(c)
            if last.returncode == 0 and py.exists():
                break
            shutil.rmtree(d, ignore_errors=True)
        if not py.exists():
            print("Could not create it:\n" + (last.stderr or last.stdout)[-1500:])
            if sys.platform.startswith("linux"):
                print("On Debian or Ubuntu, install the venv module first: sudo apt install python3-venv")
            return 1
    pkgs = requirements() + list(a.packages or [])
    print("Installing:", " ".join(pkgs), flush=True)
    r = pip_install(py, pkgs)
    if r.returncode:
        print("Install failed:\n" + (r.stderr or r.stdout)[-2500:])
        return 1
    b = sh([str(py), "-c", BROWSER_CHECK], timeout=180)
    if b.returncode:
        print("No browser found for page tests; downloading Playwright's Chromium (about 150 MB)...", flush=True)
        sh([str(py), "-m", "playwright", "install", "chromium"], timeout=1800)
        b = sh([str(py), "-c", BROWSER_CHECK], timeout=180)
    print(f"Shared test environment ready: {py}")
    if b.returncode:
        # Not a failure of the environment: tests that need a page skip, with this reason, until it is fixed.
        print("Browser for page tests: NOT AVAILABLE. " + browser_fix(py) + "\nUntil then, tests that open a page are skipped.")
    else:
        print("Browser for page tests:", b.stdout.strip())
    return 0


def browser_fix(py):
    if sys.platform.startswith("linux"):
        return (f"It needs system libraries, which need administrator rights: sudo \"{py}\" -m playwright install-deps chromium")
    return "Install Google Chrome or Microsoft Edge, then run: python app/server.py env"


def find_claude():
    sys.path.insert(0, str(LIB))
    from vkit.agent import locate_claude
    return locate_claude()


def doctor_rows():
    rows = []

    def add(name, ok, detail, fix=""):
        rows.append({"check": name, "ok": ok, "detail": detail, "fix": fix})
    add("python", sys.version_info >= (3, 9), f"{sys.version.split()[0]} at {sys.executable}",
        "Install Python 3.9 or newer from https://www.python.org/downloads/")
    add("kit", (HERE / "index.html").exists(), str(HERE.parent))
    py = shared_python()
    if not py:
        add("shared_env", False, f"not set up ({env_dir()})", "python app/server.py env")
    else:
        r = sh([py, "-c", "import pytest, playwright, PIL; print('pytest', pytest.__version__)"], timeout=120)
        add("shared_env", r.returncode == 0, py if not r.returncode else f"{py}: {(r.stderr or r.stdout).strip()[-300:]}",
            "python app/server.py env")
        if r.returncode == 0:
            b = sh([py, "-c", BROWSER_CHECK], timeout=180)
            pw_cache = any((Path(p).expanduser() / "ms-playwright").is_dir() for p in ("~/.cache", "~/Library/Caches", "~/AppData/Local"))
            add("browser", b.returncode == 0, ((b.stdout.strip() or b.stderr.strip()).splitlines() or [""])[0][:200],
                browser_fix(py) if pw_cache else "python app/server.py env  (downloads Chromium if no Chrome or Edge is installed)")
    git = shutil.which("git")
    add("git", bool(git) or None, sh([git, "--version"]).stdout.strip() if git else "not installed",
        "" if git else "Optional: without git, regression tests compare with saved baselines (snapshot) only.")
    node = shutil.which("node") or next((str(p) for p in [Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs/node.exe"]
                                          if p.exists()), None)
    add("node", bool(node) or None, sh([node, "--version"]).stdout.strip() if node else "not installed",
        "" if node else "Only needed for JavaScript projects: https://nodejs.org")
    claude = find_claude()
    add("claude", bool(claude) or None, claude or "not found",
        "" if claude else "Only needed for agentic (AI-judged) tests, which show as skipped without it: "
                          "install Claude Code (https://claude.com/claude-code).")
    gone = [k for k, v in registry().items() if not manifest_path(v).exists()]
    add("projects", not gone or None, f"{len(registry())} registered" + (f"; folders missing: {', '.join(gone)}" if gone else ""),
        "; ".join(f'python app/server.py remove "{g}"' for g in gone))
    info = read_json(server_file(), {}) or {}
    running = info.get("port") and hello(info["port"])
    add("board", None if not running else True, f"running at {info.get('url')}" if running else "not running (that is fine)")
    return rows


def cmd_doctor(a):
    rows = doctor_rows()
    if a.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            mark = {True: "ok  ", False: "FIX ", None: "note"}[r["ok"]]
            print(f"{mark} {r['check']:11} {r['detail']}" + (f"\n                 -> {r['fix']}" if r["fix"] and r["ok"] is not True else ""))
    return 1 if any(r["ok"] is False for r in rows) else 0


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="serve",
                    choices=["serve", "doctor", "env", "init", "define", "check", "snapshot", "finish",
                             "run", "run-all", "add", "stamp", "remove", "list"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("packages", nargs="*", help=argparse.SUPPRESS)
    ap.add_argument("--port", type=int)
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--agentic", action="store_true")
    ap.add_argument("--slow", action="store_true")
    ap.add_argument("--max-usd", type=float, default=2.0)
    ap.add_argument("--json", nargs="?", const=True, default=None)
    ap.add_argument("--name")
    ap.add_argument("--venv")
    ap.add_argument("--remove", default="")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        return serve(a.port, a.open)
    if a.cmd == "env":
        a.action = a.arg
        return cmd_env(a)
    if a.cmd == "define":
        a.spec = a.packages[0] if a.packages else None
        return cmd_define(a)
    if a.cmd == "run-all":
        if a.json is True:
            a.json = None
        return cmd_run_all(a)
    if a.cmd == "doctor":
        a.json = bool(a.json)
        return cmd_doctor(a)
    return {"init": cmd_init, "check": cmd_check, "snapshot": cmd_snapshot, "finish": cmd_finish, "run": cmd_run,
            "add": cmd_add, "stamp": cmd_stamp, "remove": cmd_remove, "list": cmd_list}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
