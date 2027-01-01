"""Claude login: recognising expiry, one alert per outage, the day-25 reminder, and the remote sign-in."""
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import claude_login as cl  # noqa: E402
import credential_check as cc  # noqa: E402
import reauth_store  # noqa: E402
import scheduler_dispatch as sd  # noqa: E402
import system_health as sh  # noqa: E402

EXPIRED = "Failed to authenticate: OAuth session expired and could not be refreshed"
NOW = datetime(2027, 1, 26, 9, 30).astimezone()


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(sh, "telegram_notify", out.append)
    return out


def status(now=None):
    return next(s for s in sh.get_status(now=now) if s["key"] == "claude")


# ---- recognising the failure ----

@pytest.mark.parametrize("text", [
    EXPIRED,
    f"[possible cause: checkout is on branch 'x', not main] {EXPIRED}",
    f"ResultError('Claude Code returned an error result: {EXPIRED} (exit code 1)')",
    "Not logged in · Please run /login",
    "Invalid API key · Please run /login",
])
def test_login_errors_are_recognised(text):
    assert cl.is_auth_failure(text)


@pytest.mark.parametrize("text", [
    None, "", "TimeoutError()", "You've hit your session limit · resets 11:40pm (America/Chicago)",
    "timed out after 300s", "API Error: 529 Overloaded",
    f'Scheduler heartbeat: training-sync failed with "{EXPIRED}"',  # quoting the error is not having it
    "Monarch login expired; the money pages show the last good snapshot",
])
def test_other_failures_are_not(text):
    assert not cl.is_auth_failure(text)


# ---- one alert per outage ----

def _add_failed_run(name, run_at, summary=EXPIRED):
    conn = sh.connect()
    with conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(scheduled_tasks)") if r[3] or r[1] in ("id", "name")]
        vals = {c: "x" for c in cols} | {"id": name, "name": name}
        conn.execute(f"INSERT OR IGNORE INTO scheduled_tasks ({','.join(vals)}) VALUES ({','.join('?' * len(vals))})",
                     list(vals.values()))
        conn.execute("INSERT INTO scheduled_task_runs (task_id,run_at,status,summary) VALUES (?,?,'failed',?)",
                     (name, run_at, summary))
    conn.close()


def test_outage_sends_one_alert_then_one_recovery_listing_missed_tasks(sent):
    t0 = datetime(2026, 12, 31, 21, 54).astimezone()
    cl.report("ok", now=t0)
    _add_failed_run("earlier", "2026-12-31T09:00:00")
    for h, name in ((22, "training-sync"), (23, "training-sync"), (23, "weather")):
        _add_failed_run(name, f"2026-12-31T{h}:00:00")
        cl.report("dead", now=t0 + timedelta(hours=h - 21))
    _add_failed_run("other", "2026-12-31T23:30:00", "timed out after 300s")
    cl.report("unknown")
    assert len(sent) == 1 and "Reconnect" in sent[0] and "Claude Login" in sent[0]
    assert status()["status"] == "down"
    back = t0 + timedelta(hours=10)
    cl.report("ok", now=back)
    cl.report("ok", now=back + timedelta(minutes=30))
    assert len(sent) == 2 and "working again" in sent[1]
    assert "training-sync (x2), weather" in sent[1] and "other" not in sent[1] and "earlier" not in sent[1]
    assert cc._load_state()["claude"]["authed_at"] == back.isoformat(timespec="seconds")  # unseen sign-in: clock reset


def test_recovery_keeps_a_sign_in_time_that_was_already_recorded():
    t0 = datetime(2026, 12, 31, 21, 54).astimezone()
    cl.report("ok", now=t0)
    cl.report("dead", now=t0 + timedelta(hours=1))
    signed = t0 + timedelta(hours=2)
    cc.record_login("claude", signed)
    cl.report("ok", now=t0 + timedelta(hours=3))
    assert cc._load_state()["claude"]["authed_at"] == signed.isoformat(timespec="seconds")


def _run_scheduler(monkeypatch, names, summary):
    monkeypatch.setattr(sd, "update_heartbeat", lambda: None)
    monkeypatch.setattr(sd, "get_due_tasks", lambda: [{"id": n, "name": n, "due_run_at": "r"} for n in names])
    monkeypatch.setattr(sd, "mark_dispatched", lambda *a: True)
    monkeypatch.setattr(sd, "dispatch_task", lambda t, u=None: ("failed", summary))
    logged, alerts = [], []
    monkeypatch.setattr(sd, "log_run", lambda *a: logged.append(a))
    monkeypatch.setattr(sd, "send_failure_alert", lambda *a: alerts.append(a))
    sd.main()
    return logged, alerts


