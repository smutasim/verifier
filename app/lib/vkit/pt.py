"""pytest wrapper for the board.

    {py} -m vkit.pt _verify/test_x.py [pytest options]

- Reports every case to the board (VERIFIER_CASES), so it can show "3 of 46 failed: these three".
- Re-runs only the given cases when the board asks (VERIFIER_PT_SELECT, "Re-run failed cases").
- Exits 77 ("skipped") when every collected test was skipped, and fails when nothing was collected.
"""
import json, os, sys
from pathlib import Path
from vkit import SKIP_CODE, skip

try:
    import pytest
except ImportError:
    skip("pytest is not installed in this environment: " + sys.executable)

# options whose value is the next argument; -k and -m are selections and give way to a re-run's cases
VALUE_OPTS = {"-p", "-c", "-o", "--tb", "--rootdir", "--confcutdir", "--basetemp", "--ignore", "--ignore-glob",
              "-W", "--durations", "--maxfail", "--log-level", "--junitxml", "--import-mode", "--capture", "--deselect"}
SELECTION_OPTS = {"-k", "-m"}


class Report:
    def __init__(self):
        self.passed, self.failed, self.skipped, self.root = [], [], [], Path.cwd()

    def pytest_sessionstart(self, session):
        cfg = session.config
        self.root = Path(str(getattr(cfg, "rootpath", None) or cfg.rootdir))

    def full(self, nodeid):
        path, sep, rest = (nodeid or "").partition("::")
        return (str(self.root / path) if path else str(self.root)) + sep + rest

    def pytest_runtest_logreport(self, report):
        nid = self.full(report.nodeid)
        if report.failed:
            if nid not in self.failed:
                self.failed.append(nid)
        elif report.when == "call" and report.passed:
            self.passed.append(nid)
        elif report.skipped and nid not in self.skipped:
            self.skipped.append(nid)

    def pytest_collectreport(self, report):
        if report.failed:
            self.failed.append(self.full(report.nodeid) + " (could not be collected)")
        elif report.skipped:
            self.skipped.append(self.full(report.nodeid))


def keep_options(args):
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a in SELECTION_OPTS:
            i += 2
            continue
        if a in VALUE_OPTS:
            out += args[i:i + 2]
            i += 2
            continue
        if a.startswith("-"):
            out.append(a)
        i += 1
    return out


def main():
    rep = Report()
    args = sys.argv[1:]
    select = os.environ.get("VERIFIER_PT_SELECT")
    if select:
        ids = json.loads(select)
        args = keep_options(args) + [i for i in ids if not i.endswith("(could not be collected)")]
        print(f"Re-running {len(ids)} failed case(s) only.", flush=True)
    sys.path.insert(0, ".")
    code = pytest.main(["-q", "-p", "no:cacheprovider", "-rs", *args], plugins=[rep])
    out = os.environ.get("VERIFIER_CASES")
    if out:
        Path(out).write_text(json.dumps({"passed": rep.passed, "failed": rep.failed, "skipped": rep.skipped}), "utf-8")
    if code in (0, 5) and not rep.passed and not rep.failed and rep.skipped:
        sys.exit(SKIP_CODE)
    sys.exit(int(code))


main()
