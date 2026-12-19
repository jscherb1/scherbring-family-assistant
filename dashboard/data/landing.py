"""Landing page reader: which layout "/" shows and the widget catalog.

No logic of its own: layouts, widgets, options and validation all come from the shared service in
scripts/landing.py, the same code the `landing` subagent's CLI runs. Write routes in routers/landing.py call
the service directly too.
"""
import sys

from . import common

sys.path.insert(0, str(common.SCRIPTS_DIR))
import landing as service  # noqa: E402

LandingError = service.LandingError


def _err(exc):
    return {"error": exc.message, "code": exc.code}


def get_layout(ref=None):
    """The layout to render (default: active). Before the database exists, the unsaved default layout."""
    if not common.db_path().exists():
        return service.default_preview()
    try:
        return service.get_layout(ref, db_path=common.db_path())
    except LandingError as exc:
        return _err(exc)


def get_layouts():
    if not common.db_path().exists():
        p = service.default_preview()
        return [{"id": None, "name": p["name"], "active": True, "widget_count": len(p["widgets"])}]
    return service.list_layouts(db_path=common.db_path())


def get_widget(widget_id):
    try:
        return service.get_widget(widget_id, db_path=common.db_path())
    except LandingError as exc:
        return _err(exc)


def get_catalog():
    return service.catalog()


def get_page():
    """The /api/landing payload: the active layout with its widgets, plus every layout's name."""
    return {"layout": get_layout(), "layouts": get_layouts()}


def pin_target(widget_id):
    """The widget a section page's pin button should update (its "Open on page" link passed pin=<id>), or None."""
    if not widget_id or not common.db_path().exists():
        return None
    w = get_widget(widget_id)
    return None if "error" in w else {"id": w["id"], "widget": w["widget"]}
