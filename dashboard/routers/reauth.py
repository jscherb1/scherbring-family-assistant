"""Reconnect: re-authenticate an expired Claude or Google Drive login from any device, phone included (paste-the-code
flow). Hy-Vee is shown read-only here: it signs in only through the desktop "Hy-Vee Login" shortcut.
All logic is in the shared services (see ..data.reauth). Writes use the same-origin guard from ask.py.
"""
from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse

from ..data import reauth as data
from ..web import render
from .ask import _same_origin

router = APIRouter()


def _blocked(request: Request):
    if not _same_origin(request):
        return JSONResponse({"error": "Blocked: the request didn't come from this site."}, status_code=403)
    return None


@router.get("/reconnect", include_in_schema=False)
def reconnect_page(request: Request):
    return render(request, "reauth/index.html", "health", "reconnect", "Reconnect", data=data.get_status(),
                  drive=None, error=None, ok=None)


@router.post("/reconnect/drive/start", include_in_schema=False)
def drive_start(request: Request):
    if (b := _blocked(request)):
        return b
    try:
        drive = data.service.start("drive")
        err = None
    except data.ReauthError as e:
        drive, err = None, e.message
    return render(request, "reauth/index.html", "health", "reconnect", "Reconnect", data=data.get_status(),
                  drive=drive, error=err, ok=None)


@router.post("/reconnect/drive/complete", include_in_schema=False)
def drive_complete(request: Request, pasted: str = Form("")):
    if (b := _blocked(request)):
        return b
    try:
        data.service.complete("drive", pasted)
        res = data.service.verify("drive", db_path=data.common.db_path())
        ok = "Google Drive is reconnected." if res["ok"] else "Saved, but Drive still looks unhealthy. Try again."
        err = None if res["ok"] else ok
        ok = ok if res["ok"] else None
    except data.ReauthError as e:
        ok, err = None, e.message
    return render(request, "reauth/index.html", "health", "reconnect", "Reconnect", data=data.get_status(),
                  drive=None, error=err, ok=ok)


@router.post("/reconnect/monarch/recheck", include_in_schema=False)
def monarch_recheck(request: Request):
    if (b := _blocked(request)):
        return b
    res = data.recheck_monarch()
    if res["ok"]:
        ok = "Monarch is working" + (f"; quick sync: {res['synced']}." if res["synced"] else ".")
        err = None
    else:
        ok, err = None, f"Monarch still looks {res['detail']}. Run the Monarch Login shortcut, then re-check."
    return render(request, "reauth/index.html", "health", "reconnect", "Reconnect", data=data.get_status(),
                  drive=None, error=err, ok=ok)


def _claude_page(request: Request, *, claude=None, error=None, ok=None):
    return render(request, "reauth/index.html", "health", "reconnect", "Reconnect", data=data.get_status(),
                  drive=None, claude=claude, error=error, ok=ok)


@router.post("/reconnect/claude/start", include_in_schema=False)
def claude_start(request: Request):
    if (b := _blocked(request)):
        return b
    try:
        return _claude_page(request, claude=data.claude_login.start_login())
    except data.LoginError as e:
        return _claude_page(request, error=e.message)


@router.post("/reconnect/claude/complete", include_in_schema=False)
def claude_complete(request: Request, code: str = Form("")):
    if (b := _blocked(request)):
        return b
    try:
        res = data.claude_login.finish_login(code, db_path=data.common.db_path())
    except data.LoginError as e:
        return _claude_page(request, error=e.message)
    if res["ok"]:
        return _claude_page(request, ok="Claude is signed in again and working.")
    return _claude_page(request, error="Signed in, but a test call didn't confirm it yet. Press Re-check now in a minute.")


@router.post("/reconnect/claude/recheck", include_in_schema=False)
def claude_recheck(request: Request):
    if (b := _blocked(request)):
        return b
    res = data.claude_login.recheck(db_path=data.common.db_path())
    if res["ok"]:
        return _claude_page(request, ok="Claude is working.")
    return _claude_page(request, error=f"Claude: {res['detail']}.")
