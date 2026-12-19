"""Landing-page widget renderers: widget type -> HTML.

The catalog (scripts/landing_catalog.py) says which widgets exist and what options they take; this module
says how each one is drawn. Every renderer reads through the same data readers and chart builders
(dashboard/visuals/) as the widget's own section page, so a pinned chart is the page's chart, not a copy.
tests/test_landing.py checks every catalog entry has a renderer here and vice versa.

A renderer takes (widget, ctx) and returns a Part: the body HTML plus optional header links, an aside for the
header, extra panel classes, and `bare` for widgets drawn without panel chrome (the ask box, glance rows).
`ctx` is shared by every widget on one page render, so e.g. the Today data is fetched once.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlencode

from markupsafe import Markup

from ..data import habits as habits_data
from ..data import money as money_data
from ..data import rivian as rivian_data
from ..data import summary as summary_data
from ..data import today as today_data
from ..data import training as training_data
from ..data import wellness as wellness_data
from ..visuals import rivian as rivian_vis
from ..visuals import training as training_vis
from ..visuals import wellness as wellness_vis

log = logging.getLogger(__name__)


@dataclass
class Part:
    body: Markup
    links: list = field(default_factory=list)   # [(label, href)] shown in the header
    aside: Markup | None = None                   # extra header content (e.g. attention counts)
    cls: str = ""                                 # extra classes on the panel
    bare: bool = False                            # no panel chrome
    anchor: str | None = None                     # extra id to anchor to (e.g. "attention")


class Ctx:
    """Per-request shared state: lazily fetched page data plus the template environment."""

    def __init__(self, env, *, sent=False, ask_error="", edit=False):
        self.env, self.sent, self.ask_error, self.edit = env, sent, ask_error, edit
        self._today = None
        self._summary = None

    @property
    def today(self):
        if self._today is None:
            self._today = today_data.get_today()
        return self._today

    @property
    def summary(self):
        if self._summary is None:
            self._summary = summary_data.get_summary()
        return self._summary

    def tpl(self, name, **kw) -> Markup:
        return Markup(self.env.get_template(f"widgets/{name}.html").render(**kw))


def _today_part(name, *, links=(), cls="", **extra):
    def render(w, ctx):
        data = ctx.today
        if "error" in data:
            return Part(ctx.tpl("error", message=data["error"]), links=list(links))
        cards = data["cards"]
        return Part(ctx.tpl(f"today_{name}", data=data, c=cards, ctx=ctx, w=w), links=list(links), cls=cls, **extra)
    return render


def _ask(w, ctx):
    return Part(ctx.tpl("today_ask", ctx=ctx), bare=True)


def _attention(w, ctx):
    data = ctx.today
    if "error" in data:
        return Part(ctx.tpl("error", message=data["error"]))
    return Part(ctx.tpl("today_attention", data=data), aside=ctx.tpl("today_attention_counts", data=data),
                cls="hub-attn" + ("" if data["attention"] else " clear"), anchor="attention")


def _glance(w, ctx):
    data = ctx.today
    if "error" in data:
        return Part(ctx.tpl("error", message=data["error"]))
    return Part(ctx.tpl("today_glance", data=data), bare=True)


def _summary_tile(w, ctx):
    s = ctx.summary
    if "error" in s:
        return Part(ctx.tpl("error", message=s["error"]))
    tile = next((t for t in s.get("tiles", []) if t["title"] == w["options"]["tile"]), None)
    if not tile:
        return Part(ctx.tpl("error", message=f"The {w['options']['tile']} tile isn't available right now."))
    return Part(ctx.tpl("summary_tile", t=tile), links=[("Open", tile["href"])], cls=f"w-tile {tile['state']}")


# ---- training ----------------------------------------------------------------


def _training_window(opts):
    return training_vis.window(opts["range"], "", "", date.today())


def _training(kind):
    def render(w, ctx):
        o = w["options"]
        start, end, err = _training_window(o)
        if err:
            return Part(ctx.tpl("error", message=err))
        sports = o["sports"] or None
        sync = f"w-{w['id']}"
        if kind == "volume":
            v = training_data.get_volume(o["metric"], sports, start, end)
            if "error" in v:
                return Part(ctx.tpl("error", message=v["error"]))
            chart = training_vis.volume_chart(v, o["metric"], sync=sync)
            legend = training_vis.volume_legend(o["metric"])
            aw = v["avg_per_week"]
            headline = (f"{training_vis.mi(aw['distance_mi'])} mi/wk avg" if o["metric"] == "distance"
                        else f"{training_vis.hours(aw['time_s'] / 3600)}/wk avg")
        else:
            lg = training_data.get_longest(sports, start, end)
            if "error" in lg:
                return Part(ctx.tpl("error", message=lg["error"]))
            chart = training_vis.longest_chart(lg, o["metric"], sync=sync)
            legend = training_vis.longest_legend(o["metric"])
            headline = ""
        return Part(ctx.tpl("chart", chart=chart, legend=legend, headline=headline,
                            note=_training_note(w)), links=[("Training", _source_href(w))])
    return render


def _label(w, key):
    """The catalog label for a widget's current value of option `key` (e.g. range "" -> "Last 12 weeks")."""
    from ..data.landing import service
    opt = service.catalog_data.WIDGETS[w["widget"]]["options"][key]
    val = w["options"][key]
    return next((lab for v, lab in opt["values"] if v == val), val)


