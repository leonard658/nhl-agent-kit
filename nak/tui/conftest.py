"""The Launch tab asks the real agent what a session would have; TUI tests never do."""
import pytest

from nak.core import ops


@pytest.fixture(autouse=True)
def no_real_contents(monkeypatch):
    asked = []

    def fake(agent, profile=None):
        asked.append((agent, profile))
        return {"agent": agent, "profile": profile, "complete": True, "notes": ["a note"],
                "groups": [{"title": f"Tools of {agent} with {profile}", "source": "agent", "items": ["Read"]}]}
    monkeypatch.setattr(ops, "session_contents", fake)
    return asked
