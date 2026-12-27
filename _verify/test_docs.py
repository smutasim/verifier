"""The instructions people and AI assistants follow must match the code: commands, manifest keys,
helpers and files. Docs drift was the commonest real bug when Verifier covered its first projects."""
import importlib, re, sys
from pathlib import Path
from kitenv import KIT, APP, LIB

sys.path[:0] = [str(APP), str(LIB)]
import server  # noqa: E402

AGENTS = (KIT / "AGENTS.md").read_text("utf-8")
README = (KIT / "README.md").read_text("utf-8")
SHIPPED = [p for p in KIT.rglob("*") if p.is_file() and p.suffix in (".md", ".html", ".py", ".cmd", ".sh", ".command")
           and ".git" not in p.parts and "__pycache__" not in p.parts and p.name != "LESSONS.md"]


def section(text, title):
    return text.split(title, 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]


def commands_in_code():
    src = (APP / "server.py").read_text("utf-8")
    return set(re.search(r'choices=\[([^\]]+)\]', src).group(1).replace('"', "").replace("\n", "").replace(" ", "").split(","))


def test_every_command_is_documented_and_every_documented_command_exists():
    table = section(AGENTS, "### Commands")
    documented = set(re.findall(r"^\| `([a-z-]+)", table, re.M)) | set(re.findall(r", `([a-z-]+)[ `]", table))
    code = commands_in_code() - {"serve"}
    assert code <= documented, f"not in AGENTS.md: {code - documented}"
    assert documented <= code, f"documented but missing: {documented - code}"
    for cmd in re.findall(r"python app/server\.py ([a-z-]+)", AGENTS + README):
        assert cmd in code, f"docs mention 'server.py {cmd}', which does not exist"


def test_manifest_keys_match_the_documented_table():
    table = section(AGENTS, "### verifier.json")
    documented = set(re.findall(r"^\| `([a-z_]+)`", table, re.M)) | set(re.findall(r", `([a-z_]+)` \|", table))
    code = (server.TEST_KEYS | server.TOP_KEYS) - {"summary_of", "tests"}
    assert code == documented, f"code only: {code - documented}; docs only: {documented - code}"


def test_every_vkit_helper_named_in_the_docs_exists():
    text = section(AGENTS, "### vkit helpers") + section(AGENTS, "## Writing good tests")
    missing = []
    for mod, name in set(re.findall(r"\bvkit\.(\w+)\.(\w+)\(", text)) | {("ui", n) for n in re.findall(r"\bui\.(\w+)\(", text)}:
        if not hasattr(importlib.import_module(f"vkit.{mod}"), name):
            missing.append(f"vkit.{mod}.{name}")
    m = importlib.import_module("vkit")
    for name in re.findall(r"`vkit\.(\w+)\(", text):
        if not hasattr(m, name) and not (LIB / "vkit" / f"{name}.py").exists():
            missing.append(f"vkit.{name}")
    for line in re.findall(r"^- `vkit\.ui`: (.+?)(?=^- )", text, re.M | re.S):
        for name in re.findall(r"`(\w+)\(", line):
            if not hasattr(importlib.import_module("vkit.ui"), name):
                missing.append(f"vkit.ui.{name}")
    for name in re.findall(r"`python -m vkit\.(\w+)", text):
        if not (LIB / "vkit" / f"{name}.py").exists():
            missing.append(f"python -m vkit.{name}")
    assert not missing, missing


def test_the_human_instructions_name_real_launchers_and_stay_short():
    for name in ("Start Verifier.cmd", "Start Verifier.command", "start-verifier.sh"):
        assert name in README and (KIT / name).exists()
        assert name in AGENTS
    setup = section(README, "## Set it up").strip()
    assert "\n\n" not in setup, "the setup instructions for people are one paragraph"
    assert len(setup.split()) < 170


def test_ai_assistants_find_the_instructions():
    assert (KIT / "CLAUDE.md").read_text().strip() == "@AGENTS.md"
    assert (KIT / "GEMINI.md").read_text().strip() == "@AGENTS.md"
    flat = " ".join(AGENTS.replace("*", "").split()).lower()
    assert "set up verifier for one or more projects" in flat and "this project" in flat


def test_nothing_points_at_files_that_no_longer_exist():
    stale = [str(p.relative_to(KIT)) for p in SHIPPED if p.name != "test_docs.py" and "SETUP.md" in p.read_text("utf-8", "replace")]
    assert not stale, f"these still mention SETUP.md: {stale}"
    for ref in re.findall(r"\]\(([^)#:]+)\)", README):
        assert (KIT / ref).exists(), ref


def test_shared_environment_requirements_cover_what_the_helpers_import():
    req = (APP / "requirements.txt").read_text().lower()
    for pkg in ("pytest", "playwright", "pillow"):
        assert pkg in req
