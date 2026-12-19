"""Training charts: weekly volume and longest run, from scripts/training.py output (via data/training.py).

Used by the /training page and the training.* landing widgets.
"""
from datetime import timedelta

from .. import charts

RANGES = (30, 90, 180, 365)
METRICS = ("distance", "time")


def hours(v):
    return f"{v:.1f}h".replace(".0h", "h")


def mi(v):
    return f"{v:.1f}".rstrip("0").rstrip(".") if v is not None else "-"


def window(range_, start, end, today):
    """(start, end, error) to pass to the service; range presets are rolling windows ending today."""
    if start or end:
        return start or None, end or None, None
    if range_:
        try:
            n = int(range_)
        except ValueError:
            n = 0
        if n not in RANGES:
            return None, None, f"Range must be one of {', '.join(map(str, RANGES))} days."
        return (today - timedelta(days=n - 1)).isoformat(), today.isoformat(), None
    return None, None, None


def weekly_default_start(today):
    return (today - timedelta(days=today.weekday()) - timedelta(weeks=11)).isoformat()


def volume_chart(v, metric, sync="tr-volume"):
    rows = v["rows"]
    dates = [r["bucket_start"] for r in rows]
    if metric == "distance":
        vals = {r["bucket_start"]: r["distance_mi"] for r in rows}
        avg = {r["bucket_start"]: r["rolling_avg"] for r in rows}
        f, yf, name = (lambda x: f"{mi(x)} mi"), (lambda x: f"{x:g}"), "Miles per week"
    else:
        vals = {r["bucket_start"]: r["time_s"] / 3600 for r in rows}
        avg = {r["bucket_start"]: r["rolling_avg"] / 3600 for r in rows}
        f, yf, name = hours, (lambda x: f"{x:g}h"), "Hours per week"
    labels = {r["bucket_start"]: f"Wk of {charts._day_label(r['bucket_start'])}" for r in rows}
    return charts.timeseries(dates, [
        {"kind": "bars", "values": vals, "cls": "s-load", "label": name.split(" per")[0], "fmt": f},
        {"kind": "line", "values": avg, "cls": "avg", "label": "4-week avg", "fmt": f},
    ], y_min=0, y_fmt=yf, label=f"{name}, with 4-week rolling average", labels=labels, sync=sync)


def volume_legend(metric):
    return [(("Miles" if metric == "distance" else "Time"), "s-load"), ("4-week avg", "avg")]


def longest_chart(lg, metric, sync="tr-longest"):
    rows = lg["rows"]
    dates = [r["bucket_start"] for r in rows]
    key = "longest_distance" if metric == "distance" else "longest_time"
    vals = {}
    for r in rows:
        b = r[key]
        if b:
            vals[r["bucket_start"]] = b["distance_mi"] if metric == "distance" else (b["moving_s"] or 0) / 3600
    f = (lambda x: f"{mi(x)} mi") if metric == "distance" else hours
    return charts.timeseries(dates, [
        {"kind": "bars", "values": vals, "cls": "s-ati", "label": "Longest run", "fmt": f}],
        y_min=0, y_fmt=(lambda x: f"{x:g}") if metric == "distance" else (lambda x: f"{x:g}h"),
        label=f"Longest run per week by {'distance' if metric == 'distance' else 'time'}",
        labels={r["bucket_start"]: f"Wk of {charts._day_label(r['bucket_start'])}" for r in rows}, sync=sync)


def longest_legend(metric):
    return [("Longest " + ("by distance" if metric == "distance" else "by time"), "s-ati")]
