"""Helpers shared by every project's _verify/ tests. The board puts this on PYTHONPATH.

    vkit.skip(reason)                    end the test as "skipped" (tool or data missing, never a failure)
    vkit.need("astropy", ...)            skip unless the modules import
    vkit.project_root()                  the project folder (where _verify/ is), wherever the test runs from
    vkit.snapshot_mode()                 True while the board saves baselines ("Save baseline" / snapshot)
    vkit.qt_env()                        environment for offscreen Qt windows that still have fonts
    vkit.node(script, *args)             run a Node script, return its stdout
    vkit.node_json(code)                 run ES-module code, return the JSON on its last line
    vkit.work_copy(paths, link)          temporary copy of a project, for builds and anything that writes
    vkit.guard.untouched(paths)          fail if a test changed real data
    vkit.fixtures                        made-up photos, a stand-in claude, a fake web service, a throwaway git repo
    vkit.gltf                            validate 3D models with the Khronos glTF validator
    python -m vkit.pt <pytest args>      pytest, reporting each case to the board, "skipped" if nothing ran
    python -m vkit.regress <probe>       compare a probe's output with the last commit or a saved baseline
    vkit.ui                              headless browser and local server helpers
    vkit.agent                           AI judge for agentic tests
"""
import contextlib, importlib, json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

SKIP_CODE = 77


def skip(reason):
    print("SKIP:", reason, flush=True)
    sys.exit(SKIP_CODE)


def need(*modules):
    for m in modules:
        try:
            importlib.import_module(m)
        except ImportError as e:
            skip(f"{m} is not installed ({e}). Add it with: python app/server.py env install {m}")


def project_root():
    """The project being tested: VERIFIER_ROOT when the board runs the test, else the nearest folder
    upwards that holds _verify/verifier.json, else the current folder."""
    if os.environ.get("VERIFIER_ROOT"):
        return Path(os.environ["VERIFIER_ROOT"])
    here = Path.cwd().resolve()
    for d in (here, *here.parents):
        if (d / "_verify" / "verifier.json").exists():
            return d
    return here


def snapshot_mode():
    return os.environ.get("VERIFIER_SNAPSHOT") == "1"


def qt_env(apply=True):
    """Offscreen Qt with the system's fonts. Without QT_QPA_FONTDIR offscreen Qt draws text as boxes,
    and an AI judge reading the screenshot sees nothing."""
    env = {"QT_QPA_PLATFORM": "offscreen"}
    for d in (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", Path("/System/Library/Fonts"),
              Path("/usr/share/fonts/truetype"), Path("/usr/share/fonts")):
        if d.is_dir():
            env["QT_QPA_FONTDIR"] = str(d)
            break
    if apply:
        os.environ.update(env)
    return env


def node_exe():
    exe = shutil.which("node") or "C:/Program Files/nodejs/node.exe"
    if not Path(exe).exists():
        skip("Node.js is not installed")
    return exe


def node(*args, cwd=None, timeout=300, input=None, env=None):
    r = subprocess.run([node_exe(), *map(str, args)], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, input=input,
                       env={**os.environ, **(env or {})})
    if r.returncode:
        raise AssertionError(f"node {' '.join(map(str, args))[:200]} exited {r.returncode}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    return r.stdout


def last_json(text):
    """The last line of text that parses as a JSON object or array."""
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line[:1] in "{[":
            try:
                return json.loads(line)
            except ValueError:
                pass
    raise AssertionError("no JSON line in output:\n" + text[-1500:])


def node_json(code, cwd=None, timeout=300):
    """Run ES-module source (imports resolve from cwd) and parse its last JSON line."""
    cwd = Path(cwd or ".").resolve()
    return last_json(node("--no-warnings", "--input-type=module", "-e", code, cwd=cwd, timeout=timeout))


def _unlink_dir(p):
    """Remove a junction or symlink without ever touching what it points to."""
    if os.path.islink(p):
        os.unlink(p)
    else:
        os.rmdir(p)          # removes a junction; refuses a real folder that still has files


@contextlib.contextmanager
def work_copy(paths, link=(), root="."):
    """A temporary copy of some files and folders, so a build never touches the project.

    paths are copied; link folders (e.g. node_modules) are linked (a junction on Windows) and
    unlinked before the copy is deleted, so their contents are never at risk.
    """
    root = Path(root).resolve()
    tmp = Path(tempfile.mkdtemp(prefix="vkit-copy-"))
    links = []
    try:
        for name in paths:
            src = root / name
            if src.is_dir():
                shutil.copytree(src, tmp / name, symlinks=True)
            elif src.exists():
                (tmp / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, tmp / name)
        for name in link:
            if (root / name).exists():
                dst = tmp / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                if os.name == "nt":
                    subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(root / name)], check=True, capture_output=True)
                else:
                    dst.symlink_to(root / name, target_is_directory=True)
                links.append(dst)
        yield tmp
    finally:
        safe = True
        for dst in links:
            try:
                _unlink_dir(dst)
            except OSError:
                safe = False      # never rmtree through a link that is still there
        if safe:
            shutil.rmtree(tmp, ignore_errors=True)
