"""The Claude subscription login: is it working, when does it need renewing, and how to sign in again.

Everything the assistant does through Claude (Telegram replies, every scheduled task) stops when this login expires,
which has happened about 29 days after each sign-in. The callers are the agent worker's model check, the scheduler,
reauth_store.py, the desktop shortcut and the dashboard Reconnect page; the daily reminder is in credential_check.py.
Nothing here needs Claude to be working, and nothing reads Claude's own credential file: login age comes from the
sign-ins recorded in state/credential_check.json.
"""

from __future__ import annotations

import json
import os
import pty
import re
import select
import signal
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta

import credential_check as cc
import system_health
from paths import find_claude

KEY = "claude"
PROBE_MODEL = "sonnet"  # project policy: never above Sonnet
PROBE_TIMEOUT_S = 120
LOGIN_TTL_S = 10 * 60
LINK_TIMEOUT_S = 30
CODE_TIMEOUT_S = 60


class LoginError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.message = message
        self.code = code


# ------------------------------------------------------------------- recognising the failure

# Anchored to the start, so a report that merely quotes the error (the daily heartbeat does) is not a match. Allowed
# in front: a "[possible cause: ...]" note from the scheduler, or the SDK's exception wrapper.
_AUTH_RE = re.compile(
    r"^\s*(?:\[[^\]]*\]\s*)*(?:\w+\(\s*[\"'])?(?:Claude Code returned an error result:\s*)?"
    r"(?:Failed to authenticate[:.]|OAuth (?:session|token) (?:has )?(?:expired|been revoked)|Not logged in\b|"
    r"Please run /login|Invalid API key\b.*?/login|API Error: 401\b)",
    re.IGNORECASE | re.DOTALL,
)


def is_auth_failure(text: str | None) -> bool:
    """True only for Claude's own login errors; session limits, timeouts and network trouble are not."""
    return bool(_AUTH_RE.match(text or ""))


def probe() -> str:
    """One minimal real model call: "ok", "dead" (login rejected) or "unknown". Costs a few tokens; on demand only."""
    exe = find_claude()
    if not exe:
        return "unknown"
    try:
        with tempfile.TemporaryDirectory() as tmp:  # outside the repo: no CLAUDE.md, no project settings
            res = subprocess.run(
                [exe, "--print", "--output-format", "json", "--model", PROBE_MODEL, "--strict-mcp-config",
                 "--setting-sources", "", "--tools", "", "--no-session-persistence", "--", "Reply with exactly: OK"],
                capture_output=True, text=True, timeout=PROBE_TIMEOUT_S, cwd=tmp, stdin=subprocess.DEVNULL, env=_env())
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    try:
        data = json.loads(res.stdout)
    except ValueError:
        data = None
    if isinstance(data, dict):
        if res.returncode == 0 and data.get("is_error") is False:
            return "ok"
        text = str(data.get("result") or "")
    else:
        text = res.stdout or res.stderr or ""
    return "dead" if is_auth_failure(text) else "unknown"


# ------------------------------------------------------------------------------- reporting

def _missed_tasks(since: datetime, db_path) -> list[str]:
    conn = system_health.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT t.name, r.summary FROM scheduled_task_runs r JOIN scheduled_tasks t ON t.id=r.task_id "
            "WHERE r.status='failed' AND r.run_at>=? ORDER BY r.run_at",
            (since.astimezone().strftime("%Y-%m-%dT%H:%M:%S"),)).fetchall()  # run_at is local wall-clock time
    finally:
        conn.close()
    counts: dict[str, int] = {}
    for r in rows:
        if is_auth_failure(r["summary"]):
            counts[r["name"]] = counts.get(r["name"], 0) + 1
    return [f"{n} (x{c})" if c > 1 else n for n, c in counts.items()]


def _row(db_path) -> dict:
    conn = system_health.connect(db_path)
    try:
        r = conn.execute("SELECT * FROM system_health WHERE key=?", (KEY,)).fetchone()
        return dict(r) if r else {}
    finally:
        conn.close()


def report(status: str, *, db_path=None, notify=None, now: datetime | None = None) -> None:
    """Record a check result ("ok" | "dead" | "unknown"). Alerts once per outage and once on recovery.

    "unknown" is ignored, so the saved verdict always comes from a check that really got an answer."""
    now = now or datetime.now().astimezone()
    send = notify or system_health.telegram_notify
    if status == "dead":
        system_health.record(KEY, "down", "login expired, so chat replies and scheduled tasks are failing",
                             db_path=db_path, notify=send, now=now)
        return
    if status != "ok":
        return
    prev = _row(db_path)
    extra = ""
    if prev.get("status") == "down":
        last_ok = datetime.fromisoformat(prev["last_ok_at"]) if prev.get("last_ok_at") else None
        signed_in = cc.authed_at(KEY, cc._load_state().get(KEY, {}))
        if not (signed_in and last_ok and signed_in > last_ok):  # signed in somewhere we didn't see
            cc.record_login(KEY, now)
        # a few minutes early: a task due just before the last good check can still have run after it
        missed = _missed_tasks((last_ok or now - timedelta(days=2)) - timedelta(minutes=5), db_path)
        if missed:
            extra = "\nScheduled tasks missed while it was down (not rerun): " + ", ".join(missed)
    system_health.record(KEY, "ok", "live model call worked", db_path=db_path, now=now,
                         notify=lambda m: send(m + extra))
    cc.mark_ok(KEY)


