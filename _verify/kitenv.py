"""Throwaway projects and a throwaway registry, so the kit is only ever tested on made-up data."""
import json, os, subprocess, sys, tempfile, atexit, shutil
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
APP = KIT / "app"
LIB = APP / "lib"
PY = sys.executable


def tmp(prefix="verifier_t_"):
    d = Path(tempfile.mkdtemp(prefix=prefix))
    atexit.register(shutil.rmtree, d, True)
    return d


def env(home, **extra):
    e = dict(os.environ, VERIFIER_HOME=str(home), PYTHONPATH=str(LIB), PYTHONIOENCODING="utf-8")
    e.update(extra)
    return e


def project(tests, files=None, name="demo"):
    """Make a project folder with _verify/verifier.json and the given files. Returns (root, home)."""
    root, home = tmp(), tmp("verifier_home_")
    (root / "_verify").mkdir()
    for fn, text in (files or {}).items():
        (root / fn).parent.mkdir(parents=True, exist_ok=True)
        (root / fn).write_text(text, "utf-8")
    (root / "_verify" / "verifier.json").write_text(json.dumps({"name": name, "tests": tests}), "utf-8")
    return root, home


def cli(home, *args, cwd=None, timeout=120):
    return subprocess.run([PY, "-B", str(APP / "server.py"), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env(home), cwd=cwd, timeout=timeout)