def test_scheduler_and_worker_share_one_alert(monkeypatch, sent, tmp_path):
    from agent_worker import Worker
    from bridge_store import BridgeStore

    monkeypatch.setenv("BRIDGE_ALLOWED_CHAT_IDS", "1")
    logged, alerts = _run_scheduler(monkeypatch, ["a", "b", "c"], EXPIRED)
    assert len(logged) == 3 and alerts == [] and len(sent) == 1
    store = BridgeStore(tmp_path / "inbox.db")
    w = Worker(store, lambda key: None)

    async def boom():
        raise RuntimeError(f"Claude Code returned an error result: {EXPIRED}")

    async def fine():
        return None

    asyncio.run(w.model_canary_once(boom))
    assert len(sent) == 1 and store.health_snapshot()["last_canary"]["ok"] is False
    assert store.kv_get("canary_failing:model") != "1"  # no generic alert, so no generic "recovered" either
    asyncio.run(w.model_canary_once(fine))
    assert len(sent) == 2 and "working again" in sent[1] and status()["status"] == "ok"


def test_other_failures_and_a_broken_recorder_still_alert_per_task(monkeypatch, sent):
    assert len(_run_scheduler(monkeypatch, ["a", "b"], "timed out after 300s")[1]) == 2

    def broken(*a, **k):
        raise OSError("database is locked")

    monkeypatch.setattr(cl, "report", broken)
    assert len(_run_scheduler(monkeypatch, ["a", "b"], EXPIRED)[1]) == 2


# ---- the reminder ----

@pytest.fixture
def daily(monkeypatch):
    """Run the daily check with Claude working and the other logins fine but old."""
    def run(now, claude="ok", deliver=True):
        out = []
        probes = {"drive": lambda: "ok", "monarch": lambda: "ok", "claude": lambda: claude}
        cc.run(probes=probes, now=now, send=lambda t: out.append(t) or deliver)
        return out
    real = cc.authed_at
    monkeypatch.setattr(cc, "authed_at", lambda k, e: real(k, e) if k == "claude" else NOW - timedelta(days=60))
    return run


def test_reminder_starts_on_day_25_repeats_daily_and_stops_after_a_sign_in(daily):
    cc.record_login("claude", NOW - timedelta(days=25, minutes=-1))
    assert daily(NOW) == []
    cc.record_login("claude", NOW - timedelta(days=25, minutes=1))
    first = daily(NOW)
    assert len(first) == 1 and "Claude login will expire in about 4 days" in first[0] and "Claude Login" in first[0]
    assert daily(NOW + timedelta(hours=2)) == []
    assert "3 days" in daily(NOW + timedelta(days=1))[0]
    assert "any time now" in daily(NOW + timedelta(days=5))[0]
    cc.record_login("claude", NOW + timedelta(days=5))
    assert daily(NOW + timedelta(days=6)) == []


def test_undelivered_reminder_is_retried_and_dead_says_expired(daily):
    cc.record_login("claude", NOW - timedelta(days=26))
    assert daily(NOW, deliver=False)
    assert len(daily(NOW + timedelta(minutes=5))) == 1
    dead = daily(NOW + timedelta(hours=1), claude="dead")
    assert len(dead) == 1 and "EXPIRED" in dead[0]


def test_a_sign_in_during_the_daily_run_is_not_overwritten():
    cc.record_login("claude", NOW - timedelta(days=26))

    def slow_probe():
        cc.record_login("claude", NOW)
        return "ok"

    cc.run(probes={"drive": slow_probe, "monarch": lambda: "ok", "claude": lambda: "ok"}, now=NOW, send=lambda t: True)
    assert cc._load_state()["claude"]["authed_at"] == NOW.isoformat(timespec="seconds")


def test_status_turns_amber_near_expiry_but_not_when_down():
    cc.record_login("claude", NOW - timedelta(days=10))
    cl.report("ok", now=NOW)
    assert status(NOW)["status"] == "ok"
    cc.record_login("claude", NOW - timedelta(days=26))
    assert status(NOW)["status"] == "warn" and "3 days" in status(NOW)["detail"]
    assert cc.probe_claude() in ("ok", "unknown")
    cl.report("dead", now=NOW)
    assert status(NOW)["status"] == "down" and cc.probe_claude() == "dead"


# ---- sign-in and checks against a fake `claude` ----

