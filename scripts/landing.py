"""Customizable landing page: the single shared service.

Zero-dependency (Python stdlib only), same SQLite file as state_store.py (state/agent_results.db, schema in
state/schema.sql: landing_layout, landing_widget).

The landing page ("/") is an arrangement of reusable widgets. The user keeps any number of named layouts
("Default", "Race week", ...) and exactly one is active. Each layout holds an ordered list of widgets, each with
a size and its own options. What widgets exist and which options they take is the catalog
(scripts/landing_catalog.py); every write is validated against it here.

Both front ends are thin wrappers over this module:
  - scripts/landing_store.py      the CLI the `landing` subagent runs
  - dashboard/routers/landing.py  the pin buttons, the gear editor and customize mode, plus /api/landing*

Every function takes an optional `db_path`. Failures raise LandingError with a CLI-style code:
1 = not found, 2 = bad input.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import uuid
from datetime import date, datetime
from pathlib import Path

import landing_catalog as catalog_data

REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "state" / "agent_results.db"
SCHEMA_PATH = REPO_ROOT / "state" / "schema.sql"

SIZES = catalog_data.SIZES
_UNSET = object()


class LandingError(Exception):
    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.message = message
        self.code = code


# ---------------------------------------------------------------------------
# plumbing
# ---------------------------------------------------------------------------


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return conn


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _new_id() -> str:
    return uuid.uuid4().hex


# ---------------------------------------------------------------------------
# catalog and options
# ---------------------------------------------------------------------------


def catalog() -> dict:
    """Every widget type with its title, group, source page, sizes and option schema."""
    return copy.deepcopy(catalog_data.WIDGETS)


def _spec(widget: str) -> dict:
    spec = catalog_data.WIDGETS.get(widget)
    if not spec:
        raise LandingError(f"unknown widget {widget!r}; see `landing_store.py catalog`", 2)
    return spec


def _values(opt: dict) -> list[str]:
    return [str(v) for v, _ in opt["values"]]


def _as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    out: list[str] = []
    for v in value:
        out += _as_list(str(v))
    return out


def validate_options(widget: str, options: dict | None, *, base: dict | None = None) -> dict:
    """Return the widget's complete, normalized options. `options` may be partial: missing keys come from
    `base` (the widget's current options, for edits) and then the catalog defaults. Unknown keys and values
    outside the catalog raise LandingError(code 2)."""
    spec = _spec(widget)
    schema = spec["options"]
    options = dict(options or {})
    unknown = sorted(set(options) - set(schema))
    if unknown:
        known = ", ".join(schema) or "none"
        raise LandingError(f"{widget} has no option {unknown[0]!r} (options: {known})", 2)
    out = {}
    for key, opt in schema.items():
        if key in options:
            raw = options[key]
        elif base and key in base:
            raw = base[key]
        else:
            raw = opt["default"]
        allowed = _values(opt)
        if opt["type"] == "multi":
            vals = _as_list(raw)
            bad = [v for v in vals if v not in allowed]
            if bad:
                raise LandingError(f"{key}={bad[0]!r} is not valid for {widget}; use any of {', '.join(allowed)}", 2)
            out[key] = [v for v in allowed if v in vals]  # catalog order, no duplicates
        else:
            val = "" if raw is None else str(raw)
            if val not in allowed:
                shown = ", ".join(a if a else '"" (default)' for a in allowed)
                raise LandingError(f"{key}={val!r} is not valid for {widget}; use one of {shown}", 2)
            out[key] = val
    return out


def _check_size(widget: str, size: str | None) -> str:
    spec = _spec(widget)
    size = size or spec["size"]
    if size not in spec["sizes"]:
        raise LandingError(f"size {size!r} is not allowed for {widget}; use one of {', '.join(spec['sizes'])}", 2)
    return size


def options_from_query(widget: str, params: dict) -> tuple[dict, str | None]:
    """Turn a source page's query params into this widget's options (for pin buttons).

    `params` maps name -> value or list of values. Keys the widget doesn't take are ignored. A custom
    start/end date window becomes the nearest rolling preset (see the catalog's `date_range`), so the pinned
    widget keeps moving with time; the note says so. Returns (options, note)."""
    spec = _spec(widget)
    schema = spec["options"]
    picked: dict = {}
    for key, opt in schema.items():
        if key not in params:
            continue
        raw = params[key]
        if opt["type"] == "multi":
            picked[key] = _as_list(raw)
        else:
            picked[key] = raw[0] if isinstance(raw, (list, tuple)) and raw else ("" if isinstance(raw, (list, tuple)) else raw)
    note = None
    dr = spec.get("date_range")
    first = lambda k: (params.get(k)[0] if isinstance(params.get(k), (list, tuple)) and params.get(k)  # noqa: E731
                       else params.get(k)) or ""
    start, end = first("start"), first("end")
    if dr and (start or end):
        try:
            s = date.fromisoformat(start) if start else None
            e = date.fromisoformat(end) if end else date.today()
            days = (e - s).days + 1 if s else dr["presets"][0]
        except ValueError:
            raise LandingError("start/end must be YYYY-MM-DD dates", 2) from None
        nearest = min(dr["presets"], key=lambda p: abs(p - days))
        picked[dr["option"]] = str(nearest)
        note = (f"Custom dates were pinned as a rolling {nearest}-day window so the widget stays current.")
    return validate_options(widget, picked), note


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------


def _widget_row(r: sqlite3.Row) -> dict:
    spec = catalog_data.WIDGETS.get(r["widget"], {})
    try:
        opts = json.loads(r["options"] or "{}")
    except json.JSONDecodeError:
        opts = {}
    return {"id": r["id"], "layout_id": r["layout_id"], "widget": r["widget"], "options": opts,
            "size": r["size"], "position": r["position"], "title": r["title"],
            "display_title": r["title"] or spec.get("title", r["widget"]),
            "known": r["widget"] in catalog_data.WIDGETS,
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def _layout_dict(conn, row) -> dict:
    widgets = [_widget_row(w) for w in conn.execute(
        "SELECT * FROM landing_widget WHERE layout_id = ? ORDER BY position, created_at", (row["id"],))]
    return {"id": row["id"], "name": row["name"], "active": bool(row["is_active"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"], "widgets": widgets}


def _seed_default(conn) -> None:
    if conn.execute("SELECT 1 FROM landing_layout LIMIT 1").fetchone():
        return
    now = _now_iso()
    lid = _new_id()
    conn.execute("INSERT INTO landing_layout (id, name, is_active, created_at, updated_at) VALUES (?,?,1,?,?)",
                 (lid, catalog_data.DEFAULT_LAYOUT_NAME, now, now))
    for pos, (widget, size) in enumerate(catalog_data.DEFAULT_WIDGETS):
        conn.execute("INSERT INTO landing_widget (id, layout_id, widget, options, size, position, title, created_at, "
                     "updated_at) VALUES (?,?,?,?,?,?,NULL,?,?)",
                     (_new_id(), lid, widget, json.dumps(validate_options(widget, {})), size, pos, now, now))
    conn.commit()


def ensure_default(*, db_path=None) -> None:
    """Seed the "Default" layout (today's page as it was) when no layout exists yet."""
    conn = connect(db_path)
    try:
        _seed_default(conn)
    finally:
        conn.close()


def default_preview() -> dict:
    """The default layout without touching the database (for a page rendered before the DB exists)."""
    widgets = []
    for pos, (widget, size) in enumerate(catalog_data.DEFAULT_WIDGETS):
        widgets.append({"id": f"default-{pos}", "layout_id": None, "widget": widget,
                        "options": validate_options(widget, {}), "size": size, "position": pos, "title": None,
                        "display_title": catalog_data.WIDGETS[widget]["title"], "known": True,
                        "created_at": None, "updated_at": None})
    return {"id": None, "name": catalog_data.DEFAULT_LAYOUT_NAME, "active": True, "created_at": None,
            "updated_at": None, "widgets": widgets}


def _resolve_layout(conn, ref: str | None) -> sqlite3.Row:
    """A layout by id or (case-insensitive) name; None = the active one."""
    _seed_default(conn)
    if ref is None or ref == "":
        row = conn.execute("SELECT * FROM landing_layout WHERE is_active = 1").fetchone()
        if not row:  # defensive: make the oldest active
            row = conn.execute("SELECT * FROM landing_layout ORDER BY created_at LIMIT 1").fetchone()
            conn.execute("UPDATE landing_layout SET is_active = 1 WHERE id = ?", (row["id"],))
            conn.commit()
        return row
    row = conn.execute("SELECT * FROM landing_layout WHERE id = ? OR name = ? COLLATE NOCASE",
                       (ref, ref)).fetchone()
    if not row:
        raise LandingError(f"no layout {ref!r}", 1)
    return row


def list_layouts(*, db_path=None) -> list[dict]:
    """Every layout (without widgets), active one flagged, in creation order."""
    conn = connect(db_path)
    try:
        _seed_default(conn)
        rows = conn.execute(
            "SELECT l.*, (SELECT COUNT(*) FROM landing_widget w WHERE w.layout_id = l.id) AS n "
            "FROM landing_layout l ORDER BY l.created_at, l.name").fetchall()
        return [{"id": r["id"], "name": r["name"], "active": bool(r["is_active"]), "widget_count": r["n"],
                 "created_at": r["created_at"], "updated_at": r["updated_at"]} for r in rows]
    finally:
        conn.close()


def get_layout(ref: str | None = None, *, db_path=None) -> dict:
    """One layout with its ordered widgets (ref = id or name; None = the active layout)."""
    conn = connect(db_path)
    try:
        return _layout_dict(conn, _resolve_layout(conn, ref))
    finally:
        conn.close()


def get_widget(widget_id: str, *, db_path=None) -> dict:
    conn = connect(db_path)
    try:
        r = conn.execute("SELECT * FROM landing_widget WHERE id = ?", (widget_id,)).fetchone()
        if not r:
            raise LandingError(f"no widget {widget_id!r}", 1)
        return _widget_row(r)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# layouts
# ---------------------------------------------------------------------------


def _clean_name(name: str | None) -> str:
    name = (name or "").strip()
    if not name:
        raise LandingError("layout name is required", 2)
    if len(name) > 60:
        raise LandingError("layout name must be 60 characters or fewer", 2)
    return name


def _name_taken(conn, name: str, except_id: str | None = None) -> bool:
    row = conn.execute("SELECT id FROM landing_layout WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
    return bool(row) and row["id"] != except_id


def create_layout(name: str, *, copy_from: str | None = None, activate: bool = False, db_path=None) -> dict:
    """A new layout, empty or a copy of another layout's widgets. Only becomes active when asked."""
    name = _clean_name(name)
    conn = connect(db_path)
    try:
        _seed_default(conn)
        if _name_taken(conn, name):
            raise LandingError(f"a layout named {name!r} already exists", 2)
        src = _resolve_layout(conn, copy_from) if copy_from else None
        now = _now_iso()
        lid = _new_id()
        conn.execute("INSERT INTO landing_layout (id, name, is_active, created_at, updated_at) VALUES (?,?,0,?,?)",
                     (lid, name, now, now))
        if src is not None:
            for w in conn.execute("SELECT * FROM landing_widget WHERE layout_id = ? ORDER BY position",
                                  (src["id"],)).fetchall():
                conn.execute("INSERT INTO landing_widget (id, layout_id, widget, options, size, position, title, "
                             "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                             (_new_id(), lid, w["widget"], w["options"], w["size"], w["position"], w["title"], now, now))
        if activate:
            conn.execute("UPDATE landing_layout SET is_active = CASE WHEN id = ? THEN 1 ELSE 0 END", (lid,))
        conn.commit()
        return _layout_dict(conn, conn.execute("SELECT * FROM landing_layout WHERE id = ?", (lid,)).fetchone())
    finally:
        conn.close()


def rename_layout(ref: str, name: str, *, db_path=None) -> dict:
    name = _clean_name(name)
    conn = connect(db_path)
    try:
        row = _resolve_layout(conn, ref)
        if _name_taken(conn, name, except_id=row["id"]):
            raise LandingError(f"a layout named {name!r} already exists", 2)
        conn.execute("UPDATE landing_layout SET name = ?, updated_at = ? WHERE id = ?", (name, _now_iso(), row["id"]))
        conn.commit()
        return _layout_dict(conn, conn.execute("SELECT * FROM landing_layout WHERE id = ?", (row["id"],)).fetchone())
    finally:
        conn.close()


def activate_layout(ref: str, *, db_path=None) -> dict:
    """Make this the layout "/" shows. Exactly one layout is active at a time."""
    conn = connect(db_path)
    try:
        row = _resolve_layout(conn, ref)
        conn.execute("UPDATE landing_layout SET is_active = CASE WHEN id = ? THEN 1 ELSE 0 END", (row["id"],))
        conn.commit()
        return _layout_dict(conn, conn.execute("SELECT * FROM landing_layout WHERE id = ?", (row["id"],)).fetchone())
    finally:
        conn.close()


def delete_layout(ref: str, *, db_path=None) -> dict:
    """Delete a layout and its widgets. The last layout can't be deleted; deleting the active one activates the
    oldest remaining layout. Returns {"deleted": name, "active": <name now active>}."""
    conn = connect(db_path)
    try:
        row = _resolve_layout(conn, ref)
        if conn.execute("SELECT COUNT(*) FROM landing_layout").fetchone()[0] <= 1:
            raise LandingError("can't delete the only layout; create another one first", 2)
        conn.execute("DELETE FROM landing_widget WHERE layout_id = ?", (row["id"],))
        conn.execute("DELETE FROM landing_layout WHERE id = ?", (row["id"],))
        if row["is_active"]:
            nxt = conn.execute("SELECT id FROM landing_layout ORDER BY created_at LIMIT 1").fetchone()
            conn.execute("UPDATE landing_layout SET is_active = 1 WHERE id = ?", (nxt["id"],))
        conn.commit()
        active = conn.execute("SELECT name FROM landing_layout WHERE is_active = 1").fetchone()
        return {"deleted": row["name"], "active": active["name"] if active else None}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# widgets
# ---------------------------------------------------------------------------


def _renumber(conn, layout_id: str, order: list[str]) -> None:
    now = _now_iso()
    for pos, wid in enumerate(order):
        conn.execute("UPDATE landing_widget SET position = ?, updated_at = CASE WHEN position = ? THEN updated_at "
                     "ELSE ? END WHERE id = ?", (pos, pos, now, wid))


def _order(conn, layout_id: str) -> list[str]:
    return [r["id"] for r in conn.execute(
        "SELECT id FROM landing_widget WHERE layout_id = ? ORDER BY position, created_at", (layout_id,))]


def _clean_title(title) -> str | None:
    title = (title or "").strip()
    if len(title) > 80:
        raise LandingError("title must be 80 characters or fewer", 2)
    return title or None


def add_widget(widget: str, options: dict | None = None, *, size: str | None = None, layout: str | None = None,
               position: int | None = None, title: str | None = None, db_path=None) -> dict:
    """Add a widget to a layout (default: the active one) at `position` (default: the end)."""
    opts = validate_options(widget, options)
    size = _check_size(widget, size)
    title = _clean_title(title)
    conn = connect(db_path)
    try:
        row = _resolve_layout(conn, layout)
        order = _order(conn, row["id"])
        if position is None or position > len(order):
            position = len(order)
        if position < 0:
            raise LandingError("position must be 0 or more", 2)
        now = _now_iso()
        wid = _new_id()
        conn.execute("INSERT INTO landing_widget (id, layout_id, widget, options, size, position, title, created_at, "
                     "updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (wid, row["id"], widget, json.dumps(opts), size, position, title, now, now))
        order.insert(position, wid)
        _renumber(conn, row["id"], order)
        conn.execute("UPDATE landing_layout SET updated_at = ? WHERE id = ?", (now, row["id"]))
        conn.commit()
        return _widget_row(conn.execute("SELECT * FROM landing_widget WHERE id = ?", (wid,)).fetchone())
    finally:
        conn.close()


def update_widget(widget_id: str, *, options=_UNSET, size=_UNSET, title=_UNSET, db_path=None) -> dict:
    """Change a widget's options (partial: keys not given keep their current value), size and/or title.
    title="" clears an override back to the catalog title."""
    conn = connect(db_path)
    try:
        r = conn.execute("SELECT * FROM landing_widget WHERE id = ?", (widget_id,)).fetchone()
        if not r:
            raise LandingError(f"no widget {widget_id!r}", 1)
        cur = _widget_row(r)
        fields = {}
        if options is not _UNSET:
            fields["options"] = json.dumps(validate_options(r["widget"], options, base=cur["options"]))
        if size is not _UNSET:
            fields["size"] = _check_size(r["widget"], size)
        if title is not _UNSET:
            fields["title"] = _clean_title(title)
        if fields:
            fields["updated_at"] = _now_iso()
            conn.execute(f"UPDATE landing_widget SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                         (*fields.values(), widget_id))
            conn.commit()
        return _widget_row(conn.execute("SELECT * FROM landing_widget WHERE id = ?", (widget_id,)).fetchone())
    finally:
        conn.close()


def move_widget(widget_id: str, *, to: int | None = None, direction: str | None = None, db_path=None) -> dict:
    """Move a widget to position `to` (0 = top) or one step `direction` = up|down|top|bottom."""
    if (to is None) == (direction is None):
        raise LandingError("give either a position or a direction (up, down, top, bottom)", 2)
    conn = connect(db_path)
    try:
        r = conn.execute("SELECT * FROM landing_widget WHERE id = ?", (widget_id,)).fetchone()
        if not r:
            raise LandingError(f"no widget {widget_id!r}", 1)
        order = _order(conn, r["layout_id"])
        i = order.index(widget_id)
        if direction is not None:
            steps = {"up": i - 1, "down": i + 1, "top": 0, "bottom": len(order) - 1}
            if direction not in steps:
                raise LandingError("direction must be up, down, top or bottom", 2)
            to = steps[direction]
        if to < 0:
            raise LandingError("position must be 0 or more", 2)
        to = min(to, len(order) - 1)
        order.pop(i)
        order.insert(to, widget_id)
        _renumber(conn, r["layout_id"], order)
        conn.commit()
        return _widget_row(conn.execute("SELECT * FROM landing_widget WHERE id = ?", (widget_id,)).fetchone())
    finally:
        conn.close()


def remove_widget(widget_id: str, *, db_path=None) -> dict:
    conn = connect(db_path)
    try:
        r = conn.execute("SELECT * FROM landing_widget WHERE id = ?", (widget_id,)).fetchone()
        if not r:
            raise LandingError(f"no widget {widget_id!r}", 1)
        conn.execute("DELETE FROM landing_widget WHERE id = ?", (widget_id,))
        _renumber(conn, r["layout_id"], _order(conn, r["layout_id"]))
        conn.commit()
        return {"removed": widget_id, "widget": r["widget"]}
    finally:
        conn.close()


def pin(widget: str, params: dict, *, layout: str | None = None, widget_id: str | None = None,
        db_path=None) -> dict:
    """What a section page's pin button does: options from the page's query params, then add a new widget to
    `layout` (default: active) or, with widget_id, update that existing widget's options in place.
    Returns {"widget": <row>, "note": <str|None>, "updated": bool}."""
    opts, note = options_from_query(widget, params)
    if widget_id:
        cur = get_widget(widget_id, db_path=db_path)
        if cur["widget"] != widget:
            raise LandingError(f"widget {widget_id} is a {cur['widget']}, not a {widget}", 2)
        return {"widget": update_widget(widget_id, options=opts, db_path=db_path), "note": note, "updated": True}
    return {"widget": add_widget(widget, opts, layout=layout, db_path=db_path), "note": note, "updated": False}


def resolve_widget(ref: str, *, layout: str | None = None, db_path=None) -> dict:
    """A widget by id, a unique id prefix (4+ chars), or a widget type that appears exactly once in the layout
    (default: active), so the agent can say `training.volume` instead of a uuid."""
    ref = (ref or "").strip()
    if not ref:
        raise LandingError("widget reference is required", 2)
    lay = get_layout(layout, db_path=db_path)
    ws = lay["widgets"]
    exact = [w for w in ws if w["id"] == ref]
    if exact:
        return exact[0]
    if ref in catalog_data.WIDGETS or "." in ref:
        typed = [w for w in ws if w["widget"] == ref]
        if len(typed) == 1:
            return typed[0]
        if len(typed) > 1:
            raise LandingError(f"{len(typed)} {ref} widgets in {lay['name']!r}; use an id: "
                               + ", ".join(w["id"][:8] for w in typed), 2)
        raise LandingError(f"no {ref} widget in layout {lay['name']!r}", 1)
    if len(ref) >= 4:
        pref = [w for w in ws if w["id"].startswith(ref)]
        if len(pref) == 1:
            return pref[0]
        if len(pref) > 1:
            raise LandingError(f"id prefix {ref!r} is ambiguous", 2)
    try:
        return get_widget(ref, db_path=db_path)
    except LandingError:
        raise LandingError(f"no widget {ref!r} in layout {lay['name']!r}", 1) from None
