"""Keep tests off the network: Home Assistant calls fail as 'unreachable' unless a test stubs them."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))


@pytest.fixture(autouse=True)
def _no_home_assistant_network(monkeypatch):
    import ha

    def offline(*_a, **_k):
        raise ha.HAError("Can't reach Home Assistant (offline in tests)", 1)

    monkeypatch.setattr(ha, "_open", offline)
    monkeypatch.setattr(ha, "ws_commands", offline)
    ha.clear_cache()


@pytest.fixture(autouse=True)
def _isolated_claude_login(monkeypatch, tmp_path_factory):
    """Worker and scheduler tests report the Claude login status: give them a throwaway DB and no Telegram."""
    import claude_login
    import credential_check
    import system_health

    tmp = tmp_path_factory.mktemp("claude-login")
    real_connect = system_health.connect
    monkeypatch.setattr(system_health, "connect", lambda db_path=None: real_connect(db_path or tmp / "health.db"))
    monkeypatch.setattr(credential_check, "STATE_FILE", tmp / "credential_check.json")
    monkeypatch.setattr(system_health, "telegram_notify", lambda message: None)
    monkeypatch.setattr(claude_login, "find_claude", lambda: None)  # never sign in or spend tokens in a test
