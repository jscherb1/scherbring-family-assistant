"""Wellness trend charts from scripts/wellness.py trends() output (via data/wellness.py).

Used by the /wellness/trends page and the wellness.trend landing widget. LEGENDS is the one copy of each
chart's legend, shared by the page template and the widget.
"""
from .. import charts
from ..data import wellness as data

service = data.service
fmt = service.fmt


def _f(key):
    return lambda v: fmt(key, v)


def _vals(points):
    return {p["date"]: p["value"] for p in points if p["value"] is not None}


def _status(points):
    return {p["date"]: p["status"] for p in points}


LEGENDS = {
    "sleep": [("Score 67+", "s-sleep z-good"), ("34–66", "s-sleep z-mid"), ("Under 34", "s-sleep z-bad"), ("7-day avg", "avg"), ("Target", "target")],
    "window": [("Bed → wake", "s-window")],
    "score": [("Score", "s-score"), ("67+ good", "zone-ok"), ("7-day avg", "avg")],
    "stages": [("Deep", "s-deep"), ("REM", "s-rem"), ("Light", "s-light"), ("Awake", "s-awake")],
    "hrv": [("HRV", "s-hrv"), ("Normal range", "band s-hrv"), ("7-day avg", "avg"), ("Below normal", "b-below")],
    "rhr": [("Resting HR", "s-rhr"), ("Sleeping HR", "s-sleephr"), ("30-day normal", "band s-rhr")],
    "load": [("Daily load", "s-load"), ("Acute (ATI)", "s-ati"), ("Fitness (CTI)", "s-cti")],
    "ratio": [("Under 0.8 detraining", "zone-low"), ("0.8–1.5 optimal", "zone-ok"), ("Over 1.5 overreaching", "zone-high")],
    "steps": [("Avg steps/day", "s-steps")],
    "exercise": [("Exercise minutes", "s-exercise")],
    "mood": [("Rating", "s-rating"), ("8+", "s-rating r-hi"), ("4 or less", "s-rating r-lo"), ("7-day avg", "avg")],
    "weekday": [("Average rating", "s-rating")],
}


