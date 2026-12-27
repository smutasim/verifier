"""The helpers every project's tests lean on, each run the way a project would run them."""
import json, os, shutil, subprocess, sys, textwrap
from pathlib import Path
import pytest
import kitenv
from kitenv import APP, LIB, PY, tmp


CLEAN = ("VERIFIER_ROOT", "VERIFIER_SNAPSHOT", "VERIFIER_FORCE", "VERIFIER_PT_SELECT", "VERIFIER_CASES", "VERIFIER_CLAUDE_CMD")


def base_env(**extra):
    """The environment a test of a made-up project gets: none of this board run's own settings."""
    e = {k: v for k, v in os.environ.items() if k not in CLEAN}
    e.update(PYTHONPATH=str(LIB), PYTHONIOENCODING="utf-8", **extra)
    return e


def run(code, cwd=None, env=None, timeout=60, args=()):
    e = base_env(**(env or {}))
    first, _, rest = code.partition("\n")
    code = first + "\n" + textwrap.dedent(rest)
    return subprocess.run([PY, "-B", "-c", code, *args], cwd=cwd, env=e, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def test_skip_ends_with_exit_77_and_the_reason():
    r = run("import vkit; vkit.skip('no gizmo')")
    assert r.returncode == 77 and "no gizmo" in r.stdout


def test_need_skips_only_for_missing_modules():
    assert run("import vkit; vkit.need('json', 'os')").returncode == 0
    r = run("import vkit; vkit.need('json', 'definitely_not_a_module_xyz')")
    assert r.returncode == 77 and "definitely_not_a_module_xyz" in r.stdout


def test_last_json_takes_the_last_json_line_and_ignores_noise():
    r = run("""import vkit
        print(vkit.last_json('warn\\n{"a": 1}\\nmore noise\\n[1, 2]\\n{broken\\n'))
        try: vkit.last_json('nothing here')
        except AssertionError as e: print('raised', 'nothing here' in str(e))""")
    assert "[1, 2]" in r.stdout and "raised True" in r.stdout


def test_node_helpers_run_code_and_report_failures():
    if not shutil.which("node") and not Path("C:/Program Files/nodejs/node.exe").exists():
        pytest.skip("no Node.js")
    r = run("""import vkit
        print(vkit.node_json("console.log('noise'); console.log(JSON.stringify({n: 6 * 7}))"))
        try: vkit.node('-e', 'process.exit(3)')
        except AssertionError as e: print('failed', 'exited 3' in str(e))""")
    assert "{'n': 42}" in r.stdout and "failed True" in r.stdout, r.stdout + r.stderr


def test_work_copy_copies_cleans_up_and_never_deletes_through_a_link():
    proj = tmp()
    (proj / "src").mkdir(); (proj / "src" / "a.txt").write_text("a"); (proj / "keep").mkdir(); (proj / "keep" / "precious.txt").write_text("do not lose")
    r = run("""import vkit, sys, os
        with vkit.work_copy(['src'], link=['keep'], root=sys.argv[1]) as d:
            print(os.listdir(d), open(str(d) + '/src/a.txt').read(), os.listdir(str(d) + '/keep'))
            open(str(d) + '/src/new.txt', 'w').write('x')
            print(d)""", args=[str(proj)])
    assert r.returncode == 0, r.stderr
    lines = r.stdout.strip().splitlines()
    assert "'src'" in lines[0] and "precious.txt" in lines[0]
    assert (proj / "keep" / "precious.txt").read_text() == "do not lose"        # the linked folder is intact
    assert not (proj / "src" / "new.txt").exists() and not Path(lines[-1]).exists()


def test_work_copy_cleans_up_even_when_the_body_raises():
    proj = tmp(); (proj / "f.txt").write_text("x")
    r = run("""import vkit, sys
        try:
            with vkit.work_copy(['f.txt'], root=sys.argv[1]) as d:
                print(d); raise RuntimeError('boom')
        except RuntimeError: pass""", args=[str(proj)])
    assert not Path(r.stdout.strip()).exists()


def make_tests(tmp_path, body):
    (tmp_path / "t.py").write_text(textwrap.dedent(body))
    return tmp_path


@pytest.mark.parametrize("body,code", [
    ("def test_a():\n    assert True", 0),
    ("def test_a():\n    assert False", 1),
    ("import pytest\n@pytest.mark.skip\ndef test_a():\n    pass", 77),
    ("import pytest\n@pytest.mark.skip\ndef test_a():\n    pass\ndef test_b():\n    pass", 0),
    ("import pytest\npytest.skip('no data', allow_module_level=True)", 77),
])
def test_pt_wrapper_exit_codes(tmp_path, body, code):
    make_tests(tmp_path, body)
    r = run("import runpy, sys; sys.argv = ['pt', 't.py']; runpy.run_module('vkit.pt', run_name='__main__')", cwd=tmp_path)
    assert r.returncode == code, r.stdout + r.stderr


def pt(cwd, *args, env=None):
    return subprocess.run([PY, "-B", "-m", "vkit.pt", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=base_env(**(env or {})), timeout=120)


def test_pt_reports_each_case_and_reruns_only_the_failed_ones(tmp_path):
    make_tests(tmp_path, """
        import pytest, os
        def test_good(): pass
        def test_bad(): assert os.path.exists("fixed")
        @pytest.mark.parametrize("n", [1, 2])
        def test_param(n): assert n == 1
        @pytest.mark.skip(reason="later")
        def test_skipped(): pass
        """)
    cases = tmp_path / "cases.json"
    r = pt(tmp_path, "t.py", "-k", "not nothing", env={"VERIFIER_CASES": str(cases)})
    c = json.loads(cases.read_text())
    assert r.returncode == 1
    assert len(c["passed"]) == 2 and len(c["skipped"]) == 1
    assert [x.split("::")[1] for x in c["failed"]] == ["test_bad", "test_param[2]"]
    assert all(Path(x.split("::")[0]).is_absolute() for x in c["failed"])
    (tmp_path / "fixed").write_text("")
    r = pt(tmp_path, "t.py", "-k", "not nothing", env={"VERIFIER_CASES": str(cases), "VERIFIER_PT_SELECT": json.dumps(c["failed"])})
    again = json.loads(cases.read_text())
    assert "Re-running 2 failed case(s)" in r.stdout
    assert len(again["passed"]) + len(again["failed"]) == 2                  # only the two were run
    assert [x.split("::")[1] for x in again["failed"]] == ["test_param[2]"]


def test_pt_keeps_options_but_drops_other_selections():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ptmod", LIB / "vkit" / "pt.py")
    src = (LIB / "vkit" / "pt.py").read_text().replace("\nmain()\n", "\n")
    ns = {}
    exec(compile(src, "pt.py", "exec"), ns)
    assert ns["keep_options"](["-x", "t.py", "-k", "a or b", "-p", "plug", "--tb=short", "u.py"]) == ["-x", "-p", "plug", "--tb=short"]


def test_site_broken_links_finds_missing_files_and_ignores_the_rest(tmp_path):
    (tmp_path / "index.html").write_text('<a href="a.html">a</a><a href="gone.html">x</a><img src="img/x.png"><a href="https://e.com">e</a>'
                                         '<a href="#top">t</a><a href="mailto:a@b">m</a><script>var s="<a href=\'nope.html\'>"</script>')
    (tmp_path / "a.html").write_text("<p>hi</p>")
    r = run("from vkit import site; site.broken_links('.')", cwd=tmp_path)
    assert r.returncode != 0 and "gone.html" in r.stderr and "img/x.png" in r.stderr and "nope.html" not in r.stderr
    assert "a.html" not in r.stderr.replace("gone.html", "")
    r = run("from vkit import site; site.broken_links('.', ignore=('gone', 'img/'))", cwd=tmp_path)
    assert r.returncode == 0, r.stderr


def test_gltf_validator_skips_cleanly_when_not_installed_and_rejects_bad_models(tmp_path):
    (tmp_path / "bad.glb").write_bytes(b"not a model")
    r = run("from vkit import gltf; gltf.validate(['bad.glb'])", cwd=tmp_path, env={"VERIFIER_NODE": str(tmp_path / "none")})
    assert r.returncode == 77
    real = Path.home() / ".verifier" / "node" / "node_modules" / "gltf-validator"
    if real.exists():
        r = run("from vkit import gltf; gltf.validate(['bad.glb'])", cwd=tmp_path)
        assert r.returncode != 0 and r.returncode != 77


# ---- regression helper, on a real (temporary) git repository
@pytest.fixture
def repo(tmp_path):
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    g = lambda *a: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=tmp_path, capture_output=True, text=True, check=True)
    (tmp_path / "mod.py").write_text("def value():\n    return 10.0\n")
    (tmp_path / "_verify").mkdir()
    (tmp_path / "_verify" / "probe.py").write_text("import json, mod\nprint('noise')\nd = {'v': mod.value(), 'items': [1, 2], 'name': 'x'}\nd.update(getattr(mod, 'ADD', {}))\nif getattr(mod, 'DROP', False): del d['items']\nprint(json.dumps(d))\n")
    g("init", "-q"); g("add", "-A"); g("commit", "-qm", "base")
    return tmp_path


def regress(cwd, *args, env=None):
    return subprocess.run([PY, "-B", "-m", "vkit.regress", "_verify/probe.py", *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=base_env(**(env or {})), timeout=120)


def test_regress_passes_when_nothing_changed(repo):
    assert regress(repo).returncode == 0


def test_regress_names_what_changed(repo):
    (repo / "mod.py").write_text("def value():\n    return 11.0\n")
    r = regress(repo)
    assert r.returncode == 1 and "$.v" in (r.stdout + r.stderr) and "10.0" in (r.stdout + r.stderr) and "11.0" in (r.stdout + r.stderr)


def test_regress_tolerance_allows_small_drift_but_not_large(repo):
    (repo / "mod.py").write_text("def value():\n    return 10.0000001\n")
    assert regress(repo, "--tol", "1e-3").returncode == 0
    assert regress(repo, "--tol", "1e-12").returncode == 1


def test_regress_flags_lost_outputs_but_welcomes_new_ones(repo):
    (repo / "mod.py").write_text("def value():\n    return 10.0\nADD = {'extra': 1}\n")
    assert regress(repo).returncode == 0                      # a new output is not a regression
    (repo / "mod.py").write_text("def value():\n    return 10.0\nDROP = True\n")
    r = regress(repo)
    assert r.returncode == 1 and "items" in r.stdout + r.stderr and "gone" in r.stdout + r.stderr


def test_regress_uses_todays_probe_on_the_old_code(repo):
    """The baseline gets the current _verify/, so a new probe is measured on both sides."""
    (repo / "_verify" / "probe.py").write_text((repo / "_verify" / "probe.py").read_text() + "# changed probe\n")
    assert regress(repo).returncode == 0


def test_regress_skips_without_a_commit_or_without_git(tmp_path):
    (tmp_path / "_verify").mkdir(); (tmp_path / "_verify" / "probe.py").write_text("print('{}')")
    r = regress(tmp_path)
    assert r.returncode == 77 and "no baseline yet" in r.stdout and "Save baseline" in r.stdout
    if shutil.which("git"):
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        assert regress(tmp_path).returncode == 77            # a repository with no commit yet


def test_regress_uses_a_saved_baseline_before_the_first_commit(tmp_path):
    (tmp_path / "_verify").mkdir()
    (tmp_path / "v.txt").write_text("1")
    (tmp_path / "_verify" / "probe.py").write_text("import json; print(json.dumps({'v': int(open('v.txt').read())}))")
    r = regress(tmp_path, env={"VERIFIER_SNAPSHOT": "1"})
    assert r.returncode == 0 and "saved baseline" in r.stdout
    assert json.loads((tmp_path / "_verify" / "baseline" / "probe.json").read_text()) == {"v": 1}
    r = regress(tmp_path)
    assert r.returncode == 0 and "the saved baseline" in r.stdout
    (tmp_path / "v.txt").write_text("2")
    r = regress(tmp_path)
    assert r.returncode == 1 and "$.v: commit 1 -> now 2" in r.stdout and "saved baseline" in r.stdout


def test_regress_prefers_the_last_commit_over_a_saved_baseline(repo):
    (repo / "_verify" / "baseline").mkdir()
    (repo / "_verify" / "baseline" / "probe.json").write_text('{"v": 99}')
    r = regress(repo)
    assert r.returncode == 0 and "HEAD" in r.stdout


def test_regress_reports_a_probe_that_crashes(repo):
    (repo / "_verify" / "probe.py").write_text("raise SystemExit('probe broke')")
    r = regress(repo)
    assert r.returncode not in (0, 77) and "probe broke" in r.stdout + r.stderr


# ---- the AI judge, driven by a stand-in for the claude command (no money spent)
FAKE = '''
import json, os, sys
open(os.environ["FAKE_LOG"], "w").write(json.dumps({"argv": sys.argv[1:], "stdin": sys.stdin.read(),
    "env": [k for k in os.environ if k.startswith(("CLAUDECODE", "CLAUDE_CODE"))]}))
print(os.environ["FAKE_REPLY"])
'''


def judge(tmp_path, reply, rubric='{"a": "A is true", "b": "B is true"}', extra_env=None):
    (tmp_path / "fake.py").write_text(FAKE)
    log = tmp_path / "log.json"
    env = {"VERIFIER_CLAUDE_CMD": f'"{PY}" "{tmp_path / "fake.py"}"', "FAKE_LOG": str(log), "FAKE_REPLY": reply,
           "CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "x", **(extra_env or {})}
    r = run(f"from vkit import agent; agent.judge('Check things.', {rubric}, files=['x.md'])", cwd=tmp_path, env=env)
    return r, (json.loads(log.read_text()) if log.exists() else None)


def reply(items, cost=0.0123):
    return json.dumps({"result": json.dumps({"items": items}), "total_cost_usd": cost, "subtype": "success"})


def test_judge_passes_and_reports_cost_when_every_item_passes(tmp_path):
    r, log = judge(tmp_path, reply([{"id": "a", "pass": True, "evidence": "saw a"}, {"id": "b", "pass": True, "evidence": "saw b"}]))
    assert r.returncode == 0 and "VERIFIER_COST_USD=0.0123" in r.stdout and "all 2 items passed" in r.stdout


def test_judge_fails_naming_the_item_that_failed(tmp_path):
    r, _ = judge(tmp_path, reply([{"id": "a", "pass": True, "evidence": "ok"}, {"id": "b", "pass": False, "evidence": "b was missing"}]))
    assert r.returncode == 1 and "FAIL b: b was missing" in r.stdout and "expected: B is true" in r.stdout


def test_judge_does_not_pass_an_item_the_model_never_graded(tmp_path):
    r, _ = judge(tmp_path, reply([{"id": "a", "pass": True, "evidence": "ok"}]))
    assert r.returncode == 1 and "FAIL b" in r.stdout


def test_judge_only_accepts_a_real_true(tmp_path):
    r, _ = judge(tmp_path, reply([{"id": "a", "pass": "yes", "evidence": "x"}, {"id": "b", "pass": True, "evidence": "y"}]))
    assert r.returncode == 1 and "FAIL a" in r.stdout


@pytest.mark.parametrize("bad", ["not json at all", json.dumps({"result": "I think it is fine", "total_cost_usd": 0.01})])
def test_judge_errors_instead_of_passing_on_garbage(tmp_path, bad):
    r, _ = judge(tmp_path, bad)
    assert r.returncode not in (0, 77) and "ERROR" in (r.stdout + r.stderr)


def test_judge_limits_the_model_to_cheap_read_only_work(tmp_path):
    r, log = judge(tmp_path, reply([{"id": "a", "pass": True, "evidence": "x"}, {"id": "b", "pass": True, "evidence": "y"}]))
    argv = log["argv"]
    val = lambda flag: argv[argv.index(flag) + 1]
    assert val("--model") == "haiku" and val("--max-budget-usd") == "0.30" and val("--max-turns") == "12"
    assert val("--allowedTools") == "Read,Glob,Grep"
    for tool in ("Bash", "PowerShell", "Edit", "Write", "WebFetch", "WebSearch", "Agent"):
        assert tool in val("--disallowedTools").split(",")
    assert "--strict-mcp-config" in argv and "-p" in argv
    assert "A is true" in log["stdin"] and "x.md" in log["stdin"]
    assert log["env"] == [], "the parent session's Claude variables must not leak into the judge"


def test_judge_limits_can_be_changed_by_the_environment(tmp_path):
    _, log = judge(tmp_path, reply([{"id": "a", "pass": True, "evidence": "x"}, {"id": "b", "pass": True, "evidence": "y"}]),
                   extra_env={"VERIFIER_MODEL": "sonnet", "VERIFIER_BUDGET_USD": "1.50"})
    assert log["argv"][log["argv"].index("--model") + 1] == "sonnet" and log["argv"][log["argv"].index("--max-budget-usd") + 1] == "1.50"


def test_judge_skips_when_claude_is_not_installed(tmp_path):
    r = run("from vkit import agent; agent.judge('t', {'a': 'x'})", cwd=tmp_path,
            env={"PATH": str(tmp_path), "VERIFIER_CLAUDE_CMD": "", "USERPROFILE": str(tmp_path), "HOME": str(tmp_path)})
    assert r.returncode == 77 and "claude" in r.stdout


def test_judge_is_not_paid_for_again_while_nothing_changed(tmp_path):
    (tmp_path / "x.md").write_text("version 1")
    ok = reply([{"id": "a", "pass": True, "evidence": "x"}, {"id": "b", "pass": True, "evidence": "y"}])
    r1, _ = judge(tmp_path, ok)
    (tmp_path / "log.json").unlink()
    r2, log = judge(tmp_path, ok)
    assert "VERIFIER_COST_USD" in r1.stdout and log is None                       # second time claude was not called
    assert "VERIFIER_CACHED=1" in r2.stdout and "VERIFIER_COST_USD" not in r2.stdout and r2.returncode == 0
    (tmp_path / "x.md").write_text("version 2")
    r3, log = judge(tmp_path, ok)
    assert log is not None and "VERIFIER_CACHED" not in r3.stdout                  # a changed file is judged again
    r4, log = judge(tmp_path, ok, extra_env={"VERIFIER_FORCE": "1"})
    assert log is not None                                                         # and so is a forced run


def test_judge_failures_are_never_cached(tmp_path):
    bad = reply([{"id": "a", "pass": False, "evidence": "no"}, {"id": "b", "pass": True, "evidence": "y"}])
    judge(tmp_path, bad)
    (tmp_path / "log.json").unlink()
    r, log = judge(tmp_path, bad)
    assert r.returncode == 1 and log is not None


def test_judge_reports_the_pictures_it_was_shown(tmp_path):
    (tmp_path / "shot.png").write_bytes(b"x")
    (tmp_path / "fake.py").write_text(FAKE)
    env = {"VERIFIER_CLAUDE_CMD": f'"{PY}" "{tmp_path / "fake.py"}"', "FAKE_LOG": str(tmp_path / "l.json"),
           "FAKE_REPLY": reply([{"id": "a", "pass": True, "evidence": "x"}])}
    r = run("from vkit import agent; agent.judge('t', {'a': 'x'}, files=['shot.png', 'notes.md'])", cwd=tmp_path, env=env)
    assert f"VERIFIER_SHOWN={tmp_path / 'shot.png'}" in r.stdout and "notes.md" not in r.stdout.split("VERIFIER_COST")[0].replace("SHOWN", "")


def test_which_prints_the_claude_command(tmp_path):
    r = run("import runpy, sys; sys.argv = ['agent', '--which']; runpy.run_module('vkit.agent', run_name='__main__')",
            env={"VERIFIER_CLAUDE_CMD": "my-claude"})
    assert r.returncode == 0 and r.stdout.strip() == "my-claude"


# ---- write guard and shared fixtures
def test_guard_notices_added_changed_and_removed_files(tmp_path):
    data = tmp_path / "data"
    data.mkdir(); (data / "a.txt").write_text("a"); (data / "b.txt").write_text("b")
    r = run("""from vkit import guard; import sys, pathlib
        d = pathlib.Path(sys.argv[1])
        with guard.untouched([d]):
            (d / 'copy.txt').write_text('fine to read') if False else None
        print('untouched ok')
        try:
            with guard.untouched([d]):
                (d / 'a.txt').write_text('changed!'); (d / 'b.txt').unlink(); (d / 'c.txt').write_text('new')
        except AssertionError as e:
            print(e)""", args=[str(data)])
    assert "untouched ok" in r.stdout
    assert "3 change(s)" in r.stdout and "changed:" in r.stdout and "removed:" in r.stdout and "added:" in r.stdout


def test_photo_fixture_writes_camera_style_exif(tmp_path):
    r = run("""from vkit import fixtures
        from PIL import Image
        from PIL.TiffImagePlugin import ImageFileDirectory_v2
        import io
        p = fixtures.photo('a.jpg', exif={'Model': 'Test Cam', 'ExposureTime': (1, 2000), 'ISOSpeedRatings': 1600})
        q = fixtures.photo('b.jpg', seed=1)
        im = Image.open(p); ex = im.getexif(); sub = ex.get_ifd(0x8769)
        print(ex[0x0110], float(sub[0x829A]), sub[0x8827], im.size)
        import struct
        t = im.info['exif'][6:]; bo = '<' if t[:2] == b'II' else '>'
        def entries(off):
            n = struct.unpack(bo + 'H', t[off:off + 2])[0]
            return {struct.unpack(bo + 'H', t[off + 2 + 12 * i:off + 4 + 12 * i])[0]:
                    (struct.unpack(bo + 'H', t[off + 4 + 12 * i:off + 6 + 12 * i])[0], struct.unpack(bo + 'I', t[off + 10 + 12 * i:off + 14 + 12 * i])[0])
                    for i in range(n)}
        ifd0 = entries(struct.unpack(bo + 'I', t[4:8])[0]); sub_raw = entries(ifd0[0x8769][1])
        print('types', sub_raw[0x829A][0], sub_raw[0x829D][0])
        print('different', open('a.jpg', 'rb').read() != open('b.jpg', 'rb').read())""", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert "Test Cam 0.0005 1600 (320, 240)" in r.stdout
    assert "types 5 5" in r.stdout                        # RATIONAL, as cameras write them
    assert "different True" in r.stdout


def test_fake_server_answers_routes_and_records_requests():
    r = run("""from vkit import fixtures; import urllib.request, json
        routes = {'/a': {'x': 1}, '/b': (201, 'made'), '/c': lambda m, p, b: (200, {'echo': b})}
        with fixtures.fake_server(routes) as s:
            print(json.loads(urllib.request.urlopen(s.url + '/a?q=1').read()))
            r = urllib.request.urlopen(urllib.request.Request(s.url + '/c', data=b'hi', method='POST')); print(json.loads(r.read()))
            print(urllib.request.urlopen(s.url + '/b').status)
            try: urllib.request.urlopen(s.url + '/nope')
            except Exception as e: print('missing', e.code)
            print(s.requests)""")
    assert "{'x': 1}" in r.stdout and "{'echo': 'hi'}" in r.stdout and "201" in r.stdout and "missing 404" in r.stdout
    assert "('POST', '/c', 'hi')" in r.stdout


def test_fake_claude_and_git_repo_fixtures(tmp_path):
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    r = run("""from vkit import fixtures, agent; import os, subprocess
        fake = fixtures.fake_claude('fk', items=[{'id': 'a', 'pass': True, 'evidence': 'seen'}], cost=0.02)
        os.environ.update(fake.env)
        agent.judge('Look.', {'a': 'A holds'}, files=['x.md'])
        calls = fake.calls(); print('calls', len(calls), calls[0]['argv'][calls[0]['argv'].index('--model') + 1])
        repo = fixtures.git_repo({'m.py': 'X = 1'})
        print('log', subprocess.run(['git', 'log', '--oneline'], cwd=repo, capture_output=True, text=True).stdout.strip()[-4:])""", cwd=tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "VERIFIER_COST_USD=0.02" in r.stdout and "calls 1 haiku" in r.stdout and "log base" in r.stdout


def test_qt_env_points_offscreen_qt_at_real_fonts():
    r = run("import vkit, os, pathlib; e = vkit.qt_env(); print(e['QT_QPA_PLATFORM'], os.environ['QT_QPA_PLATFORM'], "
            "pathlib.Path(e.get('QT_QPA_FONTDIR', '/nonexistent')).is_dir())")
    assert r.stdout.split() == ["offscreen", "offscreen", "True"]


def test_project_root_is_found_from_a_subfolder(tmp_path):
    (tmp_path / "_verify").mkdir(); (tmp_path / "_verify" / "verifier.json").write_text("{}")
    (tmp_path / "deep" / "er").mkdir(parents=True)
    r = run("import vkit; print(vkit.project_root())", cwd=tmp_path / "deep" / "er")
    assert Path(r.stdout.strip()) == tmp_path.resolve()
