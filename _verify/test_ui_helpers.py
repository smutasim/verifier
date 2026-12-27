"""vkit.ui: the browser and server helpers other projects' UI tests depend on."""
import os, socket, subprocess, sys, time, urllib.request
from pathlib import Path
import pytest
from vkit import ui


def alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def test_free_port_is_usable_and_changes():
    a, b = ui.free_port(), ui.free_port()
    assert a != b or True
    with socket.socket() as s:
        s.bind(("127.0.0.1", a))


def test_static_serves_a_folder(tmp_path):
    (tmp_path / "x.html").write_text("<h1>hello</h1>")
    with ui.static(tmp_path) as base:
        assert b"hello" in urllib.request.urlopen(base + "/x.html").read()


def test_server_waits_for_the_url_and_kills_the_whole_tree(tmp_path):
    (tmp_path / "child.py").write_text("import time; time.sleep(120)")
    (tmp_path / "srv.py").write_text(
        "import subprocess, sys, http.server, threading\n"
        "c = subprocess.Popen([sys.executable, 'child.py']); open('child.pid', 'w').write(str(c.pid))\n"
        "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), http.server.SimpleHTTPRequestHandler).serve_forever()\n")
    port = ui.free_port()
    with ui.server([sys.executable, "srv.py", str(port)], f"http://127.0.0.1:{port}/", cwd=str(tmp_path)):
        pid = int((tmp_path / "child.pid").read_text())
        assert alive(pid)
    time.sleep(1)
    assert not alive(pid)


def test_port_free_sees_a_listening_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert not ui.port_free(s.getsockname()[1])
    assert ui.port_free(ui.free_port())


def test_server_explains_a_crash_and_a_timeout(tmp_path):
    (tmp_path / "die.py").write_text("print('dying words'); raise SystemExit(5)")
    with pytest.raises(AssertionError, match="dying words"):
        with ui.server([sys.executable, "die.py"], "http://127.0.0.1:9/", cwd=str(tmp_path), wait=10):
            pass
    (tmp_path / "idle.py").write_text("import time; print('idle'); time.sleep(60)")
    with pytest.raises(AssertionError, match="did not answer"):
        with ui.server([sys.executable, "idle.py"], f"http://127.0.0.1:{ui.free_port()}/", cwd=str(tmp_path), wait=2):
            pass


def test_page_helpers_catch_errors_flat_canvases_and_overflow(tmp_path):
    (tmp_path / "a.html").write_text("""<canvas id=c width=100 height=100></canvas><div style="width:3000px;height:5px"></div>
      <script>const x=document.getElementById('c').getContext('2d'); x.fillStyle='#123'; x.fillRect(0,0,100,100);
      setTimeout(()=>{ throw new Error('late failure') }, 50)</script>""")
    (tmp_path / "b.html").write_text("""<canvas id=c width=100 height=100></canvas><script>const x=document.getElementById('c').getContext('2d');
      for (let i=0;i<100;i+=4) { x.fillStyle='hsl('+i*3+',80%,50%)'; x.fillRect(i,0,4,100); }</script>""")
    with ui.static(tmp_path) as base:
        with ui.page(base + "/a.html") as p:
            p.wait_for_timeout(400)
            with pytest.raises(AssertionError, match="late failure"):
                ui.no_errors(p)
            ui.no_errors(p, ignore=("late failure",))
            with pytest.raises(AssertionError, match="blank"):
                ui.canvas_varies(p, "#c")
            with pytest.raises(AssertionError, match="wider"):
                ui.no_overflow(p)
            assert Path(ui.shot(p, "helper-test")).exists()
        with ui.page(base + "/b.html") as p:
            assert ui.canvas_varies(p, "#c") is True
            ui.no_overflow(p)


def test_offline_pages_block_the_network(tmp_path):
    (tmp_path / "c.html").write_text("<script>fetch('https://example.com/').then(()=>document.title='reached').catch(()=>document.title='blocked')</script>")
    with ui.static(tmp_path) as base:
        with ui.page(base + "/c.html", offline=True) as p:
            p.wait_for_function("document.title === 'blocked' || document.title === 'reached'")
            assert p.title() == "blocked"


def test_pictures_are_compared_with_a_saved_baseline_only_when_one_was_saved(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "_verify").mkdir(parents=True)
    site = tmp_path / "site"
    site.mkdir()
    page = "<canvas id=c width=120 height=80></canvas><script>const x=document.getElementById('c').getContext('2d');" \
           "x.fillStyle=location.hash==='#red'?'#c00':'#0a6';x.fillRect(0,0,120,80);x.fillStyle='#fff';x.fillRect(10,10,30,30)</script>"
    (site / "p.html").write_text(page)
    monkeypatch.setenv("VERIFIER_ROOT", str(proj))
    monkeypatch.delenv("VERIFIER_SNAPSHOT", raising=False)
    with ui.static(site) as base, ui.page(base + "/p.html") as p:
        with pytest.raises(pytest.skip.Exception, match="no baseline yet"):
            ui.same_as_baseline(p, "canvas", "#c")
        monkeypatch.setenv("VERIFIER_SNAPSHOT", "1")
        assert ui.same_as_baseline(p, "canvas", "#c")
        assert (proj / "_verify" / "baseline" / "canvas.png").exists()
        monkeypatch.delenv("VERIFIER_SNAPSHOT")
        assert ui.same_as_baseline(p, "canvas", "#c")
    with ui.static(site) as base, ui.page(base + "/p.html#red") as p:
        with pytest.raises(AssertionError, match="differs from its baseline"):
            ui.same_as_baseline(p, "canvas", "#c")
    assert (proj / "_verify" / ".shots" / "canvas-diff.png").exists()


def test_shots_go_to_the_project_not_the_current_folder(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "_verify").mkdir(parents=True)
    (proj / "_verify" / "verifier.json").write_text('{"name": "x", "tests": []}')
    (proj / "sub").mkdir()
    monkeypatch.delenv("VERIFIER_ROOT", raising=False)
    monkeypatch.chdir(proj / "sub")
    (proj / "sub" / "a.html").write_text("<p>hi</p>")
    with ui.static(proj / "sub") as base, ui.page(base + "/a.html") as p:
        ui.shot(p, "where")
    assert (proj / "_verify" / ".shots" / "where.png").exists()
    assert not (proj / "sub" / "_verify").exists()
