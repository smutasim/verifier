"""The board's newer features in a real browser, on a made-up project: known issues, history and flaky
marks, per-case results with failed-case re-runs, slow tests, screenshots, baselines, cached AI
verdicts, spend total, manifest problems and a missing project."""
import json
import pytest
from vkit import ui
import kitenv
from kitenv import PY

PNG = ("from PIL import Image; import pathlib; pathlib.Path('_verify/.shots').mkdir(parents=True, exist_ok=True); "
       "Image.new('RGB', (60, 40), (200, 40, 40)).save('_verify/.shots/look.png'); print('saved a picture')")
FILES = {
    "kn.py": "print('still off by one'); raise SystemExit(1)\n",
    "kp.py": "print('fine now')\n",
    "t_cases.py": "import os\ndef test_a(): pass\ndef test_b(): assert os.path.exists('fixed'), 'b is broken'\ndef test_c(): assert False, 'c is broken'\n",
    "shot.py": PNG + "\n",
    "slow.py": "print('slow but done')\n",
    "flaky.py": "import pathlib; p = pathlib.Path('count'); n = int(p.read_text()) if p.exists() else 0; p.write_text(str(n + 1)); raise SystemExit(n % 2)\n",
    "cached.py": "print('VERIFIER_COST_USD=0.04'); print('VERIFIER_CACHED=1'); print('Not re-run: unchanged')\n",
    "value.txt": "41",
    "_verify/probe.py": "import json; print(json.dumps({'v': int(open('value.txt').read())}))\n",
}
TESTS = [
    {"id": "kn", "group": "bugs", "title": "Known bug", "file": "kn.py", "run": f'"{PY}" kn.py', "known_issue": "off by one in totals"},
    {"id": "kp", "group": "bugs", "title": "Fixed bug", "file": "kp.py", "run": f'"{PY}" kp.py', "known_issue": "was broken"},
    {"id": "cs", "group": "cases", "title": "Pytest cases", "file": "t_cases.py", "run": [PY, "-m", "vkit.pt", "t_cases.py"]},
    {"id": "sh", "group": "pictures", "title": "Takes a screenshot", "file": "shot.py", "run": f'"{PY}" shot.py'},
    {"id": "sl", "group": "pictures", "title": "Slow one", "file": "slow.py", "run": f'"{PY}" slow.py', "slow": True, "est_seconds": 300},
    {"id": "fl", "group": "cases", "title": "Flaky one", "file": "flaky.py", "run": f'"{PY}" flaky.py'},
    {"id": "rg", "group": "cases", "type": "regression", "title": "Value unchanged", "file": "_verify/probe.py",
     "run": [PY, "-m", "vkit.regress", "_verify/probe.py"]},
    {"id": "ai", "group": "ai", "type": "agentic", "title": "AI verdict", "file": "cached.py", "run": f'"{PY}" cached.py', "est_cost_usd": 0.05},
]


@pytest.fixture(scope="module")
def board():
    root, home = kitenv.project(TESTS, FILES, name="features")
    assert kitenv.cli(home, "add", str(root)).returncode == 0
    reg = json.loads((home / "projects.json").read_text())
    reg["vanished"] = str(root.parent / "this-folder-was-deleted")
    (home / "projects.json").write_text(json.dumps(reg))
    port = ui.free_port()
    with ui.server([PY, "-B", str(kitenv.APP / "server.py"), "--port", str(port)], f"http://127.0.0.1:{port}/",
                   env=kitenv.env(home)):
        yield f"http://127.0.0.1:{port}/#features", root


@pytest.fixture(scope="module")
def page(board):
    with ui.page(board[0]) as p:
        p.on("dialog", lambda d: d.accept())
        p.wait_for_selector(".row")
        yield p
        ui.no_errors(p)


def row(page, tid):
    return page.locator(f".row:has(.id:text-is('{tid}'))")


def wait_pill(page, tid, text, timeout=60000):
    page.wait_for_function("([t, s]) => [...document.querySelectorAll('.row')].some(r => r.querySelector('.id') && "
                           "r.querySelector('.id').textContent.startsWith(t) && r.querySelector('.pill').textContent.includes(s))",
                           arg=[tid, text], timeout=timeout)


def open_tab(page, tid, name):
    if not row(page, tid).locator(".detail").count():
        row(page, tid).locator(".rh").click()
    row(page, tid).locator(f".tabs button:text-is('{name}')").click()


def test_slow_and_agentic_tests_are_left_out_of_run_all_until_ticked(page):
    assert page.inner_text("#runall") == "Run all (6)"
    assert page.locator("#slowbox").is_visible() and "5 min" in page.inner_text("#slowinfo")
    page.check("#incslow")
    assert page.inner_text("#runall") == "Run all (7)"
    page.uncheck("#incslow")
    assert "slow" in row(page, "sl").inner_text()


def test_run_all_then_known_issues_show_amber_and_a_fixed_one_is_loud(page):
    page.click("#runall")
    for tid, s in (("kn", "known issue"), ("kp", "pass"), ("cs", "fail"), ("sh", "pass"), ("rg", "skip")):
        wait_pill(page, tid, s)
    assert "not run" in row(page, "sl").locator(".pill").inner_text()
    chips = page.inner_text("#flt")
    assert "Known issue" in chips
    assert "known issue passes now" in row(page, "kp").inner_text()
    open_tab(page, "kp", "Summary")
    assert "passes now" in row(page, "kp").inner_text()
    open_tab(page, "kn", "Summary")
    assert "off by one in totals" in row(page, "kn").inner_text()
    page.locator("#flt button", has_text="Known issue").click()
    assert page.locator(".row").count() == 1
    page.locator("#flt button", has_text="All").click()


