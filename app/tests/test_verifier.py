"""Tests for Verifier itself. Standard library only: python -m unittest discover -s app/tests"""
import contextlib, io, json, os, socket, subprocess, sys, tempfile, threading, time, unittest, urllib.request, urllib.error
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the app folder
import server as ts

PY = f'"{sys.executable}"'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old_env = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.old_env)))
        os.environ["VERIFIER_HOME"] = str(Path(self.tmp.name) / "home")
        os.environ["VERIFIER_PY"] = sys.executable          # stands in for the shared environment
        for k in ("VERIFIER_ROOT", "VERIFIER_ENV", "VERIFIER_SNAPSHOT", "VERIFIER_FORCE"):
            os.environ.pop(k, None)
        self.root = Path(self.tmp.name) / "proj"
        (self.root / "_verify").mkdir(parents=True)
        self.tests = [
            {"id": "ok", "group": "a", "file": "ok.py", "run": f'{PY} ok.py'},
            {"id": "bad", "group": "a", "file": "bad.py", "run": f'{PY} bad.py'},
            {"id": "slow", "group": "b", "file": "ok.py", "run": f'{PY} -c "import time;time.sleep(5)"', "timeout": 1},
            {"id": "esc", "group": "b", "file": "ok.py", "run": "echo"},
        ]
        (self.root / "ok.py").write_text("print('fine')")
        (self.root / "bad.py").write_text("raise SystemExit(3)")
        self.save()
        (Path(self.tmp.name) / "outside.txt").write_text("secret")
        ts.reg_path().write_text(json.dumps({"proj": str(self.root)}))
        ts.PROC.update(p=None, cancel=False)

    def save(self, **top):
        (self.root / "_verify" / "verifier.json").write_text(json.dumps({"name": "proj", "tests": self.tests, **top}))

    def add(self, test, files=None, **top):
        for k, v in (files or {}).items():
            (self.root / k).parent.mkdir(parents=True, exist_ok=True)
            (self.root / k).write_text(v)
        self.tests.append(test)
        self.save(**top)

    def res(self, tid):
        return ts.load_results(self.root)[tid]


