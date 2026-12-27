"""Checks every static website needs.

    from vkit import site
    def test_links():  site.broken_links(".")                      # every local href/src exists
    def test_pages():  site.check_pages(".", ["index.html", ...])  # loads, no errors, fits a phone, images load
"""
import re
from pathlib import Path
from urllib.parse import unquote
from vkit import ui

SKIP_DIRS = {"node_modules", "_verify", ".git", "dist", ".venv", "backup"}


def html_files(folder="."):
    root = Path(folder)
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*.html")
                  if not SKIP_DIRS & set(p.relative_to(root).parts[:-1]))


def broken_links(folder=".", pages=None, ignore=()):
    """Fail if any page points at a local file that is not there."""
    root = Path(folder).resolve()
    bad = []
    for page in pages or html_files(folder):
        text = (root / page).read_text("utf-8", "replace")
        text = re.sub(r"<script\b(?![^>]*\bsrc=)[^>]*>.*?</script>|<!--.*?-->", "", text, flags=re.S | re.I)
        for ref in re.findall(r"""(?:\bhref|\bsrc)\s*=\s*["']([^"']+)["']""", text):
            if re.match(r"^(\w+:|//|#)", ref) or "${" in ref or "{{" in ref or any(i in ref for i in ignore):
                continue
            path = unquote(ref.split("#")[0].split("?")[0])
            if not path:
                continue
            target = root / path.lstrip("/") if path.startswith("/") else (root / page).parent / path
            if target.is_dir():
                target = target / "index.html"
            if not target.exists():
                bad.append(f"{page} -> {ref}")
    assert not bad, f"{len(bad)} broken link(s):\n" + "\n".join(bad[:25])


def check_pages(folder, pages=None, ignore=(), phone=True, settle=1200, shots=True, offline=True):
    """Open every page (desktop and phone). Fail on script errors, broken images or sideways scrolling."""
    problems = []
    sizes = [("desktop", 1280, 800)] + ([("phone", 390, 844)] if phone else [])
    with ui.static(folder) as base:
        for page in pages or html_files(folder):
            for label, w, h in sizes:
                with ui.page(width=w, height=h, offline=offline) as p:
                    p.goto(f"{base}/{page}", wait_until="load")
                    p.wait_for_timeout(settle)
                    errs = [e for e in p.errors if not any(i in e for i in ignore)]
                    problems += [f"{page} [{label}] {e}" for e in errs[:3]]
                    broken = p.evaluate("""[...document.images].filter(i => i.getAttribute('src') && !/^https?:/.test(i.getAttribute('src'))
                                           && i.complete && !i.naturalWidth).map(i => i.getAttribute('src'))""")
                    problems += [f"{page} [{label}] image does not load: {s}" for s in broken[:3]]
                    over = p.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    if over > 1:
                        problems.append(f"{page} [{label}] scrolls sideways by {over}px")
                    if len(p.inner_text("body").strip()) < 5 and not p.locator("canvas, svg, img").count():
                        problems.append(f"{page} [{label}] is blank")
                    if shots:
                        ui.shot(p, re.sub(r"\W+", "-", page.removesuffix(".html")) + "-" + label)
    assert not problems, f"{len(problems)} problem(s):\n" + "\n".join(sorted(set(problems))[:30])
