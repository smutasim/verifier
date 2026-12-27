"""What the kit does on a fixed made-up project, so any change in behaviour between commits shows."""
import json, os, subprocess, sys, tempfile
from pathlib import Path

root = Path.cwd()
app = root / "app"
tmp = Path(tempfile.mkdtemp(prefix="verifier_probe_"))
proj, home = tmp / "p", tmp / "h"
(proj / "_verify").mkdir(parents=True)
for fn, text in {"a.py": "print('fine')", "b.py": "raise SystemExit(2)", "c.py": "import vkit; vkit.skip('x')", "d.py": "print('VERIFIER_COST_USD=0.5')"}.items():
    (proj / fn).write_text(text)
tests = [{"id": "a", "group": "g", "file": "a.py", "run": f'"{sys.executable}" a.py'},
         {"id": "b", "group": "g", "type": "regression", "file": "b.py", "run": f'"{sys.executable}" b.py'},
         {"id": "c", "group": "h", "type": "external", "file": "c.py", "run": "{py} c.py"},
         {"id": "d", "group": "h", "type": "agentic", "file": "d.py", "run": f'"{sys.executable}" d.py'}]
(proj / "_verify" / "verifier.json").write_text(json.dumps({"name": "probe-demo", "tests": tests}))
env = dict(os.environ, VERIFIER_HOME=str(home), PYTHONPATH=str(app / "lib"))
cli = lambda *a: subprocess.run([sys.executable, "-B", str(app / "server.py"), *a], capture_output=True, text=True, env=env, encoding="utf-8", errors="replace")
out = {"add": cli("add", str(proj)).stdout.strip().split(" ->")[0]}
default = cli("run", "probe-demo").stdout
out["default_run_lines"] = [l.split("  (")[0] for l in default.splitlines() if l[:5].strip() in ("pass", "fail", "skip", "error")]
res = json.loads((proj / "_verify" / ".results.json").read_text())
out["statuses"] = {k: v["status"] for k, v in res.items()}
out["exit_codes"] = {k: v.get("code") for k, v in res.items()}
agentic = cli("run", "probe-demo", "--only", "d").stdout
out["agentic_cost"] = json.loads((proj / "_verify" / ".results.json").read_text())["d"].get("cost")
out["list"] = cli("list").stdout.split()[0]
out["kit_files"] = sorted(p.name for p in (app / "lib" / "vkit").glob("*.py"))
print(json.dumps(out))
