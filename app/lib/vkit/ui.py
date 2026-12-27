"""Headless browser tests using the installed Chrome (no browser download).

    from vkit import ui
    with ui.static(".") as base, ui.page(base + "/index.html") as p:
        p.click("#go"); ui.no_errors(p)

    with ui.server([py, "app.py", "--port", str(port)], f"http://127.0.0.1:{port}/", env=...):
        ...
"""
import atexit, contextlib, functools, os, signal, socket, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
from http.server import SimpleHTTPRequestHandler
from io import BytesIO
from pathlib import Path
from vkit import skip, project_root, snapshot_mode
from vkit.local import LocalServer


class _Quiet(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript",
                      ".wasm": "application/wasm", ".json": "application/json"}

    def log_message(self, *a):
        pass


@contextlib.contextmanager
def static(folder):
    srv = LocalServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(Path(folder).resolve())))
    srv.handle_error = lambda *a: None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_free(port):
    """True when nothing listens on 127.0.0.1:port. Check before starting an app on a fixed port:
    on Windows two servers can bind the same port and requests then go to either."""
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", int(port))) != 0


def _descendants(pid):
    """Every process below pid (Linux, macOS). The app stays in the test's own process group, so that
    the board's Stop and timeouts end it too."""
    kids = {}
    for line in subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout.splitlines():
        child, parent = map(int, line.split())
        kids.setdefault(parent, []).append(child)
    out, todo = [], [pid]
    while todo:
        found = kids.get(todo.pop(), [])
        out += found
        todo += found
    return out


@contextlib.contextmanager
def server(cmd, url, cwd=".", env=None, wait=60):
    """Start an app server, wait until url answers, kill its whole process tree afterwards.
    Give the app a free_port() whenever it accepts one, never its usual fixed port."""
    log = tempfile.TemporaryFile()
    p = subprocess.Popen(cmd, cwd=cwd, env={**os.environ, **(env or {})}, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL)

    def output():
        log.seek(0)
        return log.read().decode(errors="replace")[-3000:]

    try:
        end = time.time() + wait
        while True:
            if p.poll() is not None:
                raise AssertionError(f"server exited with {p.returncode}:\n{output()}")
            try:
                urllib.request.urlopen(url, timeout=3)
                break
            except urllib.error.HTTPError:
                break
            except OSError:
                if time.time() > end:
                    raise AssertionError(f"server did not answer {url} in {wait}s:\n{output()}")
                time.sleep(0.3)
        yield p
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            for pid in [p.pid, *_descendants(p.pid)]:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            p.wait(10)
        log.close()


_PW = None          # one Playwright per process: its sync API cannot be started twice


def _playwright():
    global _PW
    if _PW is None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            skip("playwright is not installed in this environment")
        _PW = sync_playwright().start()
        atexit.register(_PW.stop)
    return _PW


@contextlib.contextmanager
def browser(gpu=False):
    args = ["--ignore-gpu-blocklist", "--enable-unsafe-swiftshader", "--autoplay-policy=no-user-gesture-required",
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"]
    if gpu:
        args += ["--enable-unsafe-webgpu", "--enable-gpu"]
        angle = {"win32": "d3d11", "darwin": "metal"}.get(sys.platform)
        args += [f"--use-angle={angle}"] if angle else []
    pw = _playwright()
    b = None
    for channel in ("chrome", "msedge", None):
        try:
            b = pw.chromium.launch(channel=channel, headless=True, args=args)
            break
        except Exception as e:
            err = e
    if not b:
        skip(f"no browser available: {err}")
    try:
        yield b
    finally:
        b.close()


def watch(p):
    """Record page errors, console errors and failed local requests on p.errors."""
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(f"page error: {e}"))
    p.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource")
         and p.errors.append(f"console: {m.text[:300]}"))

    def bad(r):
        if r.status >= 400 and ("127.0.0.1" in r.url or "localhost" in r.url or r.url.startswith("file:")) \
                and not r.url.endswith("favicon.ico"):
            p.errors.append(f"HTTP {r.status} {r.url}")
    p.on("response", bad)
    return p


