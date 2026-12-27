"""The board page and server in a real browser, on a made-up project."""
import json, re, subprocess, sys, time, urllib.request
import pytest
from vkit import ui
import kitenv
from kitenv import APP, PY

TESTS = [
    {"id": "ok", "group": "alpha", "type": "assert", "title": "Passing test", "summary": "Always passes.", "file": "ok.py", "run": f'"{PY}" ok.py'},
    {"id": "bad", "group": "alpha", "type": "regression", "title": "Failing test", "summary": "Always fails.", "file": "bad.py", "run": f'"{PY}" bad.py'},
    {"id": "skp", "group": "beta", "type": "external", "title": "Skipped test", "summary": "Needs a tool.", "file": "skp.py", "run": f'"{PY}" skp.py'},
    {"id": "slow", "group": "beta", "type": "assert", "title": "Slow test", "summary": "Takes a while.", "file": "slow.py", "run": f'"{PY}" slow.py', "timeout": 60},
    {"id": "ai", "group": "gamma", "type": "agentic", "title": "AI test", "summary": "Costs money.", "file": "ai.py", "run": f'"{PY}" ai.py', "est_cost_usd": 0.5},
]
FILES = {"ok.py": "print('all good')\n", "bad.py": "print('boom reason')\nraise SystemExit(1)\n",
         "skp.py": "import vkit; vkit.skip('tool missing')\n", "slow.py": "import time; time.sleep(25); print('finished slowly')\n",
         "ai.py": "print('VERIFIER_COST_USD=0.07'); print('judged')\n"}


@pytest.fixture(scope="module")
def board():
    root, home = kitenv.project(TESTS, FILES)
    assert kitenv.cli(home, "add", str(root)).returncode == 0
    assert kitenv.cli(home, "stamp", str(root)).returncode == 0
    port = ui.free_port()
    with ui.server([PY, "-B", str(APP / "server.py"), "--port", str(port)], f"http://127.0.0.1:{port}/", env=kitenv.env(home)):
        yield f"http://127.0.0.1:{port}/", root


@pytest.fixture
def page(board):
    with ui.page(board[0]) as p:
        p.requests = []
        p.on("request", lambda r: p.requests.append(r.url))
        p.reload()
        p.wait_for_selector(".row")
        yield p
        ui.no_errors(p)


def status(page, tid):
    return page.locator(f".row:has(.id:text-is('{tid}')) .pill").first.inner_text()


def wait_status(page, tid, text, timeout=40000):
    page.wait_for_function("([t, s]) => [...document.querySelectorAll('.row')].some(r => r.querySelector('.id') && r.querySelector('.id').textContent.startsWith(t) && r.querySelector('.pill').textContent.includes(s))",
                           arg=[tid, text], timeout=timeout)


def test_first_screen_lists_the_project_and_its_tests(page):
    assert page.locator("#proj option").all_inner_texts() == ["demo"]
    assert page.locator(".row").count() == 5
    assert page.inner_text("#runall") == "Run all (4)"             # the agentic test is left out by default
    assert page.locator("#incbox").is_visible() and not page.locator("#inc").is_checked()
    assert all(s == "not run" or "not run" in s for s in [status(page, t["id"]).replace("○ ", "") for t in TESTS])
    assert all(u.startswith("http://127.0.0.1") for u in page.requests), page.requests
    ui.shot(page, "board-before")


def test_stop_ends_a_running_test_and_keeps_it_unrun(page):
    page.locator(".row:has(.id:text-is('slow')) button:text-is('Run')").click()
    wait_status(page, "slow", "running", 10000)
    assert page.locator("#stop").is_visible()
    page.click("#stop")
    wait_status(page, "slow", "not run", 15000)
    assert not page.locator("#stop").is_visible()


