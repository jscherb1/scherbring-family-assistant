"""Wellness section: today's readiness, trends over time and what drives them.

Read-only. Every number comes from the shared service in scripts/wellness.py (via data/wellness.py), the
same code the `wellness` subagent's CLI runs; this module only lays that output out as charts
(dashboard/charts.py). The /api/wellness* twins return the service output unchanged.
"""
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import charts
from ..data import journal as journal_data, wellness as data
from ..data import landing as landing_data
from ..visuals.wellness import LEGENDS, _f, _status, _vals  # noqa: F401  shared with the landing widgets
from ..visuals.wellness import trend_charts as _trend_charts
from ..web import render

router = APIRouter()
service = data.service
fmt = service.fmt


def _api(result):
    if isinstance(result, dict) and "error" in result:
        return JSONResponse(result, status_code=400 if result.get("code") == 2 else 503)
    return result


# ---------------------------------------------------------------------------
# chart composition
# ---------------------------------------------------------------------------


def _today_charts(d):
    r = d["rings"]
    rec, sl, st = r["recovery"], r["sleep"], r["strain"]
    rings = {
        "recovery": charts.ring(rec["value"], zone=rec["zone"], center=f'{rec["value"]}%' if rec["value"] is not None
                                else "", sub="estimate" if rec["source"] == "estimate" else "recovery",
                                label="Recovery", tip={"d": "Recovery", "rows": [], "note": rec["note"]}),
        "sleep": charts.ring(sl["value"], zone=sl["zone"], center=fmt("sleep_score", sl["value"]) if sl["value"]
                             is not None else "", sub=fmt("sleep_hours", sl["hours"]) if sl["hours"] else "sleep",
                             label="Sleep score", pending=sl["status"] != "final",
                             tip={"d": "Sleep score", "rows": [["Asleep", fmt("sleep_hours", sl["hours"]), ""]],
                                  "note": "" if sl["status"] == "final" else
                                  f"Last night not synced yet; showing {sl['day']}"}),
    }
    if st["value"] is None:
        rings["strain"] = charts.ring(None, label="7-day load")
    else:
        top = st["high"] * 1.25 if st["high"] else st["value"]
        rng = f'{fmt("load", st["low"])}–{fmt("load", st["high"])}' if st["high"] else ""
        rings["strain"] = charts.ring(
            st["value"], max_value=top, zone=st["zone"], center=fmt("load", st["value"]), sub="7-day load",
            label="7-day training load",
            tip={"d": "7-day training load", "rows": [["Load", fmt("load", st["value"]), ""]] +
                 ([["Recommended", rng, ""]] if rng else []),
                 "note": {"low": "Below COROS's recommended range", "high": "Above COROS's recommended range",
                          "ok": "Inside COROS's recommended range"}.get(st["zone"], f"As of {st['day']}")})
    sparks = {v["key"]: charts.spark(v.get("spark") or [], band=v.get("baseline"), fmt=_f(v["key"]),
                                     label=v["label"], cls=f"s-{v['key']}") for v in d["vitals"]}
    sparks["rating"] = charts.spark(d["mood"]["spark"], fmt=_f("rating"), label="Day rating", cls="s-rating")
    return {"rings": rings, "sparks": sparks}


# ---------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------


@router.get("/wellness", include_in_schema=False)
def today_page(request: Request):
    d = data.get_today()
    return render(request, "wellness/today.html", "wellness", "today", "Wellness",
                  data=d, charts=_today_charts(d) if "error" not in d else None, fmt=fmt)


@router.get("/wellness/trends", include_in_schema=False)
def trends_page(request: Request, range: str = "90", heat: str = "rating", pin: str = ""):
    t = data.get_trends(range)
    h = data.get_heatmap(heat)
    target = landing_data.pin_target(pin)
    page_url = f"/wellness/trends?range={quote(range)}&heat={quote(heat)}" + (f"&pin={target['id']}" if target else "")
    return render(request, "wellness/trends.html", "wellness", "trends", "Wellness trends",
                  pin_target=target, pin_layouts=landing_data.get_layouts(), page_url=page_url,
                  pin_qs=f"&pin={target['id']}" if target else "",
                  data=t, heat=h, charts=_trend_charts(t) if "error" not in t else None, legends=LEGENDS,
                  heatmap=charts.heatmap(h["weeks"], label=h["label"]) if "error" not in h else None, fmt=fmt)


@router.get("/wellness/drivers", include_in_schema=False)
def drivers_page(request: Request, target: str = "rating", x: str = "sleep_hours", y: str = "rating",
                 days: int = 90):
    d = data.get_drivers(target, days)
    sc = data.get_scatter(x, y, days)
    plot = None
    if "error" not in sc:
        plot = charts.scatter(sc["points"], fit=sc["fit"], x_fmt=_f(x), y_fmt=_f(y), x_label=sc["x"]["label"],
                              y_label=sc["y"]["label"])
    top = max((abs(f["correlation"]) for f in d.get("findings", [])), default=1) or 1
    return render(request, "wellness/drivers.html", "wellness", "drivers", "Wellness drivers",
                  data=d, scatter=sc, plot=plot, top=top, fmt=fmt, impact=journal_data.get_impact(days))


# ---------------------------------------------------------------------------
# JSON twins
# ---------------------------------------------------------------------------


@router.get("/api/wellness")
def api_today():
    return _api(data.get_today())


@router.get("/api/wellness/trends")
def api_trends(range: str = "90"):
    return _api(data.get_trends(range))


@router.get("/api/wellness/heatmap")
def api_heatmap(metric: str = "rating"):
    return _api(data.get_heatmap(metric))


@router.get("/api/wellness/drivers")
def api_drivers(target: str = "rating", days: int = 90):
    return _api(data.get_drivers(target, days))


@router.get("/api/wellness/scatter")
def api_scatter(x: str = "sleep_hours", y: str = "rating", days: int = 90):
    return _api(data.get_scatter(x, y, days))
