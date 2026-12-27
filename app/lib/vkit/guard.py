"""Prove a test left real data alone.

    from vkit import guard
    with guard.untouched(["C:/Users/me/Photos", "data/live.db"]):
        run_the_app_against_a_copy()

Fails (AssertionError) if any file under the given paths was added, removed or changed while the
block ran. Compares size and modification time, which is cheap even for large photo or game folders;
pass hash=True to compare contents too (slower, for small folders).
"""
import contextlib, hashlib, os
from pathlib import Path


def snapshot(paths, hash=False):
    out = {}
    for p in map(Path, paths):
        files = [p] if p.is_file() else (sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [])
        if not p.exists():
            out[str(p)] = None
        for f in files:
            try:
                st = f.stat()
                sig = (st.st_size, st.st_mtime_ns)
                if hash:
                    sig += (hashlib.sha1(f.read_bytes()).hexdigest(),)
                out[str(f)] = sig
            except OSError:
                out[str(f)] = "unreadable"
    return out


def compare(before, after):
    changes = []
    for k in sorted(set(before) | set(after)):
        a, b = before.get(k, "absent"), after.get(k, "absent")
        if a != b:
            what = "added" if a in ("absent", None) else "removed" if b in ("absent", None) else "changed"
            changes.append(f"{what}: {k}")
    return changes


@contextlib.contextmanager
def untouched(paths, hash=False):
    paths = [paths] if isinstance(paths, (str, os.PathLike)) else list(paths)
    before = snapshot(paths, hash)
    yield
    changes = compare(before, snapshot(paths, hash))
    assert not changes, f"real data was modified ({len(changes)} change(s)):\n" + "\n".join(changes[:20])
