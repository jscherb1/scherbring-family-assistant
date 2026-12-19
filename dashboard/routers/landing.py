"""Customizable landing page: widget frames for "/", the ⚙ gear editor, customize mode, pin buttons, /api/landing*.

Layouts, widgets and option validation all live in the shared service scripts/landing.py (via data/landing.py),
the same code the `landing` subagent's CLI runs. Every write route calls the service directly and is guarded by
the same-origin check the ask box uses. Widget bodies are drawn by dashboard/widgets/registry.py.

htmx requests get partials back (a re-rendered widget, or the pin confirmation); plain form posts get a 303
back to where they came from, so everything also works without JavaScript.
"""
from __future__ import annotations

from itertools import groupby
from urllib.parse import quote, urlparse

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from markupsafe import Markup

from ..data import common
from ..data import landing as data
from ..web import templates
from ..widgets import registry
from .ask import _same_origin

router = APIRouter()
service = data.service
RESERVED = {"widget", "next", "pin", "layout"}


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------


def make_ctx(*, sent=False, ask_error="", edit=False) -> registry.Ctx:
    return registry.Ctx(templates.env, sent=sent, ask_error=ask_error, edit=edit)


def gear_form(w, *, edit=False, error=None) -> Markup:
    spec = service.catalog_data.WIDGETS.get(w["widget"], {"title": w["widget"], "options": {}, "sizes": [w["size"]]})
    open_href = registry.open_on_page_href(w) if spec.get("options") and spec.get("href", "/") not in ("/", "/#attention") else None
    return Markup(templates.env.get_template("widgets/_gear_form.html").render(
        w=w, spec=spec, edit=edit, error=error, open_href=open_href, size_labels=service.catalog_data.SIZE_LABELS))


def frame(w, ctx, *, first=False, last=False, gear=False, error=None) -> Markup:
    part = registry.render(w, ctx)
    editable = not str(w["id"]).startswith("default-")
    return Markup(templates.env.get_template("widgets/_frame.html").render(
        w=w, part=part, edit=ctx.edit, editable=editable, first=first, last=last,
        gear_form=gear_form(w, edit=ctx.edit, error=error) if gear and editable else None))


def build_frames(layout, ctx, *, gear_id=None) -> list[Markup]:
    if "error" in layout:
        return []
    ws = layout["widgets"]
    return [frame(w, ctx, first=i == 0, last=i == len(ws) - 1, gear=w["id"] == gear_id) for i, w in enumerate(ws)]


def catalog_groups():
    items = sorted(data.get_catalog().items(), key=lambda kv: kv[1]["group"])
    order = ["Today", "Me", "Training", "Wellness", "Money", "Home"]
    groups = [(g, list(it)) for g, it in groupby(items, key=lambda kv: kv[1]["group"])]
    return sorted(groups, key=lambda g: order.index(g[0]) if g[0] in order else 99)