class RunTests(Base):
    def test_statuses(self):
        for tid in ("ok", "bad", "slow"):
            ts.run_test("proj", tid)
        self.assertEqual(self.res("ok")["status"], "pass")
        self.assertEqual(self.res("bad")["status"], "fail")
        self.assertEqual(self.res("bad")["code"], 3)
        self.assertEqual(self.res("slow")["status"], "error")   # harness problem stays distinct from fail
        self.assertIn("timeout", self.res("slow")["out"])

    def test_cancel_kills_running_test_and_keeps_old_result(self):
        ts.run_test("proj", "ok")
        before = self.res("ok")
        self.tests[0]["run"] = f'{PY} -c "import time;time.sleep(30)"'
        self.save()
        t = threading.Thread(target=ts.run_test, args=("proj", "ok"))
        t.start()
        for _ in range(50):
            if ts.PROC["p"]:
                break
            time.sleep(0.1)
        ts.PROC["cancel"] = True
        ts.kill_tree(ts.PROC["p"])
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(self.res("ok"), before)
        ts.PROC["cancel"] = False

    def test_agentic_cost_is_captured_and_added_to_the_spend_total(self):
        self.add({"id": "ai", "group": "a", "type": "agentic", "file": "cost.py", "run": f'{PY} cost.py'},
                 {"cost.py": "print('VERIFIER_COST_USD=0.25'); print('VERIFIER_COST_USD=0.10')"})
        ts.run_test("proj", "ai")
        ts.run_test("proj", "ai")
        self.assertEqual(self.res("ai")["cost"], 0.35)
        self.assertAlmostEqual(ts.load_results(self.root)["_meta"]["spent"], 0.70)
        ts.run_test("proj", "ok")
        self.assertNotIn("cost", self.res("ok"))

    def test_exit_77_is_skip_and_py_placeholder_and_kit_import_work(self):
        self.add({"id": "sk", "group": "a", "file": "skip.py", "run": "{py} skip.py"}, {"skip.py": "import vkit; vkit.skip('tool missing')"})
        ts.run_test("proj", "sk")
        r = self.res("sk")
        self.assertEqual(r["status"], "skip", r["out"])
        self.assertIn("tool missing", r["out"])

    def test_missing_shared_environment_is_an_error_that_says_how_to_fix_it(self):
        os.environ.pop("VERIFIER_PY")
        os.environ["VERIFIER_ENV"] = str(Path(self.tmp.name) / "no-env")
        self.add({"id": "sk", "group": "a", "file": "ok.py", "run": "{py} ok.py"})
        ts.run_test("proj", "sk")
        self.assertEqual(self.res("sk")["status"], "error")
        self.assertIn("server.py env", self.res("sk")["out"])

    def test_list_run_venv_root_cwd_and_env_placeholders(self):
        (self.root / "sub dir").mkdir()
        (self.root / "sub dir" / "show.py").write_text(
            "import os, sys, pathlib; print(pathlib.Path.cwd().name, os.environ['GREETING'], os.environ['WHERE'] == os.environ['VERIFIER_ROOT'], "
            "'arg=' + sys.argv[1])")
        self.add({"id": "lst", "group": "a", "file": "sub dir/show.py", "cwd": "sub dir",
                  "run": ["{venv}", "show.py", "{root}"], "env": {"WHERE": "{root}"}}, venv=sys.executable, env={"GREETING": "hi there"})
        ts.run_test("proj", "lst")
        r = self.res("lst")
        self.assertEqual(r["status"], "pass", r["out"])
        self.assertIn("sub dir hi there True arg=" + str(self.root), r["out"])     # a path with spaces passes intact

    def test_venv_folders_are_found_on_every_platform(self):
        for rel in ("w/Scripts/python.exe", "u/bin/python"):
            (self.root / rel).parent.mkdir(parents=True)
            (self.root / rel).write_text("")
            self.assertEqual(ts.venv_python(self.root, {"venv": rel.split("/")[0]}), str(self.root / rel))
        self.assertIsNone(ts.venv_python(self.root, {"venv": "nothing"}))

    def test_venv_placeholder_without_a_venv_is_an_error(self):
        self.add({"id": "v", "group": "a", "file": "ok.py", "run": "{venv} ok.py"}, venv="nowhere")
        ts.run_test("proj", "v")
        self.assertEqual(self.res("v")["status"], "error")
        self.assertIn("venv", self.res("v")["out"])

    def test_history_keeps_the_last_runs_with_source_hash(self):
        for _ in range(ts.HISTORY + 3):
            ts.run_test("proj", "ok")
        hist = self.res("ok")["hist"]
        self.assertEqual(len(hist), ts.HISTORY)
        self.assertTrue(all(h["s"] == "pass" and h["src"] == ts.src_hash(self.root, "ok.py") for h in hist))

    def test_per_case_results_and_rerunning_only_the_failed_cases(self):
        runner = ("import json, os, sys\n"
                  "sel = json.loads(os.environ.get('VERIFIER_PT_SELECT') or 'null')\n"
                  "cases = sel or ['t.py::a', 't.py::b', 't.py::c']\n"
                  "fixed = os.path.exists('fixed')\n"
                  "failed = [c for c in cases if c in ('t.py::b', 't.py::c') and not (fixed and c == 't.py::b')]\n"
                  "json.dump({'passed': [c for c in cases if c not in failed], 'failed': failed, 'skipped': []}, open(os.environ['VERIFIER_CASES'], 'w'))\n"
                  "print('ran', cases); sys.exit(1 if failed else 0)\n")
        self.add({"id": "cs", "group": "a", "file": "r.py", "run": f"{PY} r.py"}, {"r.py": runner})
        ts.run_test("proj", "cs")
        c = self.res("cs")["cases"]
        self.assertEqual((c["total"], c["passed"], c["failed"]), (3, 1, 2))
        self.assertEqual(c["failed_ids"], ["t.py::b", "t.py::c"])
        (self.root / "fixed").write_text("")
        ts.run_test("proj", "cs", {"cases": True})
        r = self.res("cs")
        self.assertIn("ran ['t.py::b', 't.py::c']", r["out"])            # only the failed cases were run
        self.assertEqual(r["partial"], 2)
        self.assertEqual((r["cases"]["total"], r["cases"]["passed"], r["cases"]["failed_ids"]), (3, 2, ["t.py::c"]))
        self.assertEqual(r["status"], "fail")

    def test_a_rerun_never_calls_a_case_fixed_unless_it_ran_and_passed(self):
        old = {"total": 4, "passed": 1, "failed": 3, "skipped": 0, "failed_ids": ["a", "b", "c"]}
        both = lambda cases, code: ts.merge_rerun(old, ["a", "b", "c"], cases, code)[:2]
        c, s = both({"passed": ["a", "b", "c"]}, 0)
        self.assertEqual((s, c["passed"], c["failed"]), ("pass", 4, 0))
        c, s = both({"passed": ["a", "b"]}, 0)                      # c was renamed or removed
        self.assertEqual((s, c["failed_ids"]), ("fail", ["c"]))
        c, s = both({}, 4)                                          # nothing could be selected
        self.assertEqual((s, c["failed"], c["passed"]), ("fail", 3, 1))
        c, s = both({"passed": ["a", "b"], "skipped": ["c"]}, 0)
        self.assertEqual((s, c["passed"], c["skipped"]), ("pass", 3, 1))
        self.assertEqual(both({"passed": ["a", "b", "c"]}, 1)[1], "fail")     # the run itself failed
        c, s = both({"passed": ["a", "b", "c"], "failed": ["c"]}, 1)          # passed, then its teardown failed
        self.assertEqual((s, c["failed_ids"]), ("fail", ["c"]))

    def test_a_rerun_falls_back_to_the_whole_test_when_failures_cannot_be_selected(self):
        self.add({"id": "cs", "group": "a", "file": "r.py", "run": f"{PY} r.py"},
                 {"r.py": "import json, os; print('select', os.environ.get('VERIFIER_PT_SELECT'))\n"
                          "json.dump({'passed': [], 'failed': ['t.py (could not be collected)'], 'skipped': []}, open(os.environ['VERIFIER_CASES'], 'w'))\n"
                          "raise SystemExit(2)"})
        ts.run_test("proj", "cs")
        ts.run_test("proj", "cs", {"cases": True})
        self.assertIn("select None", self.res("cs")["out"])
        self.assertEqual(self.res("cs")["status"], "fail")

    def test_a_process_left_behind_does_not_block_the_board(self):
        self.add({"id": "bg", "group": "a", "file": "bg.py", "run": f"{PY} bg.py", "timeout": 5},
                 {"bg.py": "import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)'], cwd=sys.prefix)\nprint('done')"})
        t0 = time.time()
        ts.run_test("proj", "bg")
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(self.res("bg")["status"], "pass")
        self.assertIn("done", self.res("bg")["out"])

    def test_a_timeout_also_ends_the_app_server_a_test_started(self):
        self.add({"id": "srv", "group": "a", "file": "srv.py", "run": f"{PY} srv.py", "timeout": 10},
                 # not "python -m http.server": it looks up the host name first, which can outlast the timeout on a Mac
                 {"app.py": "import http.server, socketserver, sys\n"
                            "socketserver.TCPServer(('127.0.0.1', int(sys.argv[1])), http.server.SimpleHTTPRequestHandler).serve_forever()\n",
                  "srv.py": "import sys, time, pathlib\nfrom vkit import ui\nport = ui.free_port()\n"
                            "with ui.server([sys.executable, 'app.py', str(port)], f'http://127.0.0.1:{port}/'):\n"
                            "    pathlib.Path('port').write_text(str(port)); time.sleep(60)"})
        ts.run_test("proj", "srv")
        self.assertEqual(self.res("srv")["status"], "error")
        port = int((self.root / "port").read_text())
        time.sleep(0.5)
        with socket.socket() as s:
            self.assertNotEqual(s.connect_ex(("127.0.0.1", port)), 0, "the server outlived its test")

    def test_a_test_that_could_not_judge_is_an_error_not_a_failure(self):
        self.add({"id": "e", "group": "a", "file": "e.py", "run": f"{PY} e.py"}, {"e.py": "print('VERIFIER_ERROR=1'); raise SystemExit(1)"})
        ts.run_test("proj", "e")
        self.assertEqual(self.res("e")["status"], "error")

    def test_stop_then_run_does_not_queue_a_test_twice(self):
        runs = []
        gate = threading.Event()
        with contextlib.ExitStack() as cx:
            cx.enter_context(mock.patch.object(ts, "run_test", lambda n, t, o: (runs.append(t), gate.wait(10))))
            cx.enter_context(mock.patch.object(ts, "PORT", 1))
            h = ts.Handler.__new__(ts.Handler)
            h.headers = {"Host": "127.0.0.1:1", "X-Verifier-Token": ts.TOKEN}
            h.send = lambda *a: None

            def post(path, tid):
                body = json.dumps({"p": "proj", "ids": [tid]}).encode()
                h.path, h.rfile = path, io.BytesIO(body)
                h.headers["Content-Length"] = str(len(body))
                h.do_POST()
            threading.Thread(target=ts.worker, daemon=True).start()
            post("/api/run", "ok")
            while not runs:
                time.sleep(0.01)
            post("/api/run", "bad")
            post("/api/cancel", "bad")
            post("/api/run", "bad")
            gate.set()
            end = time.time() + 5
            while (ts.BUSY["running"] or ts.BUSY["queued"] or ts.JOBS.qsize()) and time.time() < end:
                time.sleep(0.02)
        self.assertEqual(runs, ["ok", "bad"])

    def test_junit_reports_are_read(self):
        xml = ('<testsuite><testcase classname="m" name="a"/><testcase classname="m" name="b"><failure/></testcase>'
               '<testcase classname="m" name="c"><skipped/></testcase></testsuite>')
        self.add({"id": "ju", "group": "a", "file": "j.py", "run": f"{PY} j.py", "junit": "report.xml"},
                 {"j.py": f"open('report.xml', 'w').write({xml!r}); raise SystemExit(1)"})
        ts.run_test("proj", "ju")
        c = self.res("ju")["cases"]
        self.assertEqual((c["total"], c["failed"], c["skipped"], c["failed_ids"]), (3, 1, 1, ["m::b"]))
        self.assertNotIn("rerun", c)                         # JUnit ids cannot be selected again

    def test_screenshots_made_or_shown_by_a_test_are_recorded(self):
        (self.root / "_verify" / ".shots").mkdir()
        (self.root / "_verify" / ".shots" / "old.png").write_bytes(b"x")
        (self.root / "pic.png").write_bytes(b"x")
        self.add({"id": "sh", "group": "a", "file": "s.py", "run": f"{PY} s.py"},
                 {"s.py": "import pathlib; pathlib.Path('_verify/.shots/new.png').write_bytes(b'png'); "
                          "print('VERIFIER_SHOWN=pic.png'); print('VERIFIER_SHOWN=../outside.txt')"})
        ts.run_test("proj", "sh")
        self.assertEqual(self.res("sh")["shots"], ["pic.png", "_verify/.shots/new.png"])

    def test_a_file_written_concurrently_is_never_lost(self):
        def hammer(tid):
            for _ in range(5):
                ts.run_test("proj", tid)
        threads = [threading.Thread(target=hammer, args=(t,)) for t in ("ok", "bad")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        res = ts.load_results(self.root)
        self.assertEqual(res["ok"]["status"], "pass")
        self.assertEqual(res["bad"]["status"], "fail")

    def test_source_hash_changes_with_file(self):
        a = ts.src_hash(self.root, "ok.py")
        (self.root / "ok.py").write_text("print('changed')")
        self.assertNotEqual(a, ts.src_hash(self.root, "ok.py"))

    def test_line_endings_do_not_make_a_summary_stale(self):
        import hashlib
        f = self.root / "s.py"
        f.write_bytes(b"a\nb\n")
        t = {"summary": "s", "file": "s.py", "summary_of": ts.src_hash(self.root, "s.py")}
        f.write_bytes(b"a\r\nb\r\n")                               # the same file checked out on Windows
        self.assertFalse(ts.summary_is_stale(self.root, t))
        t["summary_of"] = hashlib.sha1(b"a\r\nb\r\n").hexdigest()[:10]     # stamped by an older version
        self.assertFalse(ts.summary_is_stale(self.root, t))
        f.write_bytes(b"a\r\nc\r\n")
        self.assertTrue(ts.summary_is_stale(self.root, t))

    def test_tests_see_vkit_but_not_the_kits_own_modules(self):
        """A project with its own `server` package must never import Verifier's server.py instead."""
        first = ts.test_env()["PYTHONPATH"].split(os.pathsep)[0]
        self.assertTrue((Path(first) / "vkit" / "__init__.py").exists())
        self.assertEqual(sorted(p.name for p in Path(first).iterdir() if p.name != "__pycache__"), ["vkit"])

    def test_registry_is_outside_repo(self):
        self.assertFalse(str(ts.reg_path()).startswith(str(ts.HERE)))


class ManifestTests(Base):
    def test_a_good_manifest_has_no_errors(self):
        self.tests[3]["file"] = "ok.py"
        errors, _ = ts.check_manifest(self.root)
        self.assertEqual(errors, [])

    def test_mistakes_are_reported_plainly(self):
        self.tests += [{"id": "ok", "run": "x", "file": "ok.py"}, {"id": "bad id", "run": "", "file": "../outside.txt"},
                       {"id": "t", "type": "unit", "run": "x", "file": "nope.py", "timout": 5, "timeout": -1},
                       {"id": "v", "run": "{venv} x", "file": "ok.py", "known_issue": ""}]
        self.save()
        errors, warnings = ts.check_manifest(self.root)
        text = "\n".join(errors)
        for want in ("id used twice", "\"id\" must be", "\"run\" must be", "outside the project", "\"type\" must be",
                     "nope.py does not exist", "\"timeout\" must be", "uses {venv}", "known_issue"):
            self.assertIn(want, text)
        self.assertTrue(any("timout" in w for w in warnings))        # typos in keys are caught

    def test_any_malformed_manifest_is_reported_not_a_crash(self):
        for m in ([1], 3, None, {"tests": 4}, {"name": 1, "venv": 4, "tests": [None, 5, {}]},
                  {"name": "x", "env": [], "tests": [{"id": ["q"], "file": 5, "run": {}, "cwd": 3, "type": [], "env": 1, "timeout": "x"}]}):
            (self.root / "_verify" / "verifier.json").write_text(json.dumps(m))
            self.assertTrue(ts.check_manifest(self.root)[0], m)

    def test_bad_input_gets_a_message_not_a_traceback(self):
        spec = Path(self.tmp.name) / "spec.json"
        spec.write_text("{oops")
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        for argv in (["define", "proj", str(spec)], ["define", "proj", str(spec) + ".none"], ["add", str(empty)],
                     ["define", str(empty), str(spec)], ["run", str(empty)], ["snapshot", str(empty)]):
            with self.assertRaises(SystemExit) as e, contextlib.redirect_stdout(io.StringIO()):
                ts.main(argv)
            self.assertIsInstance(e.exception.code, str, argv)
        spec.write_text('[5]')
        with self.assertRaises(SystemExit):
            ts.main(["define", "proj", str(spec)])
        spec.write_bytes(b"\xef\xbb\xbf" + json.dumps([{"id": "bom", "file": "ok.py", "run": "echo", "title": "Größe"}]).encode())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ts.main(["define", "proj", str(spec)]), 0)      # PowerShell writes a BOM
        (self.root / "_verify" / "verifier.json").write_text("{oops")
        for argv in (["init", str(self.root)], ["run", "proj"], ["snapshot", "proj"], ["stamp", "proj"]):
            with contextlib.redirect_stdout(io.StringIO()):
                try:
                    self.assertEqual(ts.main(argv), 1)
                except SystemExit as e:
                    self.assertIsInstance(e.code, str)

    def test_renaming_a_project_replaces_its_old_entry(self):
        with contextlib.redirect_stdout(io.StringIO()):
            ts.main(["init", str(self.root), "--name", "renamed"])
        self.assertEqual(list(ts.registry()), ["renamed"])

    def test_run_exits_1_on_failure_and_0_when_only_known_issues_fail(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ts.main(["run", "proj", "--only", "ok"]), 0)
            self.assertEqual(ts.main(["run", "proj", "--only", "ok,bad"]), 1)
            self.assertEqual(ts.main(["run-all"]), 1)
            self.tests = [self.tests[0], {**self.tests[1], "known_issue": "reported"}]
            self.save()
            self.assertEqual(ts.main(["run", "proj"]), 0)
            self.assertEqual(ts.main(["run-all"]), 0)

    def test_run_holds_ai_tests_past_the_spend_cap(self):
        self.add({"id": "ai", "group": "a", "type": "agentic", "file": "ok.py", "run": f"{PY} ok.py", "est_cost_usd": 0.5})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ts.main(["run", "proj", "--only", "ai", "--max-usd", "0.4"])
        self.assertIn("held", out.getvalue())
        self.assertNotIn("ai", ts.load_results(self.root))

    def test_define_merges_by_id_stamps_summaries_and_refuses_bad_specs(self):
        spec = Path(self.tmp.name) / "spec.json"
        spec.write_text(json.dumps([{"id": "ok", "group": "z", "title": "Changed", "summary": "s", "file": "ok.py", "run": "x"},
                                    {"id": "new", "group": "z", "summary": "s", "file": "bad.py", "run": "y"}]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ts.main(["define", str(self.root), str(spec), "--remove", "esc"]), 0)
        m = ts.manifest(self.root)
        self.assertEqual([t["id"] for t in m["tests"]], ["ok", "bad", "slow", "new"])
        self.assertEqual(m["tests"][0]["title"], "Changed")
        self.assertEqual(m["tests"][3]["summary_of"], ts.src_hash(self.root, "bad.py"))
        self.assertIn(".results.json", (self.root / "_verify" / ".gitignore").read_text())
        spec.write_text(json.dumps([{"id": "broken", "file": "missing.py", "run": "x"}]))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ts.main(["define", str(self.root), str(spec)]), 1)
        self.assertIn("missing.py", out.getvalue())
        self.assertNotIn("broken", json.dumps(ts.manifest(self.root)))   # nothing saved

    def test_init_registers_and_refuses_a_name_another_project_uses(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ts.main(["init", str(other), "--name", "fresh"]), 0)
        self.assertEqual(ts.registry()["fresh"], str(other.resolve()))
        self.assertEqual(ts.manifest(other), {"name": "fresh", "tests": []})
        third = Path(self.tmp.name) / "third"
        third.mkdir()
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stdout(io.StringIO()):
            ts.main(["init", str(third), "--name", "proj"])
        self.assertIn("already used", str(e.exception))

    def test_init_refuses_the_kit_folder(self):
        with self.assertRaises(SystemExit):
            ts.main(["init", str(ts.HERE.parent)])

    def test_finish_runs_everything_but_agentic_and_fails_on_setup_errors(self):
        self.tests = [self.tests[0], {"id": "big", "group": "a", "file": "ok.py", "run": f"{PY} ok.py", "slow": True},
                      {"id": "ai", "group": "a", "type": "agentic", "file": "ok.py", "run": f"{PY} bad.py", "est_cost_usd": 0.1}]
        self.save()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ts.main(["finish", "proj"]), 0)
        self.assertIn("Ready", out.getvalue())
        res = ts.load_results(self.root)
        self.assertEqual((res["ok"]["status"], res["big"]["status"]), ("pass", "pass"))
        self.assertNotIn("ai", res)
        os.environ.pop("VERIFIER_PY")
        os.environ["VERIFIER_ENV"] = str(Path(self.tmp.name) / "no-env")
        self.add({"id": "broken", "group": "a", "file": "ok.py", "run": "{py} ok.py"})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ts.main(["finish", "proj"]), 1)
        self.assertIn("could not run", out.getvalue())
        self.assertIn("broken", out.getvalue())

    def test_known_issue_is_reported_and_turns_loud_when_it_passes(self):
        self.tests[1]["known_issue"] = "bug 12: off by one"
        self.tests[0]["known_issue"] = "was flaky"
        self.save()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ts.main(["run", "proj", "--only", "ok,bad"])
        text = out.getvalue()
        self.assertIn("known  bad", text)
        self.assertIn("bug 12: off by one", text)
        self.assertIn("KNOWN ISSUE NOW PASSES", text)

    def test_run_all_respects_the_spend_cap_and_skips_missing_projects(self):
        self.tests = [self.tests[0], {"id": "ai1", "group": "a", "type": "agentic", "file": "ok.py", "run": f"{PY} c.py", "est_cost_usd": 0.6},
                      {"id": "ai2", "group": "a", "type": "agentic", "file": "ok.py", "run": f"{PY} c.py", "est_cost_usd": 0.6}]
        self.save()
        (self.root / "c.py").write_text("print('VERIFIER_COST_USD=0.6')")
        reg = ts.registry()
        reg["gone"] = str(Path(self.tmp.name) / "deleted")
        ts.save_registry(reg)
        out_file = Path(self.tmp.name) / "summary.json"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ts.main(["run-all", "--agentic", "--max-usd", "1", "--json", str(out_file)])
        s = json.loads(out_file.read_text())
        self.assertEqual(s["projects"]["gone"], {"missing": True})
        self.assertEqual(s["projects"]["proj"]["counts"], {"pass": 2, "held": 1})
        self.assertIn("spend cap", out.getvalue())

    def test_slow_tests_are_left_out_unless_asked(self):
        self.tests[0]["slow"] = True
        picked = [t["id"] for t in ts.pick_tests(self.tests)]
        self.assertNotIn("ok", picked)
        self.assertIn("ok", [t["id"] for t in ts.pick_tests(self.tests, slow=True)])