def trend_charts(t):
    s, dates = t["series"], t["dates"]
    pts = {k: v["points"] for k, v in s.items()}
    avg = {k: _vals(v["avg7"]) for k, v in s.items()}
    out = {}
    out["sleep"] = charts.timeseries(dates, [
        {"kind": "bars", "values": _vals(pts["sleep_hours"]), "status": _status(pts["sleep_hours"]), "cls": "s-sleep",
         "label": "Asleep", "fmt": _f("sleep_hours"),
         "class_of": lambda day, v, sc=_vals(pts["sleep_score"]): f"z-{service.zone(sc.get(day)) or 'none'}"},
        {"kind": "info", "values": _vals(pts["sleep_score"]), "label": "Score", "fmt": _f("sleep_score")},
        {"kind": "hline", "y": t["sleep"]["target_hours"], "cls": "target", "label": "Target", "fmt": _f("sleep_hours"),
         "tip": False},
        {"kind": "line", "values": avg["sleep_hours"], "cls": "avg", "label": "7-day avg", "fmt": _f("sleep_hours")},
    ], y_min=0, label="Hours asleep per night", y_fmt=lambda v: f"{v:g}h")
    # Sleep window: bedtime and wake time as hours after noon, so one night is one floating bar.
    bed, wake = _vals(pts["bedtime"]), {k: v + 12 for k, v in _vals(pts["wake_time"]).items()}
    out["window"] = charts.timeseries(dates, [
        {"kind": "range", "low": bed, "high": wake, "cls": "s-window", "label": "In bed", "fmt_low": _f("bedtime"),
         "fmt_high": lambda v: fmt("wake_time", v - 12)},
    ], height=150, label="Bedtime to wake time", y_fmt=lambda v: fmt("bedtime", v).replace(":00", ""),
        y_ticks=[8, 10, 12, 14, 16, 18, 20])  # 8 PM to 8 AM, every 2 hours
    st = t["stages"]
    out["stages"] = charts.timeseries(dates, [
        {"kind": "stack", "fmt": lambda v: f"{v:.0f}%", "parts": [
            ("Deep", {x["date"]: x["deep"] for x in st}, "s-deep"), ("REM", {x["date"]: x["rem"] for x in st}, "s-rem"),
            ("Light", {x["date"]: x["light"] for x in st}, "s-light"),
            ("Awake", {x["date"]: x["awake"] for x in st}, "s-awake")]},
    ], y_min=0, y_max=100, height=150, label="Sleep stages per night", y_fmt=lambda v: f"{v:g}%")
    out["score"] = charts.timeseries(dates, [
        {"kind": "zones", "zones": [(67, 100, "zone-ok", "Good"), (34, 67, "zone-low", "Fair"), (0, 34, "zone-high", "Poor")]},
        {"kind": "line", "values": avg["sleep_score"], "cls": "avg", "label": "7-day avg", "fmt": _f("sleep_score")},
        {"kind": "line", "values": _vals(pts["sleep_score"]), "status": _status(pts["sleep_score"]), "cls": "s-score",
         "dots": True, "label": "Score", "fmt": _f("sleep_score"),
         "class_of": lambda day, v: f"z-{service.zone(v)}"},
    ], y_max=100, label="Sleep score per night with 7-day average", y_fmt=lambda v: f"{v:g}")
    band = t["hrv_band"]
    hrv_band_side = {p["date"]: p.get("band") for p in pts["hrv"]}
    out["hrv"] = charts.timeseries(dates, [
        {"kind": "band", "low": {b["date"]: b["low"] for b in band}, "high": {b["date"]: b["high"] for b in band},
         "cls": "s-hrv", "label": "Normal range", "fmt": _f("hrv")},
        {"kind": "line", "values": avg["hrv"], "cls": "avg", "label": "7-day avg", "fmt": _f("hrv"), "dashed": True},
        {"kind": "line", "values": _vals(pts["hrv"]), "status": _status(pts["hrv"]), "cls": "s-hrv", "dots": True,
         "label": "HRV", "fmt": _f("hrv"), "class_of": lambda day, v: f"b-{hrv_band_side.get(day) or 'none'}"},
    ], label="Overnight HRV with normal range", y_fmt=lambda v: f"{v:g}")
    rb = t["rhr_band"]
    out["rhr"] = charts.timeseries(dates, [
        {"kind": "band", "low": {b["date"]: b["low"] for b in rb}, "high": {b["date"]: b["high"] for b in rb},
         "cls": "s-rhr", "label": "30-day normal", "fmt": _f("resting_hr")},
        {"kind": "line", "values": _vals(pts["resting_hr"]), "status": _status(pts["resting_hr"]), "cls": "s-rhr",
         "dots": True, "label": "Resting HR", "fmt": _f("resting_hr")},
        {"kind": "line", "values": _vals(pts["sleep_hr"]), "cls": "s-sleephr", "label": "Sleeping HR",
         "fmt": _f("sleep_hr"), "dashed": True},
    ], label="Resting heart rate with 30-day normal range", y_fmt=lambda v: f"{v:g}")
    out["load"] = charts.timeseries(dates, [
        {"kind": "bars", "values": _vals(pts["load"]), "status": _status(pts["load"]), "cls": "s-load",
         "label": "Daily load", "fmt": _f("load")},
        {"kind": "line", "values": _vals(pts["ati"]), "cls": "s-ati", "label": "Acute (ATI)", "fmt": _f("ati")},
        {"kind": "line", "values": _vals(pts["cti"]), "cls": "s-cti", "label": "Fitness (CTI)", "fmt": _f("cti")},
    ], y_min=0, label="Daily training load with acute and chronic load")
    out["ratio"] = charts.timeseries(dates, [
        {"kind": "zones", "zones": [(z["low"], z["high"], f"zone-{z['zone']}", z["label"])
                                    for z in t["load_ratio_zones"]]},
        {"kind": "line", "values": _vals(pts["load_ratio"]), "status": _status(pts["load_ratio"]), "cls": "s-ratio",
         "dots": True, "label": "Load ratio", "fmt": _f("load_ratio")},
    ], y_min=0, y_max=2, height=120, label="Acute to chronic load ratio", y_fmt=lambda v: f"{v:g}")
    out["mood"] = charts.timeseries(dates, [
        {"kind": "line", "values": avg["rating"], "cls": "avg", "label": "7-day avg", "fmt": _f("rating")},
        {"kind": "line", "values": _vals(pts["rating"]), "status": _status(pts["rating"]), "cls": "s-rating",
         "dots": True, "label": "Rating", "fmt": _f("rating"),
         "class_of": lambda day, v: "r-hi" if v >= 8 else "r-lo" if v <= 4 else ""},
    ], y_min=1, y_max=10, label="Day rating with 7-day average", y_fmt=lambda v: f"{v:g}")
    wd = t["rating_by_weekday"]
    out["weekday"] = charts.category_bars(
        [{"label": w["day"], "value": w["avg"], "tip": f"{w['n']} rated days"} for w in wd],
        cls="s-rating", fmt=lambda v: f"{v:.1f}", label="Average rating", y_max=10, height=130)
    aw = t["activity_weeks"]
    out["steps"] = charts.category_bars(
        [{"label": charts._day_label(w["week"]), "value": w["value"], "title": f"Week of {charts._day_label(w['week'])}",
          "tip": f"{w['days']} days"} for w in aw["steps"]][-13:],
        cls="s-steps", fmt=lambda v: f"{v / 1000:.1f}k" if v >= 1000 else f"{v:.0f}", label="Steps per day",
        height=130)
    out["exercise"] = charts.category_bars(
        [{"label": charts._day_label(w["week"]), "value": w["value"], "title": f"Week of {charts._day_label(w['week'])}",
          "tip": f"{w['days']} days"} for w in aw["exercise"]][-13:],
        cls="s-exercise", fmt=lambda v: f"{v:.0f} min", label="Exercise per week", height=130)
    return out


# The series whose average and change-vs-previous-window a chart's card shows (None = no headline).
SERIES = {"sleep": "sleep_hours", "window": None, "score": "sleep_score", "stages": None, "hrv": "hrv",
          "rhr": "resting_hr", "load": "load", "ratio": "load_ratio", "steps": "steps", "exercise": "exercise",
          "mood": "rating", "weekday": None}