def test_run_all_gives_pass_fail_skip_and_leaves_the_ai_test_alone(page):
    page.click("#runall")
    wait_status(page, "ok", "pass"); wait_status(page, "bad", "fail"); wait_status(page, "skp", "skip"); wait_status(page, "slow", "pass", 60000)
    assert "not run" in status(page, "ai")
    chips = {m.group(1).strip(): int(m.group(2)) for b in page.locator("#flt button").all() for m in [re.match(r"(\D+?)\s*(\d+)$", b.inner_text())]}
    assert chips["Pass"] == 2 and chips["Fail"] == 1 and chips["Skipped"] == 1 and chips["Not run"] == 1
    ui.shot(page, "board-after")


def test_output_source_and_summary_tabs(page):
    row = lambda t: page.locator(f".row:has(.id:text-is('{t}'))")
    row("bad").locator(".rh").click()
    row("bad").locator(".tabs button:text-is('Output')").click()
    out = row("bad").inner_text()
    assert "boom reason" in out and "exit 1" in out
    row("bad").locator(".tabs button:text-is('Source')").click()
    page.wait_for_function("document.querySelector('.detail pre .ln')")
    assert "raise SystemExit(1)" in row("bad").inner_text() and "bad.py" in row("bad").inner_text()
    row("bad").locator(".tabs button:text-is('Summary')").click()
    assert "Always fails." in row("bad").inner_text() and "Command:" in row("bad").inner_text()
    row("skp").locator(".rh").click(); row("skp").locator(".tabs button:text-is('Output')").click()
    assert "tool missing" in row("skp").inner_text()


def test_filter_search_and_grouping(page):
    page.locator("#flt button", has_text="Fail").click()
    assert page.locator(".row").count() == 1 and "Failing test" in page.inner_text("#main")
    page.locator("#flt button", has_text="All").click()
    page.fill("#q", "slow")
    assert page.locator(".row").count() == 1
    page.fill("#q", "")
    heads = lambda: [x.lower() for x in page.locator(".gh h2").all_inner_texts()]
    assert heads() == ["alpha", "beta", "gamma"]
    page.click("#g-type")
    h = [x.lower() for x in heads()]
    assert len(h) == 4 and h.index([x for x in h if "assert" in x or "assertion" in x][0]) < h.index([x for x in h if "agent" in x][0])
    page.click("#g-area")
    page.locator(".gh", has_text="alpha").click()
    assert page.locator(".row").count() == 3                                 # that group folds away
    page.locator(".gh", has_text="alpha").click()


def test_a_new_page_load_still_shows_last_results(page):
    assert "pass" in status(page, "ok") and "fail" in status(page, "bad")


def test_ai_test_asks_before_spending_and_shows_its_cost(page):
    page.once("dialog", lambda d: (setattr(page, "asked", d.message), d.dismiss()))
    page.locator(".row:has(.id:text-is('ai')) button:text-is('Run')").click()
    page.wait_for_timeout(600)
    assert "costs money" in page.asked and "$0.50" in page.asked
    assert "not run" in status(page, "ai")
    page.once("dialog", lambda d: d.accept())
    page.locator(".row:has(.id:text-is('ai')) button:text-is('Run')").click()
    wait_status(page, "ai", "pass")
    assert "$0.07" in page.locator(".row:has(.id:text-is('ai')) .when").inner_text()


def test_including_ai_tests_changes_run_all(page):
    page.check("#inc")
    assert page.inner_text("#runall") == "Run all (5)"
    page.uncheck("#inc")
    assert page.inner_text("#runall") == "Run all (4)"


def test_editing_a_test_flags_its_stale_summary(page, board):
    (board[1] / "ok.py").write_text("print('changed after the summary')\n")
    page.reload(); page.wait_for_selector(".row")
    page.locator(".row:has(.id:text-is('ok')) .rh").click()
    assert "source changed after this summary" in page.inner_text("#main")


def test_fits_a_phone(board):
    with ui.page(board[0], width=390, height=800) as p:
        p.wait_for_selector(".row")
        ui.no_overflow(p)
        ui.shot(p, "board-phone")


def test_the_page_refuses_other_hosts_and_missing_tokens(board):
    base = board[0]
    for headers, want in (({"Host": "evil.example"}, 403), ({}, 403)):
        req = urllib.request.Request(base + "api/projects", headers=headers)
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == want
    req = urllib.request.Request(base, headers={"Host": "evil.example"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 403
