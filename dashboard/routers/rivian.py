"""Rivian section: the R2's live status and its trends, under Home > Home Assistant. View-only.

Every number comes from the shared service in scripts/rivian.py (via data/rivian.py), the same code the
`ha-overview` subagent's CLI runs; this module only lays that output out as charts (dashboard/charts.py).
The /api/ha/rivian twin returns the service output unchanged. There are no write routes: nothing here
controls the car.
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .. import charts
from ..data import landing as landing_data
from ..data import rivian as data
from ..visuals.rivian import trend_charts as _charts, trip_charts as _trip_charts  # noqa: E501  shared with the landing widgets
from ..web import render

router = APIRouter()
service = data.service


@router.get("/home/ha/rivian", include_in_schema=False)
def rivian_page(request: Request, days: int = 7, pin: str = ""):
    days = days if days in service.TREND_DAYS else 7
    target = landing_data.pin_target(pin)
    pin_ctx = dict(pin_target=target, pin_layouts=landing_data.get_layouts(),
                   page_url=f"/home/ha/rivian?days={days}" + (f"&pin={target['id']}" if target else ""),
                   pin_qs=f"&pin={target['id']}" if target else "")
    status = data.get_status()
    trends = data.get_trends(days) if "error" not in status else {"error": status["error"]}
    trips = data.get_trips(days)
    ring = None
    if "error" not in status:
        e = status["energy"]
        ring = charts.ring(e["soc"], zone=e["zone"], center=e["soc_display"],
                           sub=f"limit {e['limit']}%" if e["limit"] is not None else "charge",
                           label="State of charge", marker=e["limit"])
    return render(request, "rivian/status.html", "rivian", "status", "Rivian R2", data=status, trends=trends,
                  days=days, ring=ring, **pin_ctx, charts=_charts(trends) if "error" not in trends else None, trips=trips,
                  trip_charts=_trip_charts(trips, trends["dates"]) if "error" not in trips and "error" not in trends
                  else None)


@router.get("/home/ha/rivian/image/{view}", include_in_schema=False)
def rivian_image(view: str):
    try:
        body, content_type = service.image(view)
    except service.RivianError as exc:
        return JSONResponse({"error": exc.message}, status_code=404 if exc.code == 2 else 503)
    return Response(body, media_type=content_type or "image/png", headers={"Cache-Control": "max-age=3600"})


@router.get("/api/ha/rivian")
def api_rivian(days: int = 30):
    status = data.get_status()
    if "error" in status:
        return JSONResponse(status, status_code=503 if status.get("code") == 1 else 400)
    trends = data.get_trends(days)
    if "error" in trends:
        return JSONResponse(trends, status_code=400 if trends.get("code") == 2 else 503)
    return {"status": status, "trends": trends, "trips": data.get_trips(days)}
