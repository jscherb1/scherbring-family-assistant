#!/usr/bin/env python3
"""Remote re-authentication CLI for agents (thin wrapper over scripts/reauth.py).

Usage:
    python scripts/reauth_store.py start drive
    python scripts/reauth_store.py complete drive "<pasted http://localhost/callback?code=... address>"
    python scripts/reauth_store.py verify drive
    python scripts/reauth_store.py recheck monarch   # real read, refresh statuses, quick sync
    python scripts/reauth_store.py recheck claude    # one tiny real model call, refresh the status
    python scripts/reauth_store.py mark-login claude # after a sign-in done by hand: check it, restart the reminder clock

Signing in to Claude itself is done on the dashboard Reconnect page or with the Claude Login desktop shortcut.

JSON on stdout. Errors are {"error": ...} on stderr; exit 1 = not possible right now, 2 = bad input.
"""

from __future__ import annotations

import argparse
import json
import sys

import claude_login
import reauth


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("start", "verify"):
        sub.add_parser(name).add_argument("system")
    sub.add_parser("recheck").add_argument("system")
    sub.add_parser("mark-login").add_argument("system")
    c = sub.add_parser("complete")
    c.add_argument("system")
    c.add_argument("pasted")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "start":
            out = reauth.start(a.system)
        elif a.cmd == "complete":
            out = reauth.complete(a.system, a.pasted)
        elif a.cmd == "recheck":
            if a.system not in ("monarch", "claude"):
                raise reauth.ReauthError("recheck supports: monarch, claude")
            out = reauth.recheck_monarch() if a.system == "monarch" else claude_login.recheck()
        elif a.cmd == "mark-login":
            if a.system != "claude":
                raise reauth.ReauthError("mark-login supports: claude")
            out = claude_login.mark_login()
        else:
            out = reauth.verify(a.system)
    except (reauth.ReauthError, claude_login.LoginError) as e:
        print(json.dumps({"error": e.message}), file=sys.stderr)
        return e.code
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