class PortTests(Base):
    """Starting the board: never mistake another program for Verifier, never share a port."""
    def start(self, port=None):
        ts.SERVER = None
        threading.Thread(target=ts.serve, args=(port,), daemon=True).start()
        for _ in range(100):
            info = ts.read_json(ts.server_file(), {}) or {}
            if ts.SERVER and info.get("port") and ts.hello(info["port"]):
                self.addCleanup(ts.SERVER.shutdown)
                return info["port"]
            time.sleep(0.05)
        self.fail("board did not start")

    def foreign(self, port=0):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"app": "photo-tool"}')

            def log_message(self, *a):
                pass
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def test_hello_tells_verifier_from_another_program(self):
        self.assertIsNone(ts.hello(self.foreign()))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        self.assertIsNone(ts.hello(free))

    def test_a_port_another_program_holds_is_not_reused(self):
        port = self.foreign()
        ts.write_json(ts.server_file(), {"port": port, "pid": 999999})      # last time Verifier had this port
        self.assertIsNone(ts.bind(port))
        got = self.start()
        self.assertNotEqual(got, port)
        self.assertEqual(ts.hello(got)["app"], "verifier")

    def test_an_explicit_port_that_is_taken_fails_with_a_message(self):
        port = self.foreign()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ts.serve(port), 1)
        self.assertIn("in use by another program", out.getvalue())

    def test_a_second_start_finds_the_running_board(self):
        port = self.start()
        os.environ["VERIFIER_NO_BROWSER"] = "1"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ts.serve(None, open_browser=True), 0)
        self.assertIn(f"already running at http://127.0.0.1:{port}/", out.getvalue())

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_nobody_can_bind_over_the_board_on_windows(self):
        srv = ts.bind(0)
        self.addCleanup(srv.server_close)
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)          # what many dev servers do
        with self.assertRaises(OSError):
            s.bind(("127.0.0.1", srv.server_address[1]))
        s.close()


