"""Double-clicking Start Verifier, the way a new user does: first start, starting it again while it
runs, a remembered port now taken by another program, and no Python at all."""
import json, os, shutil, subprocess, sys, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import pytest
from kitenv import KIT, tmp

WIN = os.name == "nt"
LAUNCHER = KIT / ("Start Verifier.cmd" if WIN else "start-verifier.sh")


def launch_cmd():
    return ["cmd", "/c", str(LAUNCHER)] if WIN else ["sh", str(LAUNCHER)]


def env_for(home, **extra):
    e = {k: v for k, v in os.environ.items() if not k.startswith("VERIFIER_")}
    e.update(VERIFIER_HOME=str(home), VERIFIER_NO_BROWSER="1", **extra)
    if not WIN:
        e["HOME"] = str(home.parent)
    return e


def hello(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=2) as r:
            return json.loads(r.read()).get("app") == "verifier"
    except Exception:
        return False


def wait_board(home, proc, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        info = json.loads((home / "server.json").read_text()) if (home / "server.json").exists() else {}
        if info.get("pid") and info.get("port") and hello(info["port"]):
            return info
        if proc.poll() is not None:
            break
        time.sleep(0.3)
    out = proc.stdout.read() if proc.poll() is not None else ""
    raise AssertionError(f"the board did not come up (exit {proc.poll()}):\n{out}")


def stop(proc):
    if WIN:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()
    proc.wait(10)


def start(home, **extra):
    return subprocess.Popen(launch_cmd(), env=env_for(home, **extra), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", cwd=str(home.parent),
                            **({"start_new_session": True} if not WIN else {}))


@pytest.fixture
def foreign():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"another app")

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_first_start_then_a_second_double_click_reuses_the_running_board():
    home = tmp() / "vhome"
    first = start(home)
    try:
        info = wait_board(home, first)
        again = subprocess.run(launch_cmd(), env=env_for(home), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               timeout=60, cwd=str(home.parent))
        assert again.returncode == 0, again.stdout + again.stderr
        assert f"already running at http://127.0.0.1:{info['port']}/" in again.stdout
        assert first.poll() is None                     # the first board is untouched
    finally:
        stop(first)


def test_a_remembered_port_taken_by_another_program_is_left_alone(foreign):
    home = tmp() / "vhome"
    home.mkdir(parents=True)
    (home / "server.json").write_text(json.dumps({"port": foreign, "pid": 999999}))
    proc = start(home)
    try:
        info = wait_board(home, proc)
        assert info["port"] != foreign
        assert urllib.request.urlopen(f"http://127.0.0.1:{foreign}/").read() == b"another app"
    finally:
        stop(proc)


def test_the_board_keeps_its_address_between_starts():
    home = tmp() / "vhome"
    proc = start(home)
    try:
        port = wait_board(home, proc)["port"]
    finally:
        stop(proc)
    proc = start(home)
    try:
        assert wait_board(home, proc)["port"] == port
    finally:
        stop(proc)


@pytest.mark.skipif(not WIN, reason="the Windows launcher's own Python search")
def test_without_python_the_launcher_says_what_to_install():
    home = tmp() / "vhome"
    system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    if any(shutil.which(p, path=system32) for p in ("py", "python", "python3")):
        pytest.skip("this machine has Python in System32")
    env = env_for(home, PATH=system32, USERPROFILE=str(home.parent))
    r = subprocess.run(launch_cmd(), env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert "needs Python 3.9 or newer" in r.stdout


def test_launcher_files_have_the_line_endings_their_platform_needs():
    cmd = (KIT / "Start Verifier.cmd").read_bytes()
    assert cmd.count(b"\r\n") == cmd.count(b"\n"), "Start Verifier.cmd must use CRLF or cmd mis-reads its labels"
    for name in ("start-verifier.sh", "Start Verifier.command"):
        data = (KIT / name).read_bytes()
        assert b"\r" not in data, f"{name} must use LF or sh fails on macOS and Linux"
        assert data.startswith(b"#!/bin/sh\n")
    attrs = (KIT / ".gitattributes").read_text()
    assert "*.cmd" in attrs and "eol=crlf" in attrs and "*.sh" in attrs and "*.command" in attrs
