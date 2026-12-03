"""Shared disposable-home fixture (not a test module)."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fleet

AGENT = "---\nmodel: example/model\npermission:\n  edit:\n    '*secret*': deny\n  bash:\n    '* push*': deny\n  task: deny\n---\nold body\n"


def opencode_profile():
    profile = fleet.profile(fleet.ROOT / "profiles/example.json")
    profile["roles"]["test"].update(runtime="opencode", model="example/test-model")
    profile["roles"]["luna"].update(runtime="opencode", model="example/other-writer")
    return profile


def machine_words():
    """Text that names this machine or its projects: the home folder and the repositories in the ignored local profiles.

    Read at test time so that the words themselves are never committed."""
    words = {str(Path.home())}
    for path in (fleet.ROOT / "profiles").glob("local*.json"):
        for alias, repo in fleet.load(path).get("repositories", {}).items():
            words |= {alias, repo.get("github", ""), *repo.get("github", "").split("/")}
    return {word for word in words if len(word) > 3}


def make_home(home, profile, agent_text=AGENT):
    """Create existing role files as an already-configured machine would have them."""
    original = {}
    for role in ("lead", "reviewer", "luna", "qwen"):
        runtime = profile["roles"][role]["runtime"]
        name = "fleet-review" if role == "reviewer" else "fleet-" + role
        folder = home / (".claude/agents" if runtime == "claude" else ".config/opencode/agents")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (name + ".md"); path.write_text(agent_text); original[path] = path.read_bytes()
        if runtime == "claude":
            path = home / ".claude" / (name + ".settings.json")
            fleet.save(path, {"model": "existing-model", "permissions": {"allow": ["Bash(git *)"], "deny": ["Read(**/secret)"]}})
            original[path] = path.read_bytes()
    return original
