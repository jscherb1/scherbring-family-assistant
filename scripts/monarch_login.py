#!/usr/bin/env python3
"""Monarch cookie login with visible, safe diagnostics.

Run with the vendored venv (connection_refresh.py does this):
    vendor/monarch-mcp-server/.venv/bin/python scripts/monarch_login.py

Unlike the vendored login_setup.py, the paste is NOT hidden: it is read with input() so the
terminal shows it, then a masked report is printed (cookie names, lengths, first/last chars
only; never full values) and any failure prints the full exception, HTTP status and body.
"""

from __future__ import annotations

import asyncio
import re
import sys
import traceback
from pathlib import Path

VENDOR = Path(__file__).resolve().parent.parent / "vendor" / "monarch-mcp-server"
sys.path.insert(0, str(VENDOR / "src"))

from monarch_mcp_server.monarch_auth import login_with_browser_cookies  # noqa: E402
from monarch_mcp_server.secure_session import secure_session  # noqa: E402

REQUIRED = ("session_id", "csrftoken")


def mask(v: str) -> str:
    return v if len(v) <= 8 else f"{v[:3]}...{v[-3:]}"


def clean(raw: str) -> tuple[str, list[str]]:
    """Normalise a paste; return (cookie_string, notes about what was fixed)."""
    notes = []
    s = raw.strip()
    if "\n" in s or "\r" in s:
        s = " ".join(s.split())
        notes.append("paste contained line breaks (joined them)")
    if s[:1] in "\"'" and s[-1:] == s[:1]:
        s = s[1:-1].strip()
        notes.append("removed wrapping quotes")
    m = re.match(r"(?i)^(-H\s+)?['\"]?cookie:\s*", s)
    if m:
        s = s[m.end():].rstrip("'\"")
        notes.append("removed leading 'cookie:' label")
    return s, notes


def report(s: str) -> dict[str, str]:
    cookies = {}
    for pair in s.split(";"):
        pair = pair.strip()
        if "=" in pair:
            k, _, v = pair.partition("=")
            cookies[k.strip()] = v.strip()
    print(f"\nReceived {len(s)} characters, {len(cookies)} cookies:")
    for k, v in cookies.items():
        star = "  <-- required" if k in REQUIRED else ""
        print(f"  {k:<28} len={len(v):<4} {mask(v)}{star}")
    for k in REQUIRED:
        if k not in cookies:
            print(f"  !! MISSING required cookie: {k}")
    if "cf_clearance" in cookies or "__cf_bm" in cookies:
        print("  note: cf_* cookies are Cloudflare browser-bound; if the server returns 403, see below.")
    return cookies


async def run() -> int:
    print("Paste the Cookie header value (visible), then press Enter.")
    print("(A very long line is normal. If nothing appears, paste with Ctrl+Shift+V.)\n")
    raw = input("Cookie: ")
    s, notes = clean(raw)
    for n in notes:
        print(f"  fixed: {n}")
    if not s:
        print("Nothing received.")
        return 1
    cookies = report(s)
    if any(k not in cookies for k in REQUIRED):
        print("\nCannot continue: copy the full 'cookie:' request header (not the Response headers).")
        return 1
    print("\nTrying cookie login...")
    try:
        mm = await login_with_browser_cookies(s)
        accounts = await mm.get_accounts()
        n = len(accounts.get("accounts", [])) if isinstance(accounts, dict) else "?"
        print(f"Cookie login OK, {n} accounts.")
    except Exception as e:  # noqa: BLE001
        print(f"\nLOGIN FAILED: {type(e).__name__}: {e}")
        for attr in ("status", "status_code", "message", "headers"):
            if hasattr(e, attr):
                print(f"  {attr}: {str(getattr(e, attr))[:500]}")
        resp = getattr(e, "response", None)
        if resp is not None:
            print(f"  response status: {getattr(resp, 'status', getattr(resp, 'status_code', '?'))}")
            body = getattr(resp, "text", None)
            if callable(body):
                try:
                    body = await body()
                except Exception:  # noqa: BLE001
                    body = None
            if body:
                print(f"  response body: {str(body)[:500]}")
        print("\nTraceback:")
        traceback.print_exc()
        print("\nHints: 401 = cookie expired/incomplete (log out and back in on app.monarch.com, "
              "re-copy). 403 / 'Just a moment' = Cloudflare rejected the browser-bound cf_* cookies.")
        return 1
    try:
        secure_session.delete_token()
        secure_session.save_authenticated_session(mm)
        print("Session saved.")
    except Exception as e:  # noqa: BLE001
        print(f"Could not save session: {type(e).__name__}: {e}")
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
