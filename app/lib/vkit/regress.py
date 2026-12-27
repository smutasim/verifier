"""Regression test: run a probe on the working tree and compare its JSON with a baseline.

    python -m vkit.regress _verify/probe.py [--link node_modules] [--tol 1e-9] [--python PATH]

The probe is a .py or .mjs/.js script, run from a project root, that prints one JSON value on its
last line. It must load the project's code relative to the current folder.

The baseline is the last commit when there is one: `git archive <ref>` (default HEAD, override with
VERIFIER_BASE) unpacked into a temp folder, with today's _verify/ copied over it, so both sides are
measured by the same probe. --link adds folders git does not track (node_modules, data).

Before the first commit (or when the probe cannot run on it) the baseline is a saved snapshot,
_verify/baseline/<probe>.json, written only on request: the board's "Save baseline" button,
`python app/server.py snapshot <project>`, or VERIFIER_SNAPSHOT=1. Never written silently.
"""
import argparse, io, json, math, os, shutil, subprocess, sys, tarfile, tempfile
from pathlib import Path
from vkit import skip, node_exe, last_json, snapshot_mode


def git(*args, binary=False):
    try:
        return subprocess.run(["git", *args], capture_output=True, text=not binary, timeout=120)
    except FileNotFoundError:
        return None


def link(src, dst):
    if src.is_dir():
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], capture_output=True, check=True)
        else:
            os.symlink(src, dst, target_is_directory=True)
    else:
        shutil.copy2(src, dst)


def unlink(p):
    """Remove a link without ever touching what it points to."""
    if p.is_symlink():
        p.unlink()
    elif p.is_dir():
        os.rmdir(p)          # removes a junction; refuses a non-empty real folder


def run_probe(a, cwd):
    probe = Path(a.probe)
    exe = [node_exe(), "--no-warnings"] if probe.suffix in (".js", ".mjs", ".cjs") else [a.python or sys.executable]
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(cwd), str(cwd / "src"), str(cwd / "python"), env.get("PYTHONPATH", "")])
    return subprocess.run([*exe, str(probe)], cwd=cwd, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=a.timeout)


def differences(a, b, tol, path="$", out=None):
    out = [] if out is None else out
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        same = (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=tol, abs_tol=tol)
        if not same:
            out.append(f"{path}: commit {b!r} -> now {a!r}")
    elif isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append(f"{path}.{k}: gone (commit had {str(b[k])[:60]})")
            elif k not in b:
                pass          # new outputs are not regressions
            else:
                differences(a[k], b[k], tol, f"{path}.{k}", out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(b)} -> {len(a)}")
        for i, (x, y) in enumerate(zip(a, b)):
            differences(x, y, tol, f"{path}[{i}]", out)
    elif a != b:
        out.append(f"{path}: commit {str(b)[:80]!r} -> now {str(a)[:80]!r}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("probe")
    ap.add_argument("--link", nargs="*", default=[])
    ap.add_argument("--tol", type=float, default=1e-9)
    ap.add_argument("--python")
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    root = Path.cwd()
    if a.python:
        a.python = str((root / a.python).absolute()) if not Path(a.python).is_absolute() else a.python

    now = run_probe(a, root)          # always run, so the probe itself is checked before any baseline exists
    if now.returncode:
        print(now.stdout[-2000:], now.stderr[-3000:])
        sys.exit("FAIL: the probe does not run on the current code")
    current = last_json(now.stdout)
    saved = root / "_verify" / "baseline" / (Path(a.probe).stem + ".json")

    if snapshot_mode():
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(current, indent=1, sort_keys=True), "utf-8")
        print(f"saved baseline {saved.relative_to(root).as_posix()} ({len(json.dumps(current))} bytes). "
              "Commit it with the project; it is used until there is a git commit to compare with.")
        return

    reason, base = git_baseline(a, root)
    label = os.environ.get("VERIFIER_BASE", "HEAD")
    if base is None:
        if not saved.exists():
            skip(f"no baseline yet: {reason}, and no saved baseline. Press 'Save baseline' on the board "
                 "(or run: python app/server.py snapshot <project>) to compare with today's output from now on. "
                 "(The probe runs fine on the current code.)")
        base = json.loads(saved.read_text("utf-8"))
        label = f"the saved baseline {saved.relative_to(root).as_posix()}"
    diff = differences(current, base, a.tol)
    if diff:
        print(f"{len(diff)} difference(s) from {label}:")
        print("\n".join(diff[:40]))
        sys.exit(1)
    print(f"same output as {label} ({len(json.dumps(current))} bytes of results compared)")


def git_baseline(a, root):
    """(reason, JSON) from the probe run on the last commit; JSON is None when there is no usable commit."""
    ref = os.environ.get("VERIFIER_BASE", "HEAD")
    top = git("rev-parse", "--show-toplevel")
    if top is None or top.returncode:
        return "this folder is not a git repository", None
    prefix = git("rev-parse", "--show-prefix").stdout.strip()
    if git("rev-parse", "--verify", "-q", ref + "^{commit}").returncode:
        return f"there is no commit '{ref}' yet", None
    spec = f"{ref}:{prefix.rstrip('/')}" if prefix else ref
    if prefix and git("cat-file", "-e", spec).returncode:
        return "this folder is not in the last commit", None
    tar = subprocess.run(["git", "archive", "--format=tar", spec], cwd=top.stdout.strip(), capture_output=True, timeout=300)
    if tar.returncode:
        sys.exit("git archive failed: " + tar.stderr.decode(errors="replace"))

    tmp = Path(tempfile.mkdtemp(prefix="verify-base-"))
    links = []
    try:
        with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as t:
            t.extractall(tmp, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(tmp)
        shutil.copytree(root / "_verify", tmp / "_verify", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".shots", "__pycache__", ".results.json"))
        for rel in a.link:
            src, dst = root / rel, tmp / rel
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                link(src, dst)
                if src.is_dir():
                    links.append(dst)
        base = run_probe(a, tmp)
        if base.returncode:
            print(base.stderr[-1500:])
            return (f"the probe cannot run on {ref} (it probably predates what the probe measures; "
                    "it becomes the baseline after the next commit)"), None
        return "", last_json(base.stdout)
    finally:
        safe = True
        for p in links:
            try:
                unlink(p)
            except OSError:
                safe = False
        if safe:                      # never delete a tree that may still hold a live link
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