def recheck(*, db_path=None) -> dict:
    status = probe()
    report(status, db_path=db_path)
    return {"system": KEY, "ok": status == "ok",
            "detail": {"ok": "live model call worked", "dead": "login expired"}.get(status, "check inconclusive")}


def mark_login(*, db_path=None) -> dict:
    """The user signed in by hand (e.g. `claude auth login`): prove it works, then restart the reminder clock."""
    out = recheck(db_path=db_path)
    if not out["ok"]:
        raise LoginError(f"Not recorded: {out['detail']}.")
    cc.record_login(KEY)
    return {**out, "recorded": True}


# ------------------------------------------------------------------------- remote sign-in
# `claude auth login` prints a link and waits for a code. The process has to stay alive between the two web
# requests, so it is held here (one at a time). The link and code are never logged.

_lock = threading.Lock()
_session: dict | None = None
_URL_RE = re.compile(rb"https://(?:claude\.com|claude\.ai|platform\.claude\.com|console\.anthropic\.com)/[^\s\x1b\x07]+")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\].*?(?:\x07|\x1b\\)")


def _env() -> dict:
    """The caller's environment without the markers a surrounding Claude Code session sets."""
    return {k: v for k, v in os.environ.items() if k != "CLAUDECODE" and not k.startswith("CLAUDE_CODE_")}


def _read(fd: int, seconds: float, until: bytes | None = None) -> bytes:
    out, end = b"", time.monotonic() + seconds
    while time.monotonic() < end:
        if not select.select([fd], [], [], 0.2)[0]:
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:  # the process closed its terminal
            break
        if not chunk:
            break
        out += chunk
        if until and until in out:
            break
    return out


def _close(s: dict) -> None:
    s["timer"].cancel()
    if s["proc"].poll() is None:
        try:
            os.killpg(s["proc"].pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    s["proc"].wait()
    os.close(s["fd"])


def _drop(s: dict | None = None) -> None:
    """Close the held sign-in (only if it is still `s`, when given)."""
    global _session
    with _lock:
        if _session is None or (s is not None and _session is not s):
            return
        held, _session = _session, None
    _close(held)


def start_login() -> dict:
    """Start a sign-in and return its link. Replaces any sign-in already waiting."""
    global _session
    exe = find_claude()
    if not exe:
        raise LoginError("The claude command was not found on this machine.")
    _drop()
    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen([exe, "auth", "login"], stdin=slave, stdout=slave, stderr=slave,
                                env={**_env(), "BROWSER": "/bin/true"}, start_new_session=True)
    except OSError as e:
        os.close(master)
        raise LoginError(f"Could not start the sign-in: {e}")
    finally:
        os.close(slave)
    s = {"proc": proc, "fd": master}
    s["timer"] = threading.Timer(LOGIN_TTL_S, _drop, args=(s,))
    s["timer"].daemon = True
    found = _URL_RE.search(_read(master, LINK_TIMEOUT_S, until=b"Paste code"))
    if not found:
        _close(s)
        raise LoginError("Claude did not give a sign-in link. Use the Claude Login desktop shortcut instead.")
    with _lock:
        other, _session = _session, s
        s["timer"].start()
    if other:  # two starts at once: the later one wins
        _close(other)
    return {"system": KEY, "url": found.group().decode(), "expires_minutes": LOGIN_TTL_S // 60}


def finish_login(code: str, *, db_path=None, notify=None) -> dict:
    """Hand the pasted code to the waiting sign-in, then check the login with a real call."""
    global _session
    code = (code or "").strip()
    if not re.fullmatch(r"[\w\-.~#=+/%]{8,2000}", code):
        raise LoginError("That doesn't look like the code from the Claude page. Copy the whole code and try again.", 2)
    with _lock:
        s, _session = _session, None
    if s is None:
        raise LoginError("No sign-in is in progress (or it expired). Start again to get a fresh link.", 2)
    try:
        os.write(s["fd"], code.encode() + b"\r")
        out = _read(s["fd"], CODE_TIMEOUT_S)
        try:
            rc = s["proc"].wait(timeout=5)
        except subprocess.TimeoutExpired:
            rc = None
    except OSError:
        out, rc = b"", s["proc"].poll()
    finally:
        _close(s)
    if rc != 0:
        text = _ANSI_RE.sub("", out.decode(errors="replace"))
        why = next((ln.strip() for ln in text.splitlines() if "failed" in ln.lower() and code not in ln), "no confirmation")
        raise LoginError(f"Claude did not accept the sign-in ({why[:160]}). Start again for a fresh link.")
    cc.record_login(KEY)
    (notify or system_health.telegram_notify)(
        "🔑 Claude was just signed in again from the dashboard Reconnect page. If that wasn't you, check which "
        "account it uses with `claude auth status`.")
    status = probe()
    report(status, db_path=db_path, notify=notify)
    return {"system": KEY, "ok": status == "ok", "detail": status}