def test_failed_cases_are_listed_and_can_be_rerun_alone(page, board):
    open_tab(page, "cs", "Output")
    text = row(page, "cs").inner_text()
    assert "2 of 3 cases failed" in text and "test_b" in text and "test_c" in text
    (board[1] / "fixed").write_text("")
    row(page, "cs").locator("button", has_text="Re-run only the 2 failed cases").click()
    page.wait_for_function("document.body.innerText.includes('Only the 2 failed cases')", timeout=60000)
    text = row(page, "cs").inner_text()
    assert "1 of 3 cases failed" in text and "test_c" in text and "test_b" not in text.split("cases failed")[1].split("Re-run")[0]


def test_screenshots_tab_shows_the_picture(page):
    open_tab(page, "sh", "Screenshots")
    img = row(page, "sh").locator(".shots img").first
    img.wait_for()
    page.wait_for_function("img => img.complete && img.naturalWidth === 60", arg=img.element_handle())


def test_a_test_that_passes_and_fails_on_the_same_code_is_marked_flaky(page):
    for want in ("fail", "pass"):
        row(page, "fl").locator("button:text-is('Run')").click()
        page.wait_for_timeout(300)
        wait_pill(page, "fl", want)
    assert "flaky?" in row(page, "fl").inner_text()
    assert row(page, "fl").locator(".hist i").count() >= 2


def test_save_baseline_then_regression_compares_with_it(page, board):
    open_tab(page, "rg", "Output")
    row(page, "rg").locator("button", has_text="Save baseline").click()      # the dialog is accepted
    page.wait_for_function("document.body.innerText.includes('saved baseline _verify/baseline/probe.json')", timeout=60000)
    assert (board[1] / "_verify" / "baseline" / "probe.json").exists()
    (board[1] / "value.txt").write_text("42")
    row(page, "rg").locator("button:text-is('Run')").click()
    wait_pill(page, "rg", "fail")
    open_tab(page, "rg", "Output")
    assert "commit 41 -> now 42" in row(page, "rg").inner_text()
    assert row(page, "rg").locator("button", has_text="Accept as new baseline").count() == 1


def test_cached_ai_verdict_offers_a_forced_run_and_spend_is_totalled(page):
    row(page, "ai").locator("button:text-is('Run')").click()                 # cost confirmation is accepted
    wait_pill(page, "ai", "pass")
    open_tab(page, "ai", "Output")
    assert "nothing was spent" in row(page, "ai").inner_text()
    assert row(page, "ai").locator("button", has_text="Run again anyway").count() == 1
    assert "AI spend so far: $0.04" in page.inner_text("#spend")


def test_manifest_problems_and_missing_projects_are_explained(page, board):
    m = json.loads((board[1] / "_verify" / "verifier.json").read_text())
    m["tests"].append({"id": "broken", "file": "nope.py", "run": "x"})
    (board[1] / "_verify" / "verifier.json").write_text(json.dumps(m))
    page.wait_for_function("document.body.innerText.includes('nope.py does not exist')", timeout=15000)
    assert "verifier.json has problems" in page.inner_text("#problems")
    m["tests"].pop()
    (board[1] / "_verify" / "verifier.json").write_text(json.dumps(m))
    assert "vanished (folder missing)" in page.locator("#proj").inner_text()
    page.select_option("#proj", "vanished")
    page.wait_for_function("document.body.innerText.includes('gone or moved')")
    page.select_option("#proj", "features")
    page.wait_for_selector(".row")


def test_rows_and_groups_work_from_the_keyboard_and_keep_focus(page, board):
    page.goto("about:blank")
    page.goto(board[0])
    page.wait_for_selector(".row")
    title = page.locator("[data-k='t:kn']")
    title.focus()
    page.keyboard.press("Enter")
    row(page, "kn").locator(".detail").wait_for()
    assert page.evaluate("document.activeElement.dataset.k") == "t:kn"
    assert title.get_attribute("aria-expanded") == "true"
    page.keyboard.press("Enter")
    assert row(page, "kn").locator(".detail").count() == 0
    group = page.locator("[data-k='g:area:bugs']")
    group.focus()
    page.keyboard.press("Enter")
    assert page.locator("[data-k='t:kn']").count() == 0
    page.keyboard.press("Enter")
    page.locator("[data-k='t:kn']").wait_for()
    assert page.locator("h2", has_text="AI").count() == 1       # not "Ai"


def test_a_board_opened_before_setup_picks_up_the_first_project():
    root, home = kitenv.project(TESTS[:1], FILES, name="late")
    port = ui.free_port()
    with ui.server([PY, "-B", str(kitenv.APP / "server.py"), "--port", str(port)], f"http://127.0.0.1:{port}/",
                   env=kitenv.env(home)), ui.page(f"http://127.0.0.1:{port}/") as p:
        p.get_by_text("No projects yet").wait_for()
        assert kitenv.cli(home, "add", str(root)).returncode == 0
        p.wait_for_selector(".row", timeout=15000)
        assert p.locator("#proj").input_value() == "late"
        ui.no_errors(p)