@contextlib.contextmanager
def page(url=None, width=1280, height=800, gpu=False, offline=False, init=None, timeout=30000, **ctx):
    """offline=True blocks everything that is not local, to prove the page needs no network."""
    with browser(gpu) as b:
        c = b.new_context(viewport={"width": width, "height": height}, **ctx)
        if offline:
            c.route("**/*", lambda r: r.continue_() if r.request.url.startswith(
                ("http://127.0.0.1", "http://localhost", "file:", "data:", "blob:")) else r.abort())
        p = watch(c.new_page())
        p.set_default_timeout(timeout)
        if init:
            p.add_init_script(init)
        if url:
            p.goto(url, wait_until="load")
        yield p


def no_errors(p, ignore=()):
    bad = [e for e in p.errors if not any(i in e for i in ignore)]
    assert not bad, "browser errors:\n" + "\n".join(bad[:15])


def _rel(f):
    try:
        return os.path.relpath(f).replace("\\", "/")
    except ValueError:               # another drive on Windows
        return str(f)


def shot(p, name):
    """Save a screenshot to <project>/_verify/.shots/<name>.png (shown on the board's Screenshots tab)
    and return its path. The whole page, not just the viewport, so an AI judge sees content below the
    fold; sticky headers can then look like they overlap content."""
    d = project_root() / "_verify" / ".shots"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{name}.png"
    p.screenshot(path=str(f), full_page=True)
    return _rel(f)


def _skip_test(msg):
    if "pytest" in sys.modules:
        import pytest
        pytest.skip(msg)
    skip(msg)


def same_as_baseline(p, name, selector=None, tol=0.02):
    """Compare what is on screen (the viewport, or one element) with _verify/baseline/<name>.png.

    A canvas can be busy and still wrong; this catches it. The baseline is saved only on request
    (the board's "Save baseline", or `server.py snapshot`). Without one the test is skipped, so put
    each comparison in its own test function. tol is the allowed mean colour difference (0..1).
    On a mismatch, <name>-now.png and <name>-diff.png are saved next to the screenshots."""
    from PIL import Image, ImageChops, ImageStat
    png = p.locator(selector).first.screenshot() if selector else p.screenshot()
    base = project_root() / "_verify" / "baseline" / f"{name}.png"
    if snapshot_mode():
        base.parent.mkdir(parents=True, exist_ok=True)
        base.write_bytes(png)
        print(f"saved baseline {_rel(base)}")
        return True
    if not base.exists():
        _skip_test(f"no baseline yet for the picture '{name}'. Press 'Save baseline' on the board to keep today's as the reference.")
    now, ref = Image.open(BytesIO(png)).convert("RGB"), Image.open(base).convert("RGB")
    shots = project_root() / "_verify" / ".shots"
    shots.mkdir(parents=True, exist_ok=True)
    if now.size != ref.size:
        now.save(shots / f"{name}-now.png")
        raise AssertionError(f"'{name}' is {now.size[0]}x{now.size[1]}, its baseline {ref.size[0]}x{ref.size[1]}")
    diff = ImageChops.difference(now, ref)
    score = sum(ImageStat.Stat(diff).mean) / 3 / 255
    if score > tol:
        now.save(shots / f"{name}-now.png")
        diff.point(lambda v: min(255, v * 4)).save(shots / f"{name}-diff.png")
        raise AssertionError(f"'{name}' differs from its baseline by {score:.1%} (allowed {tol:.1%}); "
                             f"see _verify/.shots/{name}-now.png and {name}-diff.png")
    return True


def canvas_varies(p, selector="canvas"):
    """Assert that the element on screen is not one flat colour (works for WebGL too). Returns True."""
    from io import BytesIO
    from PIL import Image
    img = Image.open(BytesIO(p.locator(selector).first.screenshot())).convert("RGB").resize((64, 64))
    colours = len(set(getattr(img, "get_flattened_data", img.getdata)()))
    assert colours > 8, f"{selector} looks blank ({colours} colours)"
    return True


def no_overflow(p):
    """The page must not scroll sideways."""
    over = p.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert over <= 1, f"page is {over}px wider than the window"
