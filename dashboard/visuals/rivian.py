"""Rivian charts from scripts/rivian.py trends()/trips() output (via data/rivian.py).

Used by the Rivian page and the rivian.chart landing widget. LEGENDS is shared by both.
"""
from .. import charts

LEGENDS = {
    "soc": [("Daily average", "s-soc"), ("Daily low–high", "s-soc band"), ("Charge limit", "target")],
    "miles": [("Miles per day", "s-miles")],
    "range": [],
    "efficiency": [("mi/kWh that day", "s-eff"), ("Average", "target")],
    "drain": [("Parked drain", "s-drain")],
}


def _n(v):
    return f"{v:.1f}".rstrip("0").rstrip(".")


def trend_charts(t: dict, sync: str = "rivian") -> dict:
    """SVG charts from trends(). Presentation only."""
    dates, soc = t["dates"], t["soc"]
    pct = lambda v: f"{_n(v)}%"  # noqa: E731
    mi = lambda v: f"{_n(v)} mi"  # noqa: E731
    out = {
        "soc": charts.timeseries(dates, [
            {"kind": "band", "low": soc["min"], "high": soc["max"], "cls": "s-soc", "label": "Daily range", "fmt": pct},
            {"kind": "line", "values": soc["mean"], "cls": "s-soc", "label": "Average", "fmt": pct, "dots": True},
            {"kind": "hline", "y": t["limit"], "cls": "target", "label": "Charge limit", "fmt": pct},
        ], y_min=0, y_max=100, y_fmt=lambda v: f"{int(v)}%", label="Battery state of charge", sync=sync),
        "miles": charts.timeseries(dates, [
            {"kind": "bars", "values": t["miles"], "cls": "s-miles", "label": "Miles driven", "fmt": mi},
        ], height=150, label="Miles driven per day", sync=sync),
        "range": charts.timeseries(dates, [
            {"kind": "line", "values": t["range_mi"], "cls": "s-range", "label": "Estimated range", "fmt": mi,
             "dots": True},
        ], height=150, y_min=0, label="Estimated range", sync=sync),
    }
    return out


def trip_charts(tr: dict, dates: list[str], sync: str = "rivian") -> dict:
    """Efficiency and parked-drain charts from trips(). Presentation only."""
    eff = lambda v: f"{v:.2f}".rstrip("0").rstrip(".") + " mi/kWh"  # noqa: E731
    by_day = tr["by_day"]
    drain = tr["drain"]["days"]
    out = {"efficiency": None, "temp": None, "drain": None}
    if by_day:
        out["efficiency"] = charts.timeseries(dates, [
            {"kind": "line", "values": {d: v["efficiency"] for d, v in by_day.items() if v["efficiency"]},
             "cls": "s-eff", "label": "Efficiency", "fmt": eff, "dots": True},
            {"kind": "info", "values": {d: v["miles"] for d, v in by_day.items()}, "label": "Miles",
             "fmt": lambda v: f"{_n(v)} mi"},
            {"kind": "info", "values": {d: v["kwh"] for d, v in by_day.items()}, "label": "Energy",
             "fmt": lambda v: f"{_n(v)} kWh"},
            {"kind": "hline", "y": tr["totals"]["efficiency"], "cls": "target", "label": "Average", "fmt": eff},
        ], height=150, y_min=0, label="Driving efficiency per day", sync=sync)
    pts = [{"date": r["day"], "x": r["outside_f"], "y": r["efficiency"]} for r in tr["trips"]
           if r["efficiency"] is not None and r["outside_f"] is not None]
    if pts:
        out["temp"] = charts.scatter(pts, fit=tr["temp_fit"], x_fmt=lambda v: f"{_n(v)}°F", y_fmt=eff,
                                     x_label="Outside temperature", y_label="Efficiency", height=190)
    if drain:
        out["drain"] = charts.timeseries(dates, [
            {"kind": "bars", "values": {d: v["drain_pct"] for d, v in drain.items()}, "cls": "s-drain",
             "label": "Parked drain", "fmt": lambda v: f"{_n(v)}%"},
            {"kind": "info", "values": {d: v["parked_hours"] for d, v in drain.items()}, "label": "Parked unplugged",
             "fmt": lambda v: f"{_n(v)} h"},
        ], height=130, y_min=0, label="Battery lost while parked per day", sync=sync)
    return out
