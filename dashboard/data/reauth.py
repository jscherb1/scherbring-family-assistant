"""Reconnect page data: calls the shared re-auth service (scripts/reauth.py) and the system health service.

Claude's sign-in lives in scripts/claude_login.py. No rules of its own; the Telegram agent's `reauth_store.py` runs the same Drive code. Hy-Vee has no in-app
sign-in: its status comes from the one connection check (scripts/hyvee/hyvee_connection.py).
"""
import sys

from . import common

sys.path.insert(0, str(common.SCRIPTS_DIR))
sys.path.insert(0, str(common.SCRIPTS_DIR / "hyvee"))
import claude_login  # noqa: E402
import hyvee_connection  # noqa: E402
import reauth as service  # noqa: E402
import system_health  # noqa: E402

ReauthError = service.ReauthError
LoginError = claude_login.LoginError


def recheck_monarch():
    return service.recheck_monarch(db_path=common.db_path())


@common.guarded
def get_status():
    health = {s["key"]: s for s in system_health.get_status(db_path=common.db_path())}
    return {"systems": [health[k] for k in ("claude", "drive", "hyvee", "monarch", "money_sync") if k in health],
            "hyvee_login_age_days": hyvee_connection.login_age_days(),
            "monarch_steps": service.MONARCH_STEPS,
            "hyvee_fix": hyvee_connection.LOGIN_FIX.format(repo="<repo>")}