FAKE = """#!{py}
import json, sys, time
if sys.argv[1] == "--print":
    bad = {bad}
    print(json.dumps({{"type": "result", "is_error": bad, "result": {msg!r} if bad else "OK"}}))
    sys.exit(1 if bad else 0)
mode = {mode!r}
if mode == "nolink":
    sys.exit("no network")
u = "https://claude.com/cai/oauth/authorize?code=true&state=abc"
print(f"If the browser didn't open, visit: \\x1b]8;;{{u}}\\x1b[94m{{u}}\\x1b[39m\\x1b]8;;\\x07")
code = input("Paste code here if prompted > ")
if mode == "hang":
    time.sleep(60)
if code != "good-code#state":
    print("Login failed: Request failed with status code 400")
    sys.exit(1)
print("Login successful.")
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    def make(mode="ok", bad=False, msg=EXPIRED):
        p = tmp_path / "claude"
        p.write_text(FAKE.format(py=sys.executable, mode=mode, bad=bad, msg=msg))
        p.chmod(0o755)
        monkeypatch.setattr(cl, "find_claude", lambda: str(p))
    yield make
    cl._drop()


def _gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def test_probe_three_way(fake, monkeypatch):
    fake()
    assert cl.probe() == "ok"
    fake(bad=True)
    assert cl.probe() == "dead"
    fake(bad=True, msg="You've hit your session limit")
    assert cl.probe() == "unknown"
    monkeypatch.setattr(cl, "find_claude", lambda: None)
    assert cl.probe() == "unknown"


def test_sign_in_end_to_end(fake, sent):
    fake()
    out = cl.start_login()
    assert out["url"] == "https://claude.com/cai/oauth/authorize?code=true&state=abc"
    pid = cl._session["proc"].pid
    with pytest.raises(cl.LoginError, match="doesn't look like"):  # a typo doesn't cost you the link
        cl.finish_login("not a code!")
    assert cl.finish_login(" good-code#state ")["ok"] is True
    assert _gone(pid) and cl._session is None
    assert "signed in again" in sent[0] and "good-code" not in "".join(sent)
    assert "authed_at" in cc._load_state()["claude"] and status()["status"] == "ok"


def test_rejected_code_records_nothing(fake, sent):
    fake()
    cl.start_login()
    with pytest.raises(cl.LoginError, match="Login failed"):
        cl.finish_login("wrong-code#state")
    assert cc._load_state() == {} and sent == []
    with pytest.raises(cl.LoginError, match="No sign-in is in progress"):
        cl.finish_login("good-code#state")


def test_no_process_is_left_behind(fake, monkeypatch):
    fake()
    cl.start_login()
    first = cl._session["proc"].pid
    cl.start_login()  # a second start replaces the first
    assert _gone(first)
    monkeypatch.setattr(cl, "LOGIN_TTL_S", 0.3)
    cl.start_login()
    pid = cl._session["proc"].pid
    time.sleep(1)
    assert cl._session is None and _gone(pid)
    fake("hang")
    monkeypatch.setattr(cl, "LOGIN_TTL_S", 60)
    monkeypatch.setattr(cl, "CODE_TIMEOUT_S", 0.5)
    cl.start_login()
    pid = cl._session["proc"].pid
    with pytest.raises(cl.LoginError, match="no confirmation"):
        cl.finish_login("good-code#state")
    assert _gone(pid)
    fake("nolink")
    with pytest.raises(cl.LoginError, match="desktop shortcut"):
        cl.start_login()


def test_cli_recheck_and_mark_login(fake, capsys):
    fake()
    assert reauth_store.main(["recheck", "claude"]) == 0
    assert "authed_at" not in cc._load_state().get("claude", {})  # a check alone doesn't restart the clock
    assert reauth_store.main(["mark-login", "claude"]) == 0
    assert "authed_at" in cc._load_state()["claude"]
    fake(bad=True)
    assert reauth_store.main(["mark-login", "claude"]) == 1
    assert reauth_store.main(["mark-login", "drive"]) == 2


def test_shortcut_signs_in_even_when_working_and_records_only_success(monkeypatch, capsys):
    import connection_refresh
    import paths

    monkeypatch.setattr(paths, "find_claude", lambda: "/bin/false")
    assert connection_refresh.main(["claude"]) == 1 and cc._load_state() == {}
    monkeypatch.setattr(paths, "find_claude", lambda: "/bin/true")
    monkeypatch.setattr(cl, "recheck", lambda: {"ok": True, "detail": "x"})
    assert connection_refresh.main(["claude"]) == 0 and "authed_at" in cc._load_state()["claude"]


# ---- dashboard ----

def test_dashboard_uses_the_same_service(fake, sent, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from dashboard.app import app
    from dashboard.data import common

    monkeypatch.setattr(common, "db_path", lambda: tmp_path / "dash.db")
    c = TestClient(app)
    for action in ("start", "complete", "recheck"):
        assert c.post(f"/reconnect/claude/{action}", headers={"origin": "http://evil.example"}).status_code == 403
    assert "Sign in to Claude" in c.get("/reconnect").text
    fake()
    assert "https://claude.com/cai/oauth/authorize" in c.post("/reconnect/claude/start").text
    assert "signed in again and working" in c.post("/reconnect/claude/complete", data={"code": "good-code#state"}).text
    fake(bad=True)
    assert "login expired" in c.post("/reconnect/claude/recheck").text
    row = next(s for s in sh.get_status(db_path=tmp_path / "dash.db") if s["key"] == "claude")
    assert row["status"] == "down"
    assert "Claude login" in c.get("/health").text and c.get("/health/system").status_code == 200
    json.dumps(c.get("/api/system/status").json())


def test_dismissing_the_renewal_item_does_not_hide_an_outage():
    from hub_providers import system

    def keys():
        conn = sh.connect()
        try:
            return [a["key"] for a in system.collect(conn, None)["attention"] if "claude" in a["key"]]
        finally:
            conn.close()

    cc.record_login("claude", datetime.now().astimezone() - timedelta(days=26))
    cl.report("ok")
    amber = keys()
    cl.report("dead")
    red = keys()
    assert len(amber) == len(red) == 1 and amber != red
