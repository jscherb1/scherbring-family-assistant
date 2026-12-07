import json
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts" / "hyvee"))

import reauth  # noqa: E402
import reauth_store  # noqa: E402


@pytest.fixture
def secret(tmp_path, monkeypatch):
    p = tmp_path / "secret.json"
    p.write_text(json.dumps({"installed": {
        "client_id": "cid", "client_secret": "sec", "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}}))
    monkeypatch.setenv("GOOGLE_DRIVE_CLIENT_SECRET", str(p))
    monkeypatch.setenv("GOOGLE_DRIVE_TOKEN", str(tmp_path / "token.json"))
    return p


def test_start_returns_url_and_saves_pending_verifier(secret, tmp_path):
    pend = tmp_path / "pending.json"
    out = reauth.start("drive", pending_path=pend)
    assert out["url"].startswith("https://accounts.google.com") and "code_challenge" in out["url"]
    saved = json.loads(pend.read_text())["drive"]
    assert saved["verifier"] and saved["state"]


def test_complete_rejects_garbage_and_missing_pending(secret, tmp_path):
    pend = tmp_path / "pending.json"
    with pytest.raises(reauth.ReauthError):
        reauth.complete("drive", "nothing here", pending_path=pend)
    with pytest.raises(reauth.ReauthError, match="No sign-in is in progress"):
        reauth.complete("drive", "http://localhost/callback?code=x&state=y", pending_path=pend)


def test_complete_expired_pending_is_dropped(secret, tmp_path):
    pend = tmp_path / "pending.json"
    pend.write_text(json.dumps({"drive": {"state": "s", "verifier": "v", "created": time.time() - 3600}}))
    with pytest.raises(reauth.ReauthError, match="No sign-in is in progress"):
        reauth.complete("drive", "http://localhost/callback?code=x&state=s", pending_path=pend)


def test_complete_exchanges_code_saves_token_and_clears_pending(secret, tmp_path, monkeypatch):
    import credential_check as cc
    monkeypatch.setattr(cc, "STATE_FILE", tmp_path / "cred.json")
    pend = tmp_path / "pending.json"
    reauth.start("drive", pending_path=pend)
    state = json.loads(pend.read_text())["drive"]["state"]

    def fake_fetch(self, token_url, authorization_response=None, **kw):
        assert "code=abc" in authorization_response
        assert kw.get("code_verifier")  # PKCE verifier restored from the pending file
        self.token = {"access_token": "at", "refresh_token": "rt", "token_type": "Bearer", "expires_in": 3600, "expires_at": time.time() + 3600}
        return self.token
    from requests_oauthlib import OAuth2Session
    with mock.patch.object(OAuth2Session, "fetch_token", fake_fetch):
        out = reauth.complete("drive", f"http://localhost/callback?code=abc&state={state}", pending_path=pend)
    assert out["has_refresh_token"]
    assert json.loads((tmp_path / "token.json").read_text())["refresh_token"] == "rt"
    assert "drive" not in json.loads(pend.read_text())
    assert "authed_at" in json.loads((tmp_path / "cred.json").read_text())["drive"]  # lifetime clock restarted


def test_unknown_system_and_cli_exit_codes(secret, capsys):
    assert reauth_store.main(["start", "nope"]) == 2
    assert "error" in capsys.readouterr().err


def test_down_alert_for_drive_mentions_reconnect(tmp_path):
    import system_health as sh
    sent = []
    for _ in range(2):
        sh.record("drive", "warn", "expired", db_path=tmp_path / "t.db", notify=sent.append)
    assert len(sent) == 1 and "reconnect" in sent[0].lower()


# ---- dashboard routes ----

def test_reconnect_pages_and_same_origin_guard(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from dashboard.app import app
    c = TestClient(app)
    page = c.get("/reconnect").text
    assert "Hy-Vee Login" in page and "paste cookies" not in page.lower()
    for gone in ("/reconnect/hyvee", "/reconnect/hyvee/start", "/reconnect/hyvee/cookies"):
        assert c.get(gone).status_code in (404, 405)
    assert c.post("/reconnect/drive/start", headers={"origin": "http://evil.example"}).status_code == 403
    r = c.post("/reconnect/drive/complete", data={"pasted": "junk"})
    assert r.status_code == 200 and "doesn" in r.text


# ---- Monarch re-check ----

@pytest.fixture
def monarch_env(tmp_path, monkeypatch):
    import credential_check as cc
    import system_health
    monkeypatch.setattr(cc, "STATE_FILE", tmp_path / "cred.json")
    (tmp_path / "cred.json").write_text(json.dumps({"monarch": {"status": "dead", "last_alert_at": "2026-12-06T09:30:00-06:00"}}))
    monkeypatch.setattr(system_health, "telegram_notify", None)
    monkeypatch.setattr(system_health, "run_checks", lambda *a, **k: [])
    return cc, system_health, tmp_path


def _status(system_health, db, key):
    return {s["key"]: s for s in system_health.get_status(db_path=db)}[key]


def test_recheck_monarch_ok_clears_stale_status_and_syncs(monarch_env, monkeypatch):
    cc, sh, tmp = monarch_env
    db = tmp / "t.db"
    monkeypatch.setattr(cc, "probe_monarch", lambda: "ok")
    run = mock.Mock(return_value=mock.Mock(stdout='noise\n{"status": "ok", "mode": "quick"}\n'))
    monkeypatch.setattr("subprocess.run", run)
    out = reauth.recheck_monarch(db_path=db)
    assert out == {"system": "monarch", "ok": True, "detail": "live read worked", "synced": "ok"}
    assert json.loads((tmp / "cred.json").read_text())["monarch"]["status"] == "ok"
    assert "last_alert_at" not in json.loads((tmp / "cred.json").read_text())["monarch"]
    assert _status(sh, db, "monarch")["status"] == "ok"
    assert "money_sync.py" in " ".join(run.call_args.args[0])


def test_recheck_monarch_dead_marks_down_and_skips_sync(monarch_env, monkeypatch):
    cc, sh, tmp = monarch_env
    db = tmp / "t.db"
    monkeypatch.setattr(cc, "probe_monarch", lambda: "dead")
    run = mock.Mock()
    monkeypatch.setattr("subprocess.run", run)
    out = reauth.recheck_monarch(db_path=db)
    assert out["ok"] is False and out["synced"] is None
    run.assert_not_called()
    assert json.loads((tmp / "cred.json").read_text())["monarch"]["status"] == "dead"


def test_recheck_cli_and_unknown_system(monarch_env, monkeypatch, capsys):
    cc, sh, tmp = monarch_env
    monkeypatch.setattr(cc, "probe_monarch", lambda: "unknown")
    assert reauth_store.main(["recheck", "drive"]) == 2
    assert "recheck supports" in capsys.readouterr().err


def test_monarch_recheck_route_guard_and_shared_service(monkeypatch):
    from fastapi.testclient import TestClient
    from dashboard.app import app
    from dashboard.data import reauth as data
    c = TestClient(app)
    assert "Re-check now" in c.get("/reconnect").text
    assert c.post("/reconnect/monarch/recheck", headers={"origin": "http://evil.example"}).status_code == 403
    calls = []
    monkeypatch.setattr(data.service, "recheck_monarch",
                        lambda **k: calls.append(k) or {"system": "monarch", "ok": True, "detail": "live read worked", "synced": "ok"})
    r = c.post("/reconnect/monarch/recheck")
    assert r.status_code == 200 and "Monarch is working" in r.text and len(calls) == 1  # same service as the CLI