class HttpTests(Base):
    def setUp(self):
        super().setUp()
        self.srv = ts.bind(0)
        ts.PORT = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def get(self, path, token=True, raw=False):
        req = urllib.request.Request(f"http://127.0.0.1:{ts.PORT}{path}",
                                     headers={"X-Verifier-Token": ts.TOKEN} if token else {})
        try:
            with urllib.request.urlopen(req) as r:
                body = r.read()
                return r.status, body if raw else body.decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_token_required(self):
        self.assertEqual(self.get("/api/projects", token=False)[0], 403)
        self.assertEqual(self.get("/api/projects")[0], 200)
        self.assertEqual(json.loads(self.get("/api/hello", token=False)[1])["app"], "verifier")

    def test_page_carries_token_and_no_external_urls(self):
        code, page = self.get("/", token=False)
        self.assertIn(ts.TOKEN, page)
        self.assertNotIn("http://", page.replace("http://127.0.0.1", ""))
        self.assertNotIn("https://", page)

    def test_source_stays_inside_project(self):
        self.tests[3]["file"] = "../outside.txt"
        self.save()
        self.assertEqual(self.get("/api/source?p=proj&id=ok")[0], 200)
        self.assertEqual(self.get("/api/source?p=proj&id=esc")[0], 404)

    def test_screenshots_are_served_only_from_verify_and_only_with_the_token(self):
        (self.root / "_verify" / ".shots").mkdir()
        (self.root / "_verify" / ".shots" / "a.png").write_bytes(b"\x89PNG fake")
        (self.root / "secret.png").write_bytes(b"no")
        code, body = self.get(f"/api/shot?p=proj&f=_verify/.shots/a.png&t={ts.TOKEN}", token=False, raw=True)
        self.assertEqual((code, body), (200, b"\x89PNG fake"))
        self.assertEqual(self.get("/api/shot?p=proj&f=_verify/.shots/a.png", token=False)[0], 403)
        self.assertEqual(self.get(f"/api/shot?p=proj&f=secret.png&t={ts.TOKEN}", token=False)[0], 404)
        self.assertEqual(self.get(f"/api/shot?p=proj&f=_verify/verifier.json&t={ts.TOKEN}", token=False)[0], 404)

    def test_missing_project_is_flagged_not_an_error_page(self):
        reg = ts.registry()
        reg["gone"] = str(Path(self.tmp.name) / "deleted")
        ts.save_registry(reg)
        projects = {p["name"]: p for p in json.loads(self.get("/api/projects")[1])}
        self.assertTrue(projects["gone"]["missing"])
        self.assertFalse(projects["proj"]["missing"])
        self.assertIn("gone or moved", json.loads(self.get("/api/state?p=gone")[1])["error"])

    def test_state_reports_manifest_problems(self):
        self.tests[3]["file"] = "nope.py"
        self.save()
        st = json.loads(self.get("/api/state?p=proj")[1])
        self.assertTrue(any("nope.py" in e for e in st["problems"]["errors"]))


if __name__ == "__main__":
    unittest.main()
