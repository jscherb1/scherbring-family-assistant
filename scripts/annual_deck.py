#!/usr/bin/env python3
"""Slide deck for the family's annual financial review meeting.

Renders the review JSON from scripts/annual_review.py (via `annual_review_store.py build --out`) plus
the finance-reporter agent's narrative JSON (the same file scripts/finance_report.py takes) as a
16:9 PowerPoint deck with native, editable charts. Like scripts/retirement_workbook.py (xlsxwriter),
this renderer uses one third-party library, python-pptx; every number comes from the service.

Usage:
    python scripts/annual_deck.py --data-file <review.json> [--narrative-file <narrative.json>] [--out <path.pptx>]

Prints {"pptx_path": "...", "slides": N}. Upload it with
`python scripts/drive_upload.py upload --file <path> --parent <Reports folder id>`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Inches, Pt

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "state" / "finance_reports"

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

INK = RGBColor(0x1C, 0x1C, 0x1E)
MUTED = RGBColor(0x6B, 0x6B, 0x70)
ACCENT = RGBColor(0x5A, 0x67, 0xF2)
ACCENT_LIGHT = RGBColor(0xB8, 0xBE, 0xF9)
PANEL = RGBColor(0xF2, 0xF2, 0xF5)
RED = RGBColor(0xC0, 0x39, 0x2B)
GREEN = RGBColor(0x1E, 0x8E, 0x5A)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

W, H = Inches(13.333), Inches(7.5)
MARGIN = Inches(0.6)


def m0(v) -> str:
    return "-" if v is None else f"{'-' if v < 0 else ''}${abs(v):,.0f}"


def pc(v) -> str:
    return "-" if v is None else f"{v:.1f}%"


def signed(v) -> str:
    return "-" if v is None else f"{'+' if v >= 0 else '-'}{m0(abs(v))}"


class Deck:
    def __init__(self):
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = W, H
        self.blank = self.prs.slide_layouts[6]

    # -- primitives ---------------------------------------------------------

    def slide(self, title: str | None = None, kicker: str | None = None):
        s = self.prs.slides.add_slide(self.blank)
        if title:
            if kicker:
                self.text(s, kicker.upper(), MARGIN, Inches(0.35), W - 2 * MARGIN, Inches(0.35), 12, MUTED, bold=True)
            self.text(s, title, MARGIN, Inches(0.6), W - 2 * MARGIN, Inches(0.8), 28, INK, bold=True)
        return s

    def text(self, s, text, x, y, w, h, size=14, color=INK, bold=False, align=PP_ALIGN.LEFT, wrap=True):
        box = s.shapes.add_textbox(x, y, w, h)
        tf = box.text_frame
        tf.word_wrap = wrap
        paras = text if isinstance(text, list) else [text]
        for i, line in enumerate(paras):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            run = p.add_run()
            run.text = str(line)
            run.font.size, run.font.bold = Pt(size), bold
            run.font.color.rgb = color
            p.space_after = Pt(6)
        return box

    def bullets(self, s, items, x, y, w, h, size=16):
        box = s.shapes.add_textbox(x, y, w, h)
        tf = box.text_frame
        tf.word_wrap = True
        for i, line in enumerate(items):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            run = p.add_run()
            run.text = f"•  {line}"
            run.font.size = Pt(size)
            run.font.color.rgb = INK
            p.space_after = Pt(10)
        return box

    def panel(self, s, x, y, w, h, fill=PANEL):
        shp = s.shapes.add_shape(1, x, y, w, h)  # rectangle
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
        shp.line.fill.background()
        shp.shadow.inherit = False
        return shp

    def kpi(self, s, x, y, w, label, value, sub="", sub_color=MUTED):
        h = Inches(1.55)
        self.panel(s, x, y, w, h)
        self.text(s, label.upper(), x + Inches(0.2), y + Inches(0.12), w - Inches(0.4), Inches(0.3), 11, MUTED, True)
        self.text(s, value, x + Inches(0.2), y + Inches(0.42), w - Inches(0.4), Inches(0.6), 26, INK, True)
        if sub:
            self.text(s, sub, x + Inches(0.2), y + Inches(1.0), w - Inches(0.4), Inches(0.5), 11, sub_color)

    def kpi_row(self, s, y, items):
        gap = Inches(0.25)
        w = Emu(int((W - 2 * MARGIN - gap * (len(items) - 1)) / len(items)))
        for i, it in enumerate(items):
            self.kpi(s, MARGIN + i * (w + gap), y, w, *it)

    def table(self, s, head, rows, x, y, w, col_w=None, size=12, num_cols=None, highlight=None):
        nrows = len(rows) + 1
        h = Inches(0.36) * nrows
        tbl = s.shapes.add_table(nrows, len(head), x, y, w, h).table
        num_cols = set(range(1, len(head))) if num_cols is None else set(num_cols)
        if col_w:
            for i, cw in enumerate(col_w):
                tbl.columns[i].width = Emu(int(w * cw))
        for r, row in enumerate([head] + rows):
            for c, val in enumerate(row):
                cell = tbl.cell(r, c)
                cell.text = str(val)
                p = cell.text_frame.paragraphs[0]
                p.alignment = PP_ALIGN.RIGHT if c in num_cols else PP_ALIGN.LEFT
                for run in p.runs:
                    run.font.size = Pt(size)
                    run.font.bold = r == 0
                    run.font.color.rgb = WHITE if r == 0 else INK
                cell.fill.solid()
                if r == 0:
                    cell.fill.fore_color.rgb = ACCENT
                elif highlight and highlight(r - 1):
                    cell.fill.fore_color.rgb = RGBColor(0xFF, 0xF4, 0xD6)
                else:
                    cell.fill.fore_color.rgb = WHITE if r % 2 else PANEL
                cell.margin_top = cell.margin_bottom = Inches(0.03)
        return tbl

    def chart(self, s, kind, categories, series: list[tuple[str, list]], x, y, w, h, money=True, legend=True,
              labels=False):
        data = CategoryChartData()
        data.categories = categories
        for name, values in series:
            data.add_series(name, [round(v or 0, 2) for v in values])
        ch = s.shapes.add_chart(kind, x, y, w, h, data).chart
        ch.font.size = Pt(11)
        ch.font.color.rgb = INK
        ch.has_legend = legend and len(series) > 1
        if ch.has_legend:
            ch.legend.position = XL_LEGEND_POSITION.TOP
            ch.legend.include_in_layout = False
        colors = [ACCENT, ACCENT_LIGHT, MUTED]
        for i, ser in enumerate(ch.series):
            fmt = ser.format
            if kind in (XL_CHART_TYPE.LINE_MARKERS, XL_CHART_TYPE.LINE):
                fmt.line.color.rgb = colors[i % 3]
                fmt.line.width = Pt(2.5)
            else:
                fmt.fill.solid()
                fmt.fill.fore_color.rgb = colors[i % 3]
        try:
            va = ch.value_axis
            va.has_major_gridlines = True
            va.major_gridlines.format.line.color.rgb = RGBColor(0xE5, 0xE5, 0xEA)
            va.tick_labels.number_format = '"$"#,##0' if money else '0.0"%"'
            va.tick_labels.number_format_is_linked = False
            va.format.line.fill.background()
            ch.category_axis.format.line.color.rgb = RGBColor(0xC7, 0xC7, 0xCC)
        except (AttributeError, ValueError):
            pass
        if labels:
            plot = ch.plots[0]
            plot.has_data_labels = True
            dl = plot.data_labels
            dl.number_format = '"$"#,##0' if money else '0.0"%"'
            dl.number_format_is_linked = False
            dl.font.size = Pt(10)
            dl.position = XL_LABEL_POSITION.OUTSIDE_END
        return ch

    def note(self, s, text, y=None, size=13):
        if text:
            self.text(s, text, MARGIN, y or Inches(6.55), W - 2 * MARGIN, Inches(0.8), size, MUTED)

    def save(self, path: Path) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.prs.save(path)
        return len(self.prs.slides)


def _first_paragraph(text: str | None, limit: int = 420) -> str:
    if not text:
        return ""
    p = text.strip().split("\n")[0].strip()
    return p if len(p) <= limit else p[: limit - 1].rsplit(" ", 1)[0] + "…"


# ---------------------------------------------------------------------------
# slides
# ---------------------------------------------------------------------------


def build_deck(r: dict, n: dict) -> Deck:
    d = Deck()
    year, hl, pr, proj, nw = r["year"], r["headline"], r["prior"], r.get("projection"), r["net_worth"]
    py = r["next_year"]["plan_year"]
    as_of = r["as_of"]
    span = f"Jan 1 - Dec 31, {year}" if r["complete"] else \
        f"Jan 1 - {MONTHS[int(as_of[5:7]) - 1]} {int(as_of[8:])}, {year} (rest of the year projected)"

    # 1. title
    s = d.slide()
    d.panel(s, 0, 0, W, H, ACCENT)
    d.text(s, f"{year} Family Financial Review", MARGIN, Inches(2.5), W - 2 * MARGIN, Inches(1.2), 44, WHITE, True)
    d.text(s, span, MARGIN, Inches(3.6), W - 2 * MARGIN, Inches(0.6), 20, WHITE)
    d.text(s, f"Looking back at {year} and planning {py}", MARGIN, Inches(4.2), W - 2 * MARGIN, Inches(0.6), 16,
           RGBColor(0xE0, 0xE3, 0xFF))

    # 2. agenda
    s = d.slide("Agenda")
    agenda = ["The year at a glance", "Income", "Where the money went", "Spending by person", "Everyday vs events, by person",
              "Events, trips and holidays", "The biggest events, broken down",
              "One-time purchases and vehicles", "Net worth", "Budget check",
              f"Planning {py}: monthly budget", f"Planning {py}: events and trips", "Decisions for today"]
    d.bullets(s, [f"{i + 1}.  {a}" for i, a in enumerate(agenda)], MARGIN, Inches(1.6), Inches(8), Inches(5), 18)

    # 3. glance
    s = d.slide("The year at a glance", f"{year}")
    prior_ok = r["prior_window"]["covered"]
    d.kpi_row(s, Inches(1.6), [
        ("Income", m0(hl["income"]), f"{signed(hl['income'] - pr['income'])} vs last year" if prior_ok else ""),
        ("Spending", m0(hl["spending"]), f"{signed(hl['spending'] - pr['spending'])} vs last year" if prior_ok else ""),
        ("Saved", m0(hl["saved"]), f"savings rate {pc(hl['savings_rate'])}; {pc(hl['savings_rate_ex_one_offs'])} "
                                   f"without one-time purchases"),
        ("Net worth", m0(nw["current"]), f"{signed(nw['change'])} this year" if nw["change"] is not None else ""),
    ])
    d.kpi_row(s, Inches(3.4), [
        ("Everyday living", m0(hl["everyday_spending"]), "bills, groceries, kids, shopping, dining"),
        ("Events & trips", m0(hl["events"]), "under trip / holiday / event tags"),
        ("One-time purchases", m0(hl["one_offs"]), "won't repeat"),
        ("Set aside", m0(hl["set_aside"]), "investing and 529s (counted as saved)"),
    ])
    summary = _first_paragraph(n.get("executive_summary"), 520)
    if proj:
        summary = (summary + "  " if summary else "") + (
            f"Full year projected: {m0(proj['full_year_spending'])} spent, savings rate "
            f"{pc(proj['full_year_savings_rate'])}.")
    d.note(s, summary, Inches(5.3), 15)

    # 4. three-year view
    s = d.slide("Three years side by side", "Trend")
    t = r["trend"]
    cats = [f"{x['year']}{' (so far)' if x['partial'] else ''}" for x in t]
    series = [("Income", [x["income"] for x in t]), ("Spending", [x["spending"] for x in t])]
    if proj:
        cats.append(f"{year} (projected)")
        series = [("Income", [x["income"] for x in t] + [proj["full_year_income"]]),
                  ("Spending", [x["spending"] for x in t] + [proj["full_year_spending"]])]
    d.chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, cats, series, MARGIN, Inches(1.5), Inches(7.6), Inches(4.9))
    rows = [[f"{x['year']}{' *' if x['partial'] else ''}", pc(x["savings_rate"]), m0(x["living_spending"])] for x in t]
    d.table(s, ["Year", "Savings rate", "Without one-offs"], rows, Inches(8.6), Inches(1.8), Inches(4.1), size=13)
    d.note(s, "* so far this year. Savings rate counts investing and 529 transfers as saved; payroll 401(k)/HSA "
              "contributions aren't visible to Monarch, so the true rate is higher.", Inches(6.55), 12)

    # 5. income
    s = d.slide("Income", "Where it came from")
    inc = r["income"]
    cats = [c["name"] for c in inc["by_category"]][:6]
    d.chart(s, XL_CHART_TYPE.BAR_CLUSTERED, cats[::-1],
            [(f"{year}", [c["amount"] for c in inc["by_category"]][:6][::-1]),
             (f"{year - 1} (same dates)", [c["prior_amount"] for c in inc["by_category"]][:6][::-1])],
            MARGIN, Inches(1.5), Inches(7.4), Inches(4.8))
    side = [f"Total {m0(inc['total'])}", f"A typical month: {m0(inc['typical_month'])}"]
    for m in inc["irregular_months"]:
        side.append(f"{m['label']}: {m0(m['amount'])} ({m0(m['above_typical'])} above typical)")
    if inc["irregular_share_pct"]:
        side.append(f"{pc(inc['irregular_share_pct'])} of the year's income came from irregular months")
    d.bullets(s, side, Inches(8.4), Inches(1.7), Inches(4.4), Inches(4), 15)
    d.note(s, _first_paragraph(n.get("income_note")))

    # 6. where it went
    s = d.slide("Where the money went", "Spending by category group")
    groups = r["by_group"][:10]
    d.chart(s, XL_CHART_TYPE.BAR_CLUSTERED, [g["name"] for g in groups][::-1],
            [(f"{year}", [g["amount"] for g in groups][::-1]),
             (f"{year - 1} (same dates)", [g["prior_amount"] for g in groups][::-1])],
            MARGIN, Inches(1.5), Inches(7.4), Inches(4.9))
    var = r["by_variability"]
    d.table(s, ["Kind of spending", "Amount", "Share"],
            [[v["name"].replace("_", "-"), m0(v["amount"]), pc(v["share_pct"])] for v in var],
            Inches(8.4), Inches(1.8), Inches(4.3), size=13)
    d.note(s, _first_paragraph(n.get("spending_note")))

    # 7. biggest changes
    s = d.slide("What changed most", "Categories vs the same dates last year")
    cats = [c for g in r["by_group"] for c in g["categories"]]
    ups = sorted(cats, key=lambda c: -(c["change"] or 0))[:7]
    downs = sorted(cats, key=lambda c: c["change"] or 0)[:7]
    d.text(s, "Up", MARGIN, Inches(1.45), Inches(5.8), Inches(0.4), 16, RED, True)
    d.table(s, ["Category", year, year - 1, "Change"],
            [[c["name"], m0(c["amount"]), m0(c["prior_amount"]), signed(c["change"])] for c in ups if (c["change"] or 0) > 0],
            MARGIN, Inches(1.9), Inches(5.9), size=12)
    d.text(s, "Down", Inches(6.85), Inches(1.45), Inches(5.8), Inches(0.4), 16, GREEN, True)
    d.table(s, ["Category", year, year - 1, "Change"],
            [[c["name"], m0(c["amount"]), m0(c["prior_amount"]), signed(c["change"])] for c in downs if (c["change"] or 0) < 0],
            Inches(6.85), Inches(1.9), Inches(5.9), size=12)

    # 8. by month
    s = d.slide("Month by month", "Spending")
    months = [m for m in r["by_month"] if m["month"] <= as_of[:7]]
    d.chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, [m["label"] for m in months],
            [(f"{year}", [m["spending"] for m in months]),
             (f"{year - 1}", [m["prior_spending"] for m in months])],
            MARGIN, Inches(1.5), W - 2 * MARGIN, Inches(4.8))
    big = [m for m in months if m["one_offs"]]
    d.note(s, "One-time purchases inside these months: " + ", ".join(f"{m['label']} {m0(m['one_offs'])}" for m in big)
           + "." if big else "")

    # 8b. by person
    w = r.get("who") or {}
    if w.get("matrix"):
        s = d.slide("Spending by person", f"WHO tags · top {len(w['top_categories'])} categories")
        people = [m for m in w["matrix"] if m["tag"] != "No WHO tag" and (m["total"] or 0) > 0][:9]
        cats = w["top_categories"] + ["Everything else"]
        ch = d.chart(s, XL_CHART_TYPE.BAR_STACKED, [m["tag"].replace("WHO - ", "") for m in people][::-1],
                     [(c, [max(m["cells"].get(c, 0) or 0, 0) for m in people][::-1]) for c in cats],
                     MARGIN, Inches(1.4), Inches(8.4), Inches(5.0))
        palette = [ACCENT, RGBColor(0x2E, 0xA0, 0x8F), RGBColor(0xF2, 0xA1, 0x3B), RGBColor(0xD6, 0x5D, 0x8C),
                   RGBColor(0x8E, 0x6C, 0xD9), RGBColor(0xC7, 0xC7, 0xCC)]
        for i, ser in enumerate(ch.series):
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = palette[i % len(palette)]
        d.table(s, ["Person", "This year", "Last year"],
                [[m["tag"].replace("WHO - ", ""), m0(m["total"]), m0(m["prior_total"])] for m in people],
                Inches(9.3), Inches(1.5), Inches(3.4), size=11)
        d.note(s, f"Savings transfers left out. {pc(w['coverage_pct'])} of this year's transactions carry a WHO tag "
                  f"(last year {pc(w['prior_coverage_pct'])}), so changes partly reflect tagging."
                  + (f" Totals include one-time purchases ({m0(r['headline']['one_offs'])} this year)."
                     if r["headline"]["one_offs"] else ""), Inches(6.55), 12)

    # 8c. everyday vs events by person
    if w.get("matrix") and "everyday" in w["matrix"][0]:
        s = d.slide("Everyday vs events, by person", "Where each person's spending went")
        people = [m for m in w["matrix"] if m["tag"] != "No WHO tag" and (m["total"] or 0) > 0][:9]
        ch = d.chart(s, XL_CHART_TYPE.BAR_STACKED, [m["tag"].replace("WHO - ", "") for m in people][::-1],
                     [("Everyday", [max(m["everyday"] or 0, 0) for m in people][::-1]),
                      ("Events & trips", [max(m["events"] or 0, 0) for m in people][::-1]),
                      ("One-time", [max(m["one_offs"] or 0, 0) for m in people][::-1])],
                     MARGIN, Inches(1.4), Inches(7.4), Inches(5.0))
        for ser, col in zip(ch.series, [ACCENT, RGBColor(0xF2, 0xA1, 0x3B), RGBColor(0xC7, 0xC7, 0xCC)]):
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = col
        rows = []
        for m in people:
            top_ev = next((p["events"][0] for p in w["people"] if p["tag"] == m["tag"] and p.get("events")), None)
            rows.append([m["tag"].replace("WHO - ", ""), m0(m["events"]),
                         f"{top_ev['tag'][:26]} {m0(top_ev['amount'])}" if top_ev else "-"])
        d.table(s, ["Person", "Events", "Biggest event"], rows, Inches(8.2), Inches(1.5), Inches(4.5),
                col_w=[0.24, 0.2, 0.56], num_cols=[1], size=10)

    # 9. events
    s = d.slide("Events, trips and holidays", f"{m0(r['events']['total'])} · {pc(r['events']['share_pct'])} of spending")
    ev = [e for e in r["events"]["items"] if (e["total_cost"] or 0) >= 50][:12]
    if ev:
        d.chart(s, XL_CHART_TYPE.BAR_CLUSTERED, [e["tag"] for e in ev][::-1],
                [("Total cost", [e["total_cost"] for e in ev][::-1])], MARGIN, Inches(1.4), Inches(8.2), Inches(5.1),
                legend=False, labels=True)
    side = [f"{len(r['events']['items'])} tagged events this year"]
    paid_before = [e for e in r["events"]["items"] if e["outside_window_amount"]]
    if paid_before:
        side.append("Total cost includes amounts paid in other years (deposits, January settle-ups).")
    if r["events"].get("untagged_travel"):
        side.append(f"Untagged travel: {m0(r['events']['untagged_travel'])}")
    d.bullets(s, side, Inches(9.1), Inches(1.6), Inches(3.7), Inches(3), 14)
    d.note(s, _first_paragraph(n.get("events_note")))

    # 9b. the biggest events, broken down
    top3 = [e for e in r["events"]["items"] if e.get("by_category")][:3]
    if top3:
        s = d.slide("The biggest events, broken down", "By category and by person")
        colw = Emu(int((W - 2 * MARGIN - Inches(0.5)) / 3))
        for i, e in enumerate(top3):
            x = MARGIN + i * (colw + Inches(0.25))
            d.text(s, e["tag"], x, Inches(1.4), colw, Inches(0.6), 15, INK, True)
            d.text(s, f"{m0(e['total_cost'])} total · {pc(e['share_pct'])} of spending", x, Inches(1.95), colw,
                   Inches(0.35), 11, MUTED)
            cats = e["by_category"][:5]
            rest = (e["amount"] or 0) - sum(c["amount"] or 0 for c in cats)
            crow = [[c["name"], m0(c["amount"])] for c in cats] + ([["Everything else", m0(rest)]] if abs(rest) >= 1 else [])
            d.table(s, ["Category", "Amount"], crow, x, Inches(2.4), colw, col_w=[0.68, 0.32], size=10)
            prow = [[p["name"].replace("WHO - ", ""), m0(p["amount"])] for p in (e.get("by_person") or [])[:4]]
            d.table(s, ["Person", "Amount"], prow, x, Inches(2.4) + Inches(0.36) * (len(crow) + 1) + Inches(0.25),
                    colw, col_w=[0.68, 0.32], size=10)

    # 10. one-offs & vehicles
    s = d.slide("One-time purchases and vehicles", "Left out of next year's everyday budget")
    oo = r["one_offs"]["items"][:6]
    if oo:
        d.table(s, ["Date", "What", "Category", "Amount"],
                [[o["date"], o["merchant"] or "", o["category"] or "", m0(o["amount"])] for o in oo],
                MARGIN, Inches(1.6), Inches(7.2), col_w=[0.18, 0.42, 0.2, 0.2], num_cols=[3], size=13)
    veh = r["vehicles"]["items"]
    if veh:
        d.table(s, ["Vehicle", "This year"], [[v["tag"].split(" - ", 1)[-1], m0(v["amount"])] for v in veh],
                Inches(8.3), Inches(1.6), Inches(4.4), size=13)

    # 11. net worth
    s = d.slide("Net worth", f"{m0(nw['current'])} · {signed(nw['change'])} this year" if nw["change"] is not None else "")
    yrs = nw["by_year"]
    if yrs:
        d.chart(s, XL_CHART_TYPE.COLUMN_CLUSTERED, [str(y["year"]) for y in yrs],
                [("Net worth", [y["value"] for y in yrs])], MARGIN, Inches(1.5), Inches(6.2), Inches(4.6),
                legend=False, labels=True)
    side = []
    if nw.get("bridge"):
        side.append(f"Saved from income: {m0(nw['bridge']['saved'])}")
        side.append(f"Markets, home value, debt and other: {signed(nw['bridge']['market_and_other'])}")
    if nw.get("prior_year_change_same_window") is not None:
        side.append(f"Last year over the same dates: {signed(nw['prior_year_change_same_window'])}")
    worst = sorted([m for m in nw["by_month"] if m["change"] is not None], key=lambda m: m["change"])[:2]
    if worst:
        side.append("Biggest monthly drops: " + ", ".join(f"{m['label']} {signed(m['change'])}" for m in worst))
    for loan in r["data_quality"]["loans_without_asset"]:
        side.append(f"Check: {loan['loan']} ({m0(loan['balance'])} owed) has no matching asset in Monarch")
    d.bullets(s, side, Inches(7.1), Inches(1.6), Inches(5.6), Inches(4.6), 14)
    d.note(s, _first_paragraph(n.get("net_worth_note")))

    # 12. budget check
    b = r["budget"]
    s = d.slide("Budget check", f"Monarch budget vs actual, {b['months']} complete months")
    lines = sorted([ln for ln in b["lines"] if ln["ytd_planned"] or ln["ytd_actual"]], key=lambda ln: -(ln["ytd_over"] or 0))
    over = [ln for ln in lines if (ln["ytd_over"] or 0) > 0][:8]
    under = sorted([ln for ln in lines if (ln["ytd_over"] or 0) < 0], key=lambda ln: ln["ytd_over"])[:8]
    d.text(s, "Over budget", MARGIN, Inches(1.45), Inches(5.8), Inches(0.4), 16, RED, True)
    d.table(s, ["Line", "Planned", "Actual", "Over"],
            [[ln["name"], m0(ln["ytd_planned"]), m0(ln["ytd_actual"]), m0(ln["ytd_over"])] for ln in over],
            MARGIN, Inches(1.9), Inches(5.9), size=12)
    d.text(s, "Under budget", Inches(6.85), Inches(1.45), Inches(5.8), Inches(0.4), 16, GREEN, True)
    d.table(s, ["Line", "Planned", "Actual", "Under"],
            [[ln["name"], m0(ln["ytd_planned"]), m0(ln["ytd_actual"]), m0(-ln["ytd_over"])] for ln in under],
            Inches(6.85), Inches(1.9), Inches(5.9), size=12)
    d.note(s, _first_paragraph(n.get("budget_note")))

    # 13. next year: monthly budget
    s = d.slide(f"Planning {py}: monthly budget", "Proposed from everyday spending; Monarch changes only when approved")
    flagged = [ln for ln in b["lines"] if ln["flag"]][:12]
    short = {"savings": "kept", "fixed bill that has mostly stopped": "stopped",
             "fixed bill at a new steady level": "new level", "12-month": "12-mo avg"}

    def basis(text):
        return next((v for k, v in short.items() if text.startswith(k)), text)

    d.table(s, ["Budget line", "Monarch now", "Proposed", "Change", "Basis"],
            [[ln["name"], m0(ln["current_monthly"]), m0(ln["proposed_monthly"]), signed(ln["change_monthly"]),
              basis(ln["basis"])] for ln in flagged],
            MARGIN, Inches(1.5), Inches(8.2), col_w=[0.32, 0.17, 0.17, 0.16, 0.18], num_cols=[1, 2, 3], size=12)
    sm = r["next_year"]["summary"]
    d.bullets(s, [f"Everyday total: {m0(b['proposed_monthly_total'])} a month (Monarch now {m0(b['current_monthly_total'])})",
                  f"{b['flagged']} lines differ from Monarch by 15%+",
                  f"Everyday for the year: {m0(sm['everyday_annual'])}",
                  "12-mo avg = last 12 full months; stopped / new level = a fixed bill priced at its last 3 months"],
              Inches(9.1), Inches(1.6), Inches(3.7), Inches(4.8), 14)

    # 14. next year: events
    plan = r["next_year"]["events"]
    s = d.slide(f"Planning {py}: events and trips", "High-level estimates, for direction")
    if plan["items"]:
        d.table(s, ["Event", "Kind", "Month", "Estimate"],
                [[e["name"], e["kind"], MONTHS[e["month"] - 1] if e["month"] else "-", m0(e["estimate"])]
                 for e in plan["items"]][:11] + [["Total", "", "", m0(plan["total"])]],
                MARGIN, Inches(1.5), Inches(7.6), col_w=[0.46, 0.18, 0.14, 0.22], num_cols=[3], size=12)
    else:
        ref = [e for e in r["events"]["items"] if (e["total_cost"] or 0) >= 100][:10]
        d.text(s, f"No {py} estimates entered yet. This year's costs, as a starting point:", MARGIN, Inches(1.45),
               Inches(7.6), Inches(0.4), 14, MUTED)
        d.table(s, [f"{year} event", "Total cost"], [[e["tag"], m0(e["total_cost"])] for e in ref],
                MARGIN, Inches(1.9), Inches(7.6), col_w=[0.75, 0.25], size=12)
    d.kpi(s, Inches(8.7), Inches(1.5), Inches(4.0), f"{py} plan", m0(sm["planned_spending"]),
          f"everyday {m0(sm['everyday_annual'])} + events {m0(sm['events_annual'])}")
    d.kpi(s, Inches(8.7), Inches(3.25), Inches(4.0), "Savings rate at this plan",
          pc(sm["savings_rate_at_this_years_income"]),
          f"{pc(sm['savings_rate_without_irregular_income'])} without this year's irregular income")
    d.note(s, _first_paragraph(n.get("looking_ahead")))

    # 15. decisions
    decisions = n.get("decisions") or []
    s = d.slide("Decisions for today")
    if decisions:
        d.bullets(s, [f"{i + 1}.  {x}" for i, x in enumerate(decisions)], MARGIN, Inches(1.6), W - 2 * MARGIN,
                  Inches(5.4), 18)
    else:
        d.text(s, "Add the decisions you reach here.", MARGIN, Inches(1.6), W - 2 * MARGIN, Inches(1), 18, MUTED)
    return d


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render the annual review slide deck.")
    ap.add_argument("--data-file", required=True)
    ap.add_argument("--narrative-file", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    try:
        review = json.loads(Path(args.data_file).read_text(encoding="utf-8"))
        narrative = json.loads(Path(args.narrative_file).read_text(encoding="utf-8")) if args.narrative_file else {}
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": f"can't read input: {exc}"}), file=sys.stderr)
        return 2
    if "headline" not in review:
        print(json.dumps({"error": "data file must be the review JSON from annual_review_store.py build --out"}),
              file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else DEFAULT_OUT_DIR / f"annual-{review['as_of']}-deck.pptx"
    n = build_deck(review, narrative).save(out)
    print(json.dumps({"pptx_path": str(out), "slides": n}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
