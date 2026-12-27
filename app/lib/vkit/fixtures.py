"""Stand-ins that tests keep needing, so they are not rewritten for every project.

    from vkit import fixtures
    fixtures.photo("x.jpg", exif={"Model": "Example Cam", "ExposureTime": (1, 2000), "ISOSpeedRatings": 800})
    with fixtures.fake_server({"/api/route": {"km": 4.2}}) as srv:      # srv.url, srv.requests
        ...
    fake = fixtures.fake_claude(tmp_dir, items=[{"id": "a", "pass": True, "evidence": "seen"}])
    env = {**os.environ, **fake.env}; ...; fake.calls()                # what the judge was asked
    repo = fixtures.git_repo({"mod.py": "X = 1"})                      # committed throwaway repository
"""
import contextlib, datetime, json, os, shutil, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from vkit import skip
from vkit.local import LocalServer

# EXIF tag numbers for the common camera fields. Values in tuples are written as RATIONAL, the way
# cameras write them (Pillow writes plain floats as DOUBLE, which real EXIF readers treat differently).
EXIF_TAGS = {"Make": 0x010F, "Model": 0x0110, "Orientation": 0x0112, "Software": 0x0131, "DateTime": 0x0132,
             "Artist": 0x013B}
EXIF_SUB = {"ExposureTime": 0x829A, "FNumber": 0x829D, "ISOSpeedRatings": 0x8827, "DateTimeOriginal": 0x9003,
            "FocalLength": 0x920A, "LensModel": 0xA434, "ExposureBiasValue": 0x9204}


def photo(path, size=(320, 240), exif=None, seed=0, quality=90):
    """Write a JPEG with real-camera-style EXIF. The picture is a seeded random scene (not one flat
    colour or a plain gradient), so focus, exposure and similarity code has something real to chew on."""
    try:
        from PIL import Image, ImageDraw, ImageFilter
        from PIL.TiffImagePlugin import IFDRational
    except ImportError:
        skip("Pillow is not installed (python app/server.py env)")
    import random
    rnd = random.Random(seed)
    img = Image.new("RGB", size, tuple(rnd.randrange(40, 200) for _ in range(3)))
    d = ImageDraw.Draw(img)
    for _ in range(12):
        x, y = rnd.randrange(size[0]), rnd.randrange(size[1])
        r = rnd.randrange(5, max(6, min(size) // 3))
        d.ellipse([x - r, y - r, x + r, y + r], fill=tuple(rnd.randrange(256) for _ in range(3)))
    img = img.filter(ImageFilter.GaussianBlur(rnd.choice([0, 0.5, 1.5])))
    info = {"Make": "Canon", "Model": "Canon EOS R6", "DateTimeOriginal": "2024:05:01 10:00:00",
            "ExposureTime": (1, 1000), "FNumber": (56, 10), "ISOSpeedRatings": 400, "FocalLength": (300, 1),
            **(exif or {})}
    ex = img.getexif()
    sub = ex.get_ifd(0x8769)

    def val(v):
        if isinstance(v, tuple) and len(v) == 2:
            return IFDRational(*v)
        if isinstance(v, datetime.datetime):
            return v.strftime("%Y:%m:%d %H:%M:%S")
        return v
    for k, v in info.items():
        if k in EXIF_TAGS:
            ex[EXIF_TAGS[k]] = val(v)
        elif k in EXIF_SUB:
            sub[EXIF_SUB[k]] = val(v)
        else:
            raise KeyError(f"unknown EXIF field {k}; known: {sorted({**EXIF_TAGS, **EXIF_SUB})}")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=quality, exif=ex.tobytes())
    return Path(path)


class _FakeClaude:
    def __init__(self, folder, reply):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.log = folder / "fake_claude_calls.jsonl"
        script = folder / "fake_claude.py"
        script.write_text(
            "import json, os, sys\n"
            "rec = {'argv': sys.argv[1:], 'stdin': sys.stdin.read(),\n"
            "       'env': sorted(k for k in os.environ if k.startswith(('CLAUDECODE', 'CLAUDE_CODE')))}\n"
            f"open({str(self.log)!r}, 'a', encoding='utf-8').write(json.dumps(rec) + '\\n')\n"
            f"print({reply!r})\n", "utf-8")
        self.env = {"VERIFIER_CLAUDE_CMD": f'"{sys.executable}" "{script}"', "VERIFIER_FORCE": "1"}

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(l) for l in self.log.read_text("utf-8").splitlines() if l.strip()]


def fake_claude(folder, items=None, cost=0.01, reply=None):
    """A stand-in for the claude command that records each call and answers with the given verdict
    items (or the raw reply text). Merge .env into a test's environment; read .calls() afterwards."""
    if reply is None:
        reply = json.dumps({"result": json.dumps({"items": items or []}), "total_cost_usd": cost, "subtype": "success"})
    return _FakeClaude(folder, reply)


@contextlib.contextmanager
def fake_server(routes):
    """A local stand-in for a web service. routes maps a path to a JSON-able body, a (status, body)
    pair, or a function(method, path, body) -> (status, body). Unknown paths answer 404. Every request
    is kept in .requests as (method, path, body)."""
    requests = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def handle_any(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8", "replace")
            requests.append((self.command, self.path, body))
            path = self.path.split("?")[0]
            r = routes.get(self.path, routes.get(path))
            if r is None:
                status, out = 404, {"error": "no such route in fake_server"}
            elif callable(r):
                status, out = r(self.command, self.path, body)
            elif isinstance(r, tuple):
                status, out = r
            else:
                status, out = 200, r
            data = out if isinstance(out, bytes) else (out if isinstance(out, str) else json.dumps(out)).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json" if not isinstance(out, (str, bytes)) else "text/plain")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = handle_any

    srv = LocalServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    class Info:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
    Info.requests = requests
    try:
        yield Info
    finally:
        srv.shutdown()
        srv.server_close()


def git_repo(files=None, path=None, message="base"):
    """A throwaway git repository with files ({relative path: text}) committed. Skips without git."""
    if not shutil.which("git"):
        skip("git is not installed")
    root = Path(path or tempfile.mkdtemp(prefix="vkit-repo-"))
    for rel, text in (files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, "utf-8")
    g = lambda *a: subprocess.run(["git", "-c", "user.email=test@example.com", "-c", "user.name=test",
                                   "-c", "commit.gpgsign=false", *a], cwd=root, capture_output=True, text=True, check=True)
    g("init", "-q")
    g("add", "-A")
    g("commit", "-qm", message, "--allow-empty")
    return root
