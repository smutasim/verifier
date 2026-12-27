"""An AI reads the board screenshots and checks the docs against the code."""
from pathlib import Path
from vkit import agent, skip

shots = [f"_verify/.shots/{n}.png" for n in ("board-after", "board-phone")]
if not all(Path(s).exists() for s in shots):
    skip("run the board test first (it takes the screenshots)")
agent.judge(
    "Verifier is a local test board. You get two screenshots (desktop after a run, and phone width), plus its README, its AGENTS.md instructions for AI assistants, and its code.",
    {
        "board": "The desktop screenshot shows tests grouped under headings, each with a status label (pass/fail/skip/not run) and a Run button.",
        "summary": "A summary bar or status filter chips and a 'Run all' control are visible.",
        "phone": "The phone screenshot is readable, with no content cut off at the right edge.",
        "docs_commands": "Every server.py command listed in AGENTS.md (doctor, env, init, define, check, run, run-all, snapshot, finish, add, stamp, remove, list) is implemented in app/server.py.",
        "human_setup": "README.md tells a person how to set Verifier up in a single short paragraph that needs no technical knowledge beyond opening an AI assistant and double-clicking a file.",
        "docs_helpers": "Every vkit helper that AGENTS.md names exists in app/lib/vkit.",
    },
    files=shots + ["README.md", "AGENTS.md", "app/server.py", "app/lib/vkit/__init__.py", "app/lib/vkit/ui.py", "app/lib/vkit/site.py", "app/lib/vkit/pt.py", "app/lib/vkit/regress.py", "app/lib/vkit/agent.py", "app/lib/vkit/gltf.py", "app/lib/vkit/guard.py", "app/lib/vkit/fixtures.py"],
)