def _training_note(w):
    o = w["options"]
    sports = ", ".join(_label_multi(w, "sports")) if o["sports"] else "your default sports"
    return f"{_label(w, 'metric')} · {_label(w, 'range')} · {sports}"


def _label_multi(w, key):
    from ..data.landing import service
    labels = dict((v, lab) for v, lab in service.catalog_data.WIDGETS[w["widget"]]["options"][key]["values"])
    return [labels.get(v, v) for v in w["options"][key]]


# ---- wellness ----------------------------------------------------------------


def _wellness_trend(w, ctx):
    o = w["options"]
    t = wellness_data.get_trends(o["range"])
    if "error" in t:
        return Part(ctx.tpl("error", message=t["error"]))
    charts = wellness_vis.trend_charts(t)
    key = o["chart"]
    series_key = wellness_vis.SERIES.get(key)
    series = t["series"].get(series_key) if series_key else None
    return Part(ctx.tpl("chart", chart=charts[key], legend=wellness_vis.LEGENDS.get(key, []), series=series,
                        fmt=wellness_vis.fmt, note=f"Last {o['range']} days"),
                links=[("Trends", _source_href(w))])


# ---- rivian ------------------------------------------------------------------


def _rivian(w, ctx):
    o = w["options"]
    days = int(o["days"])
    key = o["chart"]
    trends = rivian_data.get_trends(days)
    if "error" in trends:
        return Part(ctx.tpl("error", message=trends["error"]))
    sync = f"w-{w['id']}"
    if key in ("efficiency", "drain"):
        trips = rivian_data.get_trips(days)
        if "error" in trips:
            return Part(ctx.tpl("error", message=trips["error"]))
        chart = rivian_vis.trip_charts(trips, trends["dates"], sync=sync)[key]
    else:
        chart = rivian_vis.trend_charts(trends, sync=sync)[key]
    if chart is None:
        return Part(ctx.tpl("error", message="Not enough data for this chart yet."), links=[("Rivian", _source_href(w))])
    return Part(ctx.tpl("chart", chart=chart, legend=rivian_vis.LEGENDS.get(key, []), note=f"Last {days} days"),
                links=[("Rivian", _source_href(w))])


# ---- money & habits ----------------------------------------------------------


def _finance(kind):
    def render(w, ctx):
        d = money_data.get_overview()
        if "error" in d:
            return Part(ctx.tpl("error", message=d["error"]), links=[("Money", "/finance")])
        return Part(ctx.tpl(f"finance_{kind}", data=d), links=[("Money", "/finance")])
    return render


def _habits(w, ctx):
    owner = w["options"]["owner"]
    d = habits_data.get_habits(owner or None, include_paused=False)
    if "error" in d:
        return Part(ctx.tpl("error", message=d["error"]))
    return Part(ctx.tpl("habits_streaks", data=d), links=[("Habits", _source_href(w))])


# ---- registry ----------------------------------------------------------------

RENDERERS = {
    "today.ask": _ask,
    "today.attention": _attention,
    "today.schedule": _today_part("schedule"),
    "today.checkin": _today_part("checkin", links=[("Open", "/checkin")]),
    "today.weather": _today_part("weather", links=[("Alerts", "/home/weather")]),
    "today.chores": _today_part("chores", links=[("Kid chart", "/kids"), ("Manage", "/chores")]),
    "today.body": _today_part("body", links=[("Wellness", "/wellness")], cls="today-body"),
    "today.week": _today_part("week"),
    "today.glance": _glance,
    "summary.tile": _summary_tile,
    "training.volume": _training("volume"),
    "training.longest": _training("longest"),
    "wellness.trend": _wellness_trend,
    "rivian.chart": _rivian,
    "finance.budget": _finance("budget"),
    "finance.networth": _finance("networth"),
    "habits.streaks": _habits,
}


def source_params(w) -> list[tuple[str, str]]:
    """The widget's options as the source page's query params (multi options repeat)."""
    pairs = []
    for k, v in w["options"].items():
        if isinstance(v, list):
            pairs += [(k, x) for x in v]
        elif v != "":
            pairs.append((k, v))
    return pairs


def _source_href(w, *, pin=False) -> str:
    from ..data.landing import service
    spec = service.catalog_data.WIDGETS.get(w["widget"], {})
    href = spec.get("href", "/")
    pairs = source_params(w)
    if pin:
        pairs.append(("pin", w["id"]))
    return href + ("?" + urlencode(pairs) if pairs else "")


def open_on_page_href(w) -> str:
    """The source page with this widget's saved options and pin=<id>, so its pin button updates this widget."""
    return _source_href(w, pin=True)


def render(w, ctx) -> Part:
    """Render one widget. A broken widget becomes an error card so the rest of the page still renders."""
    fn = RENDERERS.get(w["widget"])
    if fn is None:
        return Part(ctx.tpl("error", message=f"Unknown widget type {w['widget']!r}. Remove it with the ⚙ menu."))
    try:
        return fn(w, ctx)
    except Exception as exc:  # noqa: BLE001 - one widget must never take the page down
        log.exception("widget %s (%s) failed", w.get("id"), w.get("widget"))
        return Part(ctx.tpl("error", message=f"This widget couldn't load ({type(exc).__name__})."))