def landing_context(request: Request, *, sent=False, ask_error="", edit=False, gear="", error=""):
    """Everything today/index.html needs; used by "/" in routers/home_summary.py."""
    ctx = make_ctx(sent=sent, ask_error=ask_error, edit=edit)
    layout = data.get_layout()
    today = ctx.today
    return {
        "data": today if "error" not in today else {"date": None, "freshness": []},
        "layout": layout, "frames": build_frames(layout, ctx, gear_id=gear or None),
        "layouts": data.get_layouts() if edit else [], "edit": edit, "error": error,
        "catalog_groups": catalog_groups() if edit else [],
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _is_htmx(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


def _guard(request: Request):
    if not _same_origin(request):
        raise HTTPException(403, "cross-origin request blocked")


def _safe_next(value: str | None, default: str = "/") -> str:
    """Only same-site relative paths, never an open redirect."""
    if not value or not value.startswith("/") or value.startswith("//") or urlparse(value).netloc:
        return default
    return value


def _back(next_url: str, error: str | None = None) -> RedirectResponse:
    if error:
        path, _, frag = next_url.partition("#")
        sep = "&" if "?" in path else "?"
        next_url = f"{path}{sep}error={quote(error)}" + (f"#{frag}" if frag else "")
    return RedirectResponse(next_url, status_code=303)


def _form_options(form, spec) -> dict:
    """Options from the gear form: opt_<key> fields. A multi with nothing ticked means [] (has_<key> marks that
    the field was on the form); an enum missing from the post keeps its current value."""
    opts = {}
    for key, opt in spec["options"].items():
        if opt["type"] == "multi":
            if form.get(f"has_{key}"):
                opts[key] = form.getlist(f"opt_{key}")
        elif f"opt_{key}" in form:
            opts[key] = form.get(f"opt_{key}")
    return opts


# ---------------------------------------------------------------------------
# widget routes
# ---------------------------------------------------------------------------


@router.get("/landing/widgets/{widget_id}/edit", include_in_schema=False)
def edit_form(widget_id: str, edit: int = 0):
    w = data.get_widget(widget_id)
    if "error" in w:
        raise HTTPException(404, w["error"])
    return HTMLResponse(gear_form(w, edit=bool(edit)))


@router.post("/landing/widgets/{widget_id}", include_in_schema=False)
async def widget_action(request: Request, widget_id: str):
    _guard(request)
    form = await request.form()
    action = form.get("action", "update")
    edit = bool(form.get("edit"))
    next_url = _safe_next(form.get("next"), f"/#w-{widget_id}")
    db = common.db_path()
    try:
        if action == "remove":
            service.remove_widget(widget_id, db_path=db)
            return HTMLResponse("") if _is_htmx(request) else _back(next_url.split("#")[0] or "/")
        if action in ("up", "down", "top", "bottom"):
            service.move_widget(widget_id, direction=action, db_path=db)
            return _back(next_url)
        if action != "update":
            raise service.LandingError(f"unknown action {action!r}", 2)
        cur = service.get_widget(widget_id, db_path=db)
        spec = service.catalog_data.WIDGETS.get(cur["widget"])
        if not spec:
            raise service.LandingError(f"unknown widget type {cur['widget']!r}; remove it instead", 2)
        kw = {"options": _form_options(form, spec)}
        if form.get("size"):
            kw["size"] = form.get("size")
        if "title" in form:
            kw["title"] = form.get("title", "")
        w = service.update_widget(widget_id, **kw, db_path=db)
    except service.LandingError as exc:
        if exc.code == 1:
            if _is_htmx(request):
                return HTMLResponse("")
            return _back("/", exc.message)
        if _is_htmx(request) and action == "update":
            cur = data.get_widget(widget_id)
            return HTMLResponse(frame(cur, make_ctx(edit=edit), gear=True, error=exc.message))
        return _back(next_url, exc.message)
    if _is_htmx(request):
        lay = data.get_layout(w["layout_id"])
        ids = [x["id"] for x in lay.get("widgets", [])]
        i = ids.index(w["id"]) if w["id"] in ids else 0
        return HTMLResponse(frame(w, make_ctx(edit=edit), first=i == 0, last=i == len(ids) - 1))
    return _back(next_url)


@router.post("/landing/widgets", include_in_schema=False)
async def widget_add(request: Request):
    _guard(request)
    form = await request.form()
    try:
        w = service.add_widget(form.get("widget", ""), layout=form.get("layout") or None, db_path=common.db_path())
    except service.LandingError as exc:
        return _back("/?edit=1", exc.message)
    spec = service.catalog_data.WIDGETS[w["widget"]]
    # Open its gear straight away when it has settings, so miles vs time etc. is one more tap.
    gear = f"&gear={w['id']}" if spec["options"] else ""
    return RedirectResponse(f"/?edit=1{gear}#w-{w['id']}", status_code=303)


@router.post("/landing/pin", include_in_schema=False)
async def pin(request: Request):
    _guard(request)
    form = await request.form()
    widget = form.get("widget", "")
    next_url = _safe_next(form.get("next"), "/")
    params = {k: form.getlist(k) for k in form.keys() if k not in RESERVED}
    try:
        res = service.pin(widget, params, layout=form.get("layout") or None, widget_id=form.get("pin") or None,
                          db_path=common.db_path())
    except service.LandingError as exc:
        if _is_htmx(request):
            return HTMLResponse(f'<span class="w-pin-done err" role="alert">{Markup.escape(exc.message)}</span>')
        return _back(next_url, exc.message)
    w = res["widget"]
    if _is_htmx(request):
        lay = data.get_layout(w["layout_id"])
        return HTMLResponse(templates.env.get_template("widgets/_pinned.html").render(
            w=w, updated=res["updated"], note=res["note"], layout_name=lay.get("name", "landing page")))
    return RedirectResponse(f"/#w-{w['id']}" if res["updated"] else next_url, status_code=303)


# ---------------------------------------------------------------------------
# layout routes
# ---------------------------------------------------------------------------


@router.post("/landing/layouts", include_in_schema=False)
async def layout_create(request: Request):
    _guard(request)
    form = await request.form()
    try:
        service.create_layout(form.get("name", ""), copy_from=form.get("copy_from") or None, activate=True,
                              db_path=common.db_path())
    except service.LandingError as exc:
        return _back("/?edit=1", exc.message)
    return RedirectResponse("/?edit=1", status_code=303)


@router.post("/landing/layouts/switch", include_in_schema=False)
async def layout_switch(request: Request):
    _guard(request)
    form = await request.form()
    try:
        service.activate_layout(form.get("layout", ""), db_path=common.db_path())
    except service.LandingError as exc:
        return _back("/?edit=1", exc.message)
    return RedirectResponse("/?edit=1", status_code=303)


@router.post("/landing/layouts/{layout_id}", include_in_schema=False)
async def layout_action(request: Request, layout_id: str):
    _guard(request)
    form = await request.form()
    action = form.get("action", "")
    db = common.db_path()
    try:
        if action == "activate":
            service.activate_layout(layout_id, db_path=db)
        elif action == "rename":
            service.rename_layout(layout_id, form.get("name", ""), db_path=db)
        elif action == "delete":
            service.delete_layout(layout_id, db_path=db)
        else:
            raise service.LandingError(f"unknown action {action!r}", 2)
    except service.LandingError as exc:
        return _back("/?edit=1", exc.message)
    return RedirectResponse("/?edit=1", status_code=303)


# ---------------------------------------------------------------------------
# JSON twins (service output unchanged)
# ---------------------------------------------------------------------------


def _api(result):
    if isinstance(result, dict) and "error" in result:
        return JSONResponse(result, status_code=404 if result.get("code") == 1 else 400)
    return result


@router.get("/api/landing")
def api_landing():
    return _api(data.get_page())


@router.get("/api/landing/catalog")
def api_catalog():
    return data.get_catalog()


@router.get("/api/landing/layouts")
def api_layouts():
    return data.get_layouts()
