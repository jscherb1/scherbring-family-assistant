#!/usr/bin/env python3
"""Renders a self-contained HTML spending-summary report for the
finance-reporter subagent (Phase 2 of the personal-finance program).

Zero-dependency (Python stdlib only), matching the rest of scripts/. This
script does NOT talk to Monarch — the agent gathers data via the `monarch`
MCP tools and hands it in as a JSON payload; this script only shapes that
payload into a consistent HTML report. Reused as-is by Phase 4 (annual
review) at a 12-month rollup.

Usage:
    python scripts/finance_report.py --period weekly|monthly --data-file <path.json> [--out <path.html>]
    python scripts/finance_report.py --period annual --data-file <review.json> --narrative-file <narrative.json> [--out ...]

Annual: --data-file is the review JSON from `annual_review_store.py build --out` (every number comes
from scripts/annual_review.py); --narrative-file is the agent's own writing, rendered verbatim:
{
  "executive_summary": "2-4 sentences: the year in a nutshell.",
  "income_note": "...", "spending_note": "...", "events_note": "...", "net_worth_note": "...",
  "budget_note": "...", "looking_ahead": "...",          (each optional; newlines split paragraphs)
  "decisions": ["Decisions to make at the family meeting, one per line."],
  "data_gaps": ["What would sharpen this."],
  "telegram_highlights": ["2-4 short lines for the Telegram brief."]
}

Weekly/monthly payload shape (fields not applicable to a period may be omitted):
{
  "period_label": "Week of Jul 13-19, 2026",
  "date_range": {"start": "2026-07-13", "end": "2026-07-19"},
  "prior_range": {"start": "2026-07-06", "end": "2026-07-12"},
  "totals": {"income": 0, "expenses": 0, "savings": 0, "savings_rate": 0,
             "prior_expenses": 0},
  "by_category": [{"name": "...", "amount": 0, "prior_amount": 0}],
  "by_who": [{"tag": "WHO - Justin", "amount": 0, "prior_amount": 0}],
  "budget": [{"name": "...", "planned": 0, "actual": 0, "remaining": 0}],
  "net_worth": {"current": 0, "prior": 0},
  "by_month": [{"name": "Jan", "amount": 0}],
  "trends": [
    {"label": "Net worth by year", "points": [{"year": "2024", "value": 0}]},
    {"label": "Total spending by year", "points": [{"year": "2024", "value": 0}]}
  ],
  "narrative": {
    "executive_summary": "2-4 sentences: the year in a nutshell.",
    "income_and_spending": "Paragraph(s), one per newline, on what income/spending did and why.",
    "net_worth_narrative": "Paragraph on what drove net worth change this year.",
    "looking_ahead": "Softer, explicitly-directional commentary - observations, not projections.",
    "data_gaps": ["Specific things that would make this more data-driven."],
    "telegram_highlights": ["2-4 short lines for the Telegram brief."]
  }
}

Prints JSON to stdout: {"html_path": "...", "telegram_summary": "..."}
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from html import escape
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "state" / "finance_reports"

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")


def _err(msg: str) -> int:
    print(json.dumps({"error": msg}), file=sys.stderr)
    return 2


def _fmt_money(value) -> str:
    if value is None:
        return "-"
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


def _fmt_pct(value) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.1f}%"


def _pos(value):
    """Normalize a spend/prior-spend figure to its magnitude. Monarch's
    get_spending_summary reports expenses as negative (cashflow convention),
    but this report always displays spend amounts as positive dollar
    figures — deltas/arrows carry the direction separately."""
    return None if value is None else abs(value)


def _delta_class(current, prior, invert: bool = False) -> str:
    """CSS class for a delta. By default 'up' (increase) is flagged red — right
    for spend, wrong for net worth/income, where invert=True swaps the colors."""
    if current is None or prior is None or current == prior:
        return ""
    increased = current > prior
    if invert:
        increased = not increased
    return "up" if increased else "down"


def _delta_text(current, prior, fmt=None, suffix: str = "vs prior period") -> str:
    if current is None or prior is None or current == prior:
        return ""
    diff = current - prior
    sign = "+" if diff >= 0 else "-"
    return f"{sign}{(fmt or _fmt_money)(abs(diff))} {suffix}"


def _bar_row(label: str, amount, max_amount, prior_amount=None, fmt=None, suffix: str = "vs prior period") -> str:
    pct = 0.0
    if max_amount and max_amount > 0 and amount is not None:
        pct = max(0.0, min(100.0, (amount / max_amount) * 100))
    delta_cls = _delta_class(amount, prior_amount)
    delta_txt = _delta_text(amount, prior_amount, fmt, suffix) if prior_amount is not None else ""
    return f"""
    <div class="bar-row">
      <div class="bar-label">{escape(label)}</div>
      <div class="bar-track"><div class="bar-fill" style="width:{pct:.1f}%"></div></div>
      <div class="bar-amount">{(fmt or _fmt_money)(amount)}
        {f'<span class="delta {delta_cls}">{escape(delta_txt)}</span>' if delta_txt else ''}
      </div>
    </div>"""


def _section_by_category(rows: list) -> str:
    if not rows:
        return ""
    rows = [dict(r, amount=_pos(r.get("amount")), prior_amount=_pos(r.get("prior_amount"))) for r in rows]
    amounts = [r.get("amount") or 0 for r in rows]
    max_amount = max(amounts) if amounts else 0
    body = "\n".join(
        _bar_row(r.get("name", "Unknown"), r.get("amount"), max_amount, r.get("prior_amount"))
        for r in sorted(rows, key=lambda r: r.get("amount") or 0, reverse=True)
    )
    return f"""
    <section>
      <h2>Spending by category</h2>
      {body}
    </section>"""


def _section_by_who(rows: list) -> str:
    if not rows:
        return ""
    rows = [dict(r, amount=_pos(r.get("amount")), prior_amount=_pos(r.get("prior_amount"))) for r in rows]
    amounts = [r.get("amount") or 0 for r in rows]
    max_amount = max(amounts) if amounts else 0
    body = "\n".join(
        _bar_row(r.get("tag", "Unknown"), r.get("amount"), max_amount, r.get("prior_amount"))
        for r in sorted(rows, key=lambda r: r.get("amount") or 0, reverse=True)
    )
    return f"""
    <section>
      <h2>Spending by who</h2>
      {body}
    </section>"""


def _section_budget(rows: list) -> str:
    if not rows:
        return ""
    trs = []
    for r in rows:
        planned = r.get("planned")
        actual = r.get("actual")
        remaining = r.get("remaining")
        over = planned is not None and actual is not None and actual > planned
        trs.append(f"""
        <tr class="{'over' if over else ''}">
          <td>{escape(r.get('name', 'Unknown'))}</td>
          <td>{_fmt_money(planned)}</td>
          <td>{_fmt_money(actual)}</td>
          <td>{_fmt_money(remaining)}</td>
        </tr>""")
    return f"""
    <section>
      <h2>Budget vs. actual</h2>
      <table>
        <thead><tr><th>Category</th><th>Planned</th><th>Actual</th><th>Remaining</th></tr></thead>
        <tbody>{''.join(trs)}</tbody>
      </table>
    </section>"""


def _section_net_worth(nw: dict) -> str:
    if not nw:
        return ""
    current = nw.get("current")
    prior = nw.get("prior")
    delta_cls = _delta_class(current, prior, invert=True)
    delta_txt = _delta_text(current, prior) if prior is not None else ""
    return f"""
    <section>
      <h2>Net worth</h2>
      <div class="stat">
        <div class="stat-value">{_fmt_money(current)}</div>
        {f'<div class="delta {delta_cls}">{escape(delta_txt)}</div>' if delta_txt else ''}
      </div>
    </section>"""


def _section_by_month(rows: list) -> str:
    if not rows:
        return ""
    amounts = [r.get("amount") or 0 for r in rows]
    max_amount = max(amounts) if amounts else 0
    body = "\n".join(
        _bar_row(r.get("name", "Unknown"), r.get("amount"), max_amount)
        for r in rows
    )
    return f"""
    <section>
      <h2>Spending by month</h2>
      {body}
    </section>"""


def _section_trends(trends: list) -> str:
    if not trends:
        return ""
    blocks = []
    for trend in trends:
        points = trend.get("points", [])
        if not points:
            continue
        values = [p.get("value") or 0 for p in points]
        max_value = max(values) if values else 0
        rows_html = "\n".join(
            _bar_row(p.get("year", "Unknown"), p.get("value"), max_value)
            for p in points
        )
        blocks.append(f"""
    <section>
      <h2>{escape(trend.get('label', 'Trend'))}</h2>
      {rows_html}
    </section>""")
    return "".join(blocks)


def _narrative_paragraphs(text: str) -> str:
    """Render one <p> per newline-separated paragraph. Plain text only, escaped."""
    if not text:
        return ""
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    return "\n".join(f"<p>{escape(p)}</p>" for p in paragraphs)


def _section_narrative_block(title: str, text: str) -> str:
    if not text:
        return ""
    return f"""
    <section class="narrative">
      <h2>{escape(title)}</h2>
      {_narrative_paragraphs(text)}
    </section>"""


def _section_data_gaps(gaps: list) -> str:
    if not gaps:
        return ""
    items = "\n".join(f"<li>{escape(g)}</li>" for g in gaps)
    return f"""
    <section class="callout">
      <h2>What would sharpen this</h2>
      <ul>{items}</ul>
    </section>"""


CSS = """
body { font-family: -apple-system, Segoe UI, Helvetica, Arial, sans-serif; background:#f7f7f8; color:#1c1c1e; margin:0; padding:32px; }
.report { max-width:720px; margin:0 auto; background:#fff; border-radius:12px; padding:32px; box-shadow:0 1px 3px rgba(0,0,0,0.08); }
h1 { font-size:22px; margin:0 0 4px; }
.subtitle { color:#6b6b70; font-size:14px; margin:0 0 24px; }
.totals { display:flex; gap:16px; flex-wrap:wrap; margin-bottom:24px; }
.totals .stat { flex:1; min-width:140px; background:#f2f2f5; border-radius:8px; padding:12px 16px; }
.totals .stat-label { font-size:12px; color:#6b6b70; text-transform:uppercase; letter-spacing:0.04em; }
.totals .stat-value { font-size:20px; font-weight:600; margin-top:2px; }
section { margin-bottom:28px; }
h2 { font-size:15px; text-transform:uppercase; letter-spacing:0.03em; color:#3a3a3c; border-bottom:1px solid #e5e5ea; padding-bottom:6px; margin-bottom:12px; }
.bar-row { display:flex; align-items:center; gap:10px; margin-bottom:8px; }
.bar-label { flex:0 0 140px; font-size:13px; color:#3a3a3c; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.bar-track { flex:1; background:#eceef1; border-radius:4px; height:10px; overflow:hidden; }
.bar-fill { background:#5a67f2; height:100%; border-radius:4px; }
.bar-amount { flex:0 0 auto; font-size:13px; font-weight:600; text-align:right; min-width:90px; }
.delta { display:block; font-size:11px; font-weight:400; color:#6b6b70; }
.delta.up { color:#c0392b; }
.delta.down { color:#1e8e5a; }
table { width:100%; border-collapse:collapse; font-size:13px; }
th, td { text-align:left; padding:6px 8px; border-bottom:1px solid #eceef1; }
tr.over td { color:#c0392b; }
.stat { background:#f2f2f5; border-radius:8px; padding:12px 16px; display:inline-block; }
.stat-value { font-size:20px; font-weight:600; }
.narrative p { font-size:14px; line-height:1.5; margin:0 0 10px; color:#2c2c2e; }
.narrative p:last-child { margin-bottom:0; }
.callout { background:#fff8e6; border:1px solid #f0dca0; border-radius:8px; padding:16px 20px; }
.callout h2 { border-bottom:none; margin-bottom:8px; color:#8a6d1d; }
.callout ul { margin:0; padding-left:20px; font-size:13px; color:#5c4a13; }
footer { margin-top:24px; font-size:11px; color:#9a9a9e; }
"""


# ---------------------------------------------------------------------------
# annual review: a family-meeting packet rendered from scripts/annual_review.py's JSON
# ---------------------------------------------------------------------------

ANNUAL_CSS = """
.report.annual { max-width:880px; }
.agenda { background:#f2f2f5; border-radius:8px; padding:12px 16px 12px 36px; font-size:13px; margin:0 0 24px; }
.agenda li { margin:2px 0; }
.totals.two .stat { min-width:180px; }
.stat-sub { font-size:12px; color:#6b6b70; margin-top:2px; }
h3 { font-size:13px; margin:16px 0 6px; color:#3a3a3c; }
td.num, th.num { text-align:right; white-space:nowrap; }
tr.group td { font-weight:600; background:#fafafb; }
tr.sub td:first-child { padding-left:22px; }
tr.flag td { background:#fff8e6; }
.muted { color:#8e8e93; }
.up { color:#c0392b; } .down { color:#1e8e5a; }
.decisions { background:#eef1ff; border:1px solid #c9d0ff; border-radius:8px; padding:16px 20px; }
.decisions h2 { border-bottom:none; color:#2f3aa8; margin-bottom:8px; }
.decisions ol { margin:0; padding-left:22px; font-size:14px; line-height:1.5; }
.note { font-size:12px; color:#6b6b70; margin:6px 0 0; }
.small { font-size:12px; }
.tbl-wrap { overflow-x:auto; }
.report.annual td:first-child { min-width:150px; }
@media (max-width:640px) { body { padding:12px; } .report { padding:18px; } }
"""

AGENDA = [
    ("glance", "The year at a glance"), ("income", "Income"), ("spending", "Where the money went"),
    ("events", "Events, trips and holidays"), ("oneoffs", "One-time purchases and vehicles"),
    ("networth", "Net worth"), ("budget", "Budget check"), ("next", "Planning next year"),
    ("decisions", "Decisions for today"),
]


def _m0(value) -> str:
    """Whole dollars, for tables where cents are noise."""
    if value is None:
        return "-"
    return f"{'-' if value < 0 else ''}${abs(value):,.0f}"


def _p(value) -> str:
    return "-" if value is None else f"{value:.1f}%"


def _chg(cur, prior, invert: bool = False) -> str:
    """'+$1,234' coloured red for more spending (green when invert, e.g. income)."""
    if cur is None or prior is None:
        return ""
    diff = cur - prior
    if abs(diff) < 0.5:
        return '<span class="muted">same</span>'
    worse = diff > 0 if not invert else diff < 0
    return f'<span class="{"up" if worse else "down"}">{"+" if diff > 0 else "-"}{_m0(abs(diff))}</span>'


def _paras(text) -> str:
    return f'<div class="narrative">{_narrative_paragraphs(text)}</div>' if text else ""


def _sec(key: str, title: str, body: str, note: str | None = None) -> str:
    return f"""
    <section id="{key}">
      <h2>{escape(title)}</h2>
      {_paras(note)}
      {body}
    </section>"""


def _tbl(head: list[str], rows: list[str], num_from: int = 1, text: tuple = ()) -> str:
    """Columns from num_from on are right-aligned numbers, except the indexes listed in `text`."""
    ths = "".join(f'<th class="{"num" if i >= num_from and i not in text else ""}">{escape(h)}</th>'
                  for i, h in enumerate(head))
    return f'<div class="tbl-wrap"><table><thead><tr>{ths}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def _tr(cells: list[str], cls: str = "", num_from: int = 1, text: tuple = ()) -> str:
    tds = "".join(f'<td class="{"num" if i >= num_from and i not in text else ""}">{c}</td>'
                  for i, c in enumerate(cells))
    return f'<tr class="{cls}">{tds}</tr>'


BASIS_SHORT = {"savings transfer": "kept (savings)", "fixed bill that has mostly stopped": "stopped",
               "fixed bill at a new steady level": "new level", "12-month everyday average": "12-mo avg"}


def _basis_short(text: str) -> str:
    for prefix, short in BASIS_SHORT.items():
        if (text or "").startswith(prefix):
            return short
    return text or ""


def _bar(label: str, amount, max_amount, prior=None) -> str:
    return _bar_row(label, amount, max_amount, prior, fmt=_m0, suffix="vs last year")


def _tile(label: str, value: str, sub: str = "") -> str:
    return (f'<div class="stat"><div class="stat-label">{escape(label)}</div><div class="stat-value">{value}</div>'
            f'{f"<div class=stat-sub>{sub}</div>" if sub else ""}</div>')


def _annual_glance(r: dict, n: dict) -> str:
    hl, pr, proj, nw = r["headline"], r["prior"], r.get("projection"), r["net_worth"]
    prior_ok = r["prior_window"]["covered"]
    vs = (lambda cur, p, inv=False: f"{_chg(cur, p, inv)} vs same date last year" if prior_ok else "")
    tiles = "".join([
        _tile("Income", _m0(hl["income"]), vs(hl["income"], pr["income"], True)),
        _tile("Spending", _m0(hl["spending"]), vs(hl["spending"], pr["spending"])),
        _tile("Saved", _m0(hl["saved"]), f"savings rate {_p(hl['savings_rate'])}"
              + (f" (last year {_p(pr['savings_rate'])})" if prior_ok else "")),
        _tile("Net worth", _m0(nw["current"]), f"{_chg(nw['change'], 0, True)} this year" if nw["change"] is not None else ""),
    ])
    second = ""
    if proj:
        second = '<div class="totals two">' + "".join([
            _tile("Full year, projected", _m0(proj["full_year_spending"]) + " spent",
                  f"income {_m0(proj['full_year_income'])}; rest of the year from {escape(proj['basis'])}"),
            _tile("Projected savings rate", _p(proj["full_year_savings_rate"]),
                  f"{_p(proj['full_year_savings_rate_ex_one_offs'])} without one-time purchases"),
        ]) + "</div>"
    split = '<div class="totals">' + "".join([
        _tile("Everyday living", _m0(hl["everyday_spending"]), "bills, groceries, kids, shopping, dining"),
        _tile("Events & trips", _m0(hl["events"]), "everything under a trip / holiday / event tag"),
        _tile("One-time purchases", _m0(hl["one_offs"]), "large purchases that won't repeat"),
        _tile("Set aside", _m0(hl["set_aside"]), "investing and 529 transfers (counted as saved)"),
    ]) + "</div>"
    trend_rows = [_tr([f"{t['year']}{' (so far)' if t['partial'] else ''}", _m0(t["income"]), _m0(t["spending"]),
                       _m0(t["living_spending"]), _p(t["savings_rate"])]) for t in r["trend"]]
    trend = "<h3>Three-year view</h3>" + _tbl(["Year", "Income", "Spending", "Without one-offs & set-aside",
                                              "Savings rate"], trend_rows)
    return _sec("glance", "1. The year at a glance",
                f'<div class="totals">{tiles}</div>{second}{split}{trend}', n.get("executive_summary"))


def _annual_income(r: dict, n: dict) -> str:
    inc = r["income"]
    rows = [_tr([escape(c["name"]), _m0(c["amount"]), _m0(c["prior_amount"]), _chg(c["amount"], c["prior_amount"], True),
                 _p(c["share_pct"])]) for c in inc["by_category"]]
    body = _tbl(["Source", "This year", "Last year (same dates)", "Change", "Share"], rows)
    if inc["irregular_months"]:
        months = ", ".join(f"{m['label']} ({_m0(m['amount'])})" for m in inc["irregular_months"])
        body += (f'<p class="note">A typical month brings in about {_m0(inc["typical_month"])}. Irregular months: '
                 f'{escape(months)}, about {_p(inc["irregular_share_pct"])} of the year\'s income above a typical month '
                 f'(bonus or one-time deposits).</p>')
    return _sec("income", "2. Income", body, n.get("income_note"))


def _annual_spending(r: dict, n: dict) -> str:
    rows = []
    for g in r["by_group"]:
        rows.append(_tr([escape(g["name"]), _m0(g["amount"]), _m0(g["prior_amount"]),
                         _chg(g["amount"], g["prior_amount"]), _p(g["share_pct"])], "group"))
        for c in g["categories"]:
            label = escape(c["name"]) + (f' <span class="muted small">(incl. {_m0(c["one_off_amount"])} one-time)</span>'
                                         if c.get("one_off_amount") else "")
            rows.append(_tr([label, _m0(c["amount"]), _m0(c["prior_amount"]), _chg(c["amount"], c["prior_amount"]),
                             _p(c["share_pct"])], "sub"))
    body = _tbl(["Category", "This year", "Last year (same dates)", "Change", "Share"], rows)
    var = r["by_variability"]
    mx = max([v["amount"] or 0 for v in var] or [0])
    body += "<h3>Fixed vs flexible (savings transfers left out)</h3>" + "".join(
        _bar(f"{v['name'].replace('_', '-')} ({_p(v['share_pct'])})", v["amount"], mx) for v in var)
    months = r["by_month"]
    mx = max([m["spending"] or 0 for m in months] or [0])
    last = r["as_of"][:7]
    body += "<h3>By month, compared with the same month last year</h3>" + "".join(
        _bar(m["label"] + (" (so far)" if m["month"] == last and not r["complete"] else ""), m["spending"], mx,
                 m["prior_spending"] if r["prior_window"]["covered"] else None)
        for m in months if m["month"] <= last)
    return _sec("spending", "3. Where the money went", body, n.get("spending_note"))


def _annual_events(r: dict, n: dict) -> str:
    ev = r["events"]
    if not ev["items"]:
        return _sec("events", "4. Events, trips and holidays", '<p class="muted">No event tags this year.</p>',
                    n.get("events_note"))
    small = [e for e in ev["items"] if abs(e["amount"] or 0) < 50]
    rows = [_tr([escape(e["tag"]), _m0(e["amount"]),
                 _m0(e["outside_window_amount"]) if e["outside_window_amount"] else '<span class="muted">-</span>',
                 _m0(e["total_cost"]), _p(e["share_pct"]), str(e["count"]),
                 f'<span class="small">{escape(", ".join(c["name"] for c in e["top_categories"]))}</span>'],
                text=(6,)) for e in ev["items"] if e not in small]
    body = _tbl(["Tag", "This year", "Paid in other years", "Total cost", "Share", "Txns", "Mostly"], rows, text=(6,))
    body += (f'<p class="note">{_m0(ev["total"])} across {len(ev["items"])} tags, {_p(ev["share_pct"])} of the year\'s '
             f'spending. "Paid in other years" is spending under the same tag dated outside this year (a deposit '
             f'paid last year, a December trip settled in January).'
             + (f' Untagged travel this year: {_m0(ev["untagged_travel"])}.' if ev.get("untagged_travel") else "")
             + (" Under $50 this year, not shown: " + escape(", ".join(f'{e["tag"]} ({_m0(e["amount"])})' for e in small))
                + "." if small else "")
             + "</p>")
    return _sec("events", "4. Events, trips and holidays", body, n.get("events_note"))


def _annual_oneoffs(r: dict) -> str:
    oo, veh = r["one_offs"], r["vehicles"]
    body = ""
    if oo["items"]:
        rows = [_tr([escape(o["date"]), escape(o["merchant"] or ""), escape(o["category"] or ""), _m0(o["amount"])],
                    num_from=3) for o in oo["items"]]  # noqa: E501
        body += _tbl(["Date", "Merchant", "Category", "Amount"], rows, num_from=3)
        body += f'<p class="note">{escape(r["definitions"]["one_offs"])}. Left out of next year\'s everyday budget.</p>'
    else:
        body += '<p class="muted">No one-time purchases this year.</p>'
    if veh["items"]:
        rows = [_tr([escape(v["tag"]), _m0(v["amount"]), str(v["count"]),
                     escape(", ".join(c["name"] for c in v["top_categories"]))], text=(3,)) for v in veh["items"]]
        body += "<h3>Vehicles (by VEHICLE tag)</h3>" + _tbl(["Vehicle", "This year", "Txns", "Mostly"], rows, text=(3,))
    return _sec("oneoffs", "5. One-time purchases and vehicles", body)


def _annual_networth(r: dict, n: dict) -> str:
    nw, dq = r["net_worth"], r["data_quality"]
    tiles = [_tile("Start of year", _m0(nw["start"]), escape(nw["start_date"] or "")),
             _tile("Now", _m0(nw["current"]), escape(nw["current_date"] or "")),
             _tile("Change", _chg(nw["change"], 0, True) if nw["change"] is not None else "-",
                   f"last year, same dates: {_chg(nw['prior_year_change_same_window'], 0, True)}"
                   if nw.get("prior_year_change_same_window") is not None else "")]
    if nw.get("bridge"):
        tiles.append(_tile("Of which", f"{_m0(nw['bridge']['saved'])} saved",
                           f"{_m0(nw['bridge']['market_and_other'])} markets, home value, debt and other"))
    body = f'<div class="totals">{"".join(tiles)}</div>'
    yrs = [_tr([str(y["year"]) + (f" (to {y['as_of']})" if not y["as_of"].endswith("12-31") else ""), _m0(y["value"]),
                _chg(y["change"], 0, True) if y["change"] is not None else '<span class="muted">-</span>'])
           for y in nw["by_year"]]
    body += "<h3>By year</h3>" + _tbl(["Year end", "Net worth", "Change"], yrs)
    months = [m for m in nw["by_month"] if m["change"] is not None]
    if months:
        body += "<h3>Month by month</h3>" + _tbl(
            ["Month", "Change"], [_tr([m["label"], _chg(m["change"], 0, True)]) for m in months])
    flags = []
    for loan in dq["loans_without_asset"]:
        flags.append(f"{escape(loan['loan'])} ({_m0(loan['balance'])} owed): {escape(loan['note'])}.")
    if dq["accounts_needing_relink"]:
        flags.append("Accounts that need re-linking in Monarch (their balances may be stale): "
                     + escape(", ".join(dq["accounts_needing_relink"])) + ".")
    if flags:
        body += '<div class="callout"><h2>Check before reading too much into net worth</h2><ul>' + "".join(
            f"<li>{f}</li>" for f in flags) + "</ul></div>"
    return _sec("networth", "6. Net worth", body, n.get("net_worth_note"))


def _annual_budget(r: dict, n: dict) -> str:
    b = r["budget"]
    lines = [ln for ln in b["lines"] if ln["ytd_planned"] or ln["ytd_actual"]]
    lines.sort(key=lambda ln: -(ln["ytd_over"] or 0))
    rows = [_tr([escape(ln["name"]), _m0(ln["ytd_planned"]), _m0(ln["ytd_actual"]),
                 _chg(ln["ytd_actual"], ln["ytd_planned"])], "over" if (ln["ytd_over"] or 0) > 0 else "")
            for ln in lines]
    through = b["through"] or r["as_of"][:7]
    body = (f'<p class="note">Monarch budget vs actual, January through {escape(through)} ({b["months"]} complete '
            f'months). Actuals include events and one-time purchases.</p>' + _tbl(["Budget line", "Planned", "Actual",
                                                                                   "Over / under"], rows))
    return _sec("budget", "7. Budget check", body, n.get("budget_note"))


def _annual_next(r: dict, n: dict) -> str:
    ny, b = r["next_year"], r["budget"]
    s, py = ny["summary"], ny["plan_year"]
    tiles = "".join([
        _tile("Everyday budget", _m0(s["everyday_annual"]), f"{_m0(b['proposed_monthly_total'])} a month"),
        _tile("Events & trips", _m0(s["events_annual"]), escape(s["events_source"])),
        _tile("Set aside", _m0(s["set_aside_annual"]), "investing and 529 transfers"),
        _tile("Savings rate at this plan", _p(s["savings_rate_at_this_years_income"]),
              f"{_p(s['savings_rate_without_irregular_income'])} without this year's irregular income"),
    ])
    body = f'<div class="totals">{tiles}</div>'
    rows = []
    for ln in b["lines"]:
        if ln["set_aside"] or not (ln["current_monthly"] or ln["proposed_monthly"]):
            continue
        rows.append(_tr([escape(ln["name"]), _m0(ln["current_monthly"]), _m0(ln["proposed_monthly"]),
                         _chg(ln["proposed_monthly"], ln["current_monthly"]), _m0(ln["avg_12mo"]), _m0(ln["avg_3mo"]),
                         f'<span class="small">{escape(_basis_short(ln["basis"]))}</span>'],
                        "flag" if ln["flag"] else "", text=(6,)))
    body += (f"<h3>Proposed {py} monthly budget (highlighted: differs from Monarch's)</h3>"
             + _tbl(["Budget line", "Monarch now", "Proposed", "Change", "12-mo avg", "Last 3 mo", "Basis"], rows,
                    text=(6,))
             + f'<p class="note">Built from everyday spending only: tagged events and one-time purchases are planned '
               f'separately below. Basis: <b>12-mo avg</b> = average of the last 12 full months; <b>stopped</b> = a '
               f'fixed bill that has mostly ended, priced at its last 3 months; <b>new level</b> = a fixed bill that '
               f'has settled at a new amount, priced at its last 3 months. Proposed total {_m0(b["proposed_monthly_total"])} a month vs '
               f'{_m0(b["current_monthly_total"])} in Monarch now. Nothing changes in Monarch until you approve '
               f'specific lines.</p>')
    plan = ny["events"]
    if plan["items"]:
        prow = [_tr([escape(e["name"]), escape(e["kind"]), MONTH_NAMES[e["month"] - 1] if e["month"] else "-",
                     _m0(e["estimate"]), escape(e.get("reference_tag") or "")], num_from=3, text=(4,))
                for e in plan["items"]]
        body += f"<h3>{py} event plan ({_m0(plan['total'])})</h3>" + _tbl(
            ["Event", "Kind", "Month", "Estimate", "Based on"], prow, num_from=3, text=(4,))
    else:
        ref = [_tr([escape(e["tag"]), _m0(e["total_cost"])]) for e in r["events"]["items"] if (e["total_cost"] or 0) >= 100]
        body += (f"<h3>{py} event plan</h3><p class=\"note\">No events entered yet. This year's costs, for reference "
                 f"while you set estimates:</p>" + _tbl(["This year's event", "Total cost"], ref))
    return _sec("next", f"8. Planning {py}", body, n.get("looking_ahead"))


MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _annual_decisions(n: dict) -> str:
    items = n.get("decisions") or []
    if not items:
        return ""
    lis = "".join(f"<li>{escape(d)}</li>" for d in items)
    return f'<section id="decisions" class="decisions"><h2>9. Decisions for today</h2><ol>{lis}</ol></section>'


def _annual_appendix(r: dict, n: dict) -> str:
    who = r["who"]
    rows = [_tr([escape(w["name"]), _m0(w["amount"]), _m0(w["prior_amount"]), _p(w["share_pct"])]) for w in who["by_tag"]]
    body = (f'<p class="note">{_p(who["coverage_pct"])} of this year\'s spending transactions carry a WHO tag '
            f'(last year {_p(who["prior_coverage_pct"])}), so year-over-year changes partly reflect tagging, not '
            f'spending.</p>' + _tbl(["WHO tag", "This year", "Last year", "Share"], rows))
    defs = "".join(f"<li><b>{escape(k.replace('_', ' '))}</b>: {escape(v)}</li>" for k, v in r["definitions"].items())
    body += f'<h3>How the numbers are defined</h3><ul class="small">{defs}</ul>'
    dq = r["data_quality"]
    body += (f'<p class="note">Data: Monarch snapshot from {escape(dq["snapshot_starts"] or "?")}; '
             f'{dq["needs_review"]} transactions still need review, {dq["no_who_tag"]} have no WHO tag, '
             f'{dq["uncategorized"]} are uncategorized.</p>')
    return (_sec("appendix", "Appendix: by person, definitions", body)
            + _section_data_gaps(n.get("data_gaps") or []))


def render_annual_html(r: dict, n: dict) -> str:
    title = f"{r['year']} Family Financial Review"
    as_of = datetime.strptime(r["as_of"], "%Y-%m-%d")
    when = (f"Jan 1 - Dec 31, {r['year']}" if r["complete"]
            else f"Jan 1 - {as_of:%b} {as_of.day}, {r['year']}, with the rest of the year projected")
    agenda = "".join(f'<li><a href="#{k}">{escape(t)}</a></li>' for k, t in AGENDA
                     if k != "decisions" or n.get("decisions"))
    sections = [_annual_glance(r, n), _annual_income(r, n), _annual_spending(r, n), _annual_events(r, n),
                _annual_oneoffs(r), _annual_networth(r, n), _annual_budget(r, n), _annual_next(r, n),
                _annual_decisions(n), _annual_appendix(r, n)]
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{CSS}{ANNUAL_CSS}</style>
</head>
<body>
  <div class="report annual">
    <h1>{escape(title)}</h1>
    <p class="subtitle">{escape(when)} &middot; family meeting packet</p>
    <ol class="agenda">{agenda}</ol>
    {''.join(sections)}
    <footer>Numbers from scripts/annual_review.py over the local Monarch snapshot; commentary by the finance-reporter agent.</footer>
  </div>
</body>
</html>"""


def build_annual_telegram(r: dict, n: dict) -> str:
    hl, proj, nw = r["headline"], r.get("projection"), r["net_worth"]
    lines = [f"📊 {r['year']} Family Financial Review"]
    lines.extend(n.get("telegram_highlights") or [])
    lines.append(f"Income {_m0(hl['income'])}, spent {_m0(hl['spending'])}, saved {_m0(hl['saved'])} "
                 f"({_p(hl['savings_rate'])}; {_p(hl['savings_rate_ex_one_offs'])} without one-time purchases)")
    if proj:
        lines.append(f"Full year projected: {_m0(proj['full_year_spending'])} spent, savings rate "
                     f"{_p(proj['full_year_savings_rate'])}")
    if r["events"]["items"]:
        top = ", ".join(f"{e['tag']} {_m0(e['total_cost'])}" for e in r["events"]["items"][:3])
        lines.append(f"Events & trips {_m0(r['events']['total'])}: {top}")
    if nw["current"] is not None and nw["change"] is not None:
        lines.append(f"Net worth {_m0(nw['current'])} ({'+' if nw['change'] >= 0 else '-'}{_m0(abs(nw['change']))} this year)")
    b = r["budget"]
    if b["flagged"]:
        lines.append(f"{b['flagged']} budget lines to revisit for {r['next_year']['plan_year']}; "
                     f"nothing changes in Monarch until you approve.")
    return "\n".join(lines)


def render_html(payload: dict, period: str) -> str:
    if period == "annual":
        return render_annual_html(payload, payload.get("narrative") or {})
    period_label = payload.get("period_label", period.capitalize())
    totals = payload.get("totals", {}) or {}
    income = totals.get("income")
    expenses = _pos(totals.get("expenses"))
    savings = totals.get("savings")
    savings_rate = totals.get("savings_rate")
    prior_expenses = _pos(totals.get("prior_expenses"))
    delta_cls = _delta_class(expenses, prior_expenses)
    delta_txt = _delta_text(expenses, prior_expenses) if prior_expenses is not None else ""

    totals_html = f"""
    <div class="totals">
      <div class="stat"><div class="stat-label">Income</div><div class="stat-value">{_fmt_money(income)}</div></div>
      <div class="stat"><div class="stat-label">Expenses</div><div class="stat-value">{_fmt_money(expenses)}</div>
        {f'<div class="delta {delta_cls}">{escape(delta_txt)}</div>' if delta_txt else ''}
      </div>
      <div class="stat"><div class="stat-label">Savings</div><div class="stat-value">{_fmt_money(savings)}</div></div>
      <div class="stat"><div class="stat-label">Savings rate</div><div class="stat-value">{_fmt_pct(savings_rate)}</div></div>
    </div>"""

    narrative = payload.get("narrative", {}) or {}

    if period == "annual":
        sections = [
            _section_narrative_block("Executive summary", narrative.get("executive_summary")),
            _section_by_who(payload.get("by_who", [])),
            _section_by_category(payload.get("by_category", [])),
            _section_narrative_block("Income & spending", narrative.get("income_and_spending")),
            _section_by_month(payload.get("by_month", [])),
            _section_trends(payload.get("trends", [])),
            _section_budget(payload.get("budget", [])),
            _section_net_worth(payload.get("net_worth", {})),
            _section_narrative_block("What drove net worth", narrative.get("net_worth_narrative")),
            _section_narrative_block("Looking ahead", narrative.get("looking_ahead")),
            _section_data_gaps(narrative.get("data_gaps", [])),
        ]
    else:
        sections = [
            _section_by_who(payload.get("by_who", [])),
            _section_by_category(payload.get("by_category", [])),
        ]
        if period == "monthly":
            sections.append(_section_budget(payload.get("budget", [])))
            sections.append(_section_net_worth(payload.get("net_worth", {})))

    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>{escape(period_label)} — Spending Summary</title>
<style>{CSS}</style>
</head>
<body>
  <div class="report">
    <h1>{escape(period_label)}</h1>
    <p class="subtitle">Spending summary &middot; {escape(period)}</p>
    {totals_html}
    {''.join(sections)}
    <footer>Generated by the finance-reporter subagent.</footer>
  </div>
</body>
</html>"""


def build_telegram_summary(payload: dict, period: str) -> str:
    period_label = payload.get("period_label", period.capitalize())
    totals = payload.get("totals", {}) or {}
    expenses = _pos(totals.get("expenses"))
    prior_expenses = _pos(totals.get("prior_expenses"))
    income = totals.get("income")
    savings_rate = totals.get("savings_rate")
    narrative = payload.get("narrative", {}) or {}

    if period == "annual":
        return build_annual_telegram(payload, narrative)
    lines = [f"📊 {period_label}"]
    if expenses is not None:
        delta = ""
        if prior_expenses is not None:
            diff = expenses - prior_expenses
            arrow = "▲" if diff > 0 else ("▼" if diff < 0 else "→")
            delta = f" ({arrow} {_fmt_money(abs(diff))} vs prior)"
        lines.append(f"Spent {_fmt_money(expenses)}{delta}")
    if income is not None:
        lines.append(f"Income {_fmt_money(income)}")
    if savings_rate is not None:
        lines.append(f"Savings rate {_fmt_pct(savings_rate)}")

    by_who = payload.get("by_who", [])
    if by_who:
        who_rows = [dict(r, amount=_pos(r.get("amount"))) for r in by_who]
        top = sorted(who_rows, key=lambda r: r.get("amount") or 0, reverse=True)[:4]
        who_line = ", ".join(f"{r.get('tag')}: {_fmt_money(r.get('amount'))}" for r in top)
        lines.append(f"By who — {who_line}")

    by_category = payload.get("by_category", [])
    if by_category:
        cat_rows = [dict(r, amount=_pos(r.get("amount"))) for r in by_category]
        top = sorted(cat_rows, key=lambda r: r.get("amount") or 0, reverse=True)[:3]
        cat_line = ", ".join(f"{r.get('name')}: {_fmt_money(r.get('amount'))}" for r in top)
        lines.append(f"Top categories — {cat_line}")

    if period in ("monthly", "annual"):
        nw = payload.get("net_worth", {}) or {}
        if nw.get("current") is not None:
            nw_line = f"Net worth {_fmt_money(nw.get('current'))}"
            if nw.get("prior") is not None:
                diff = nw["current"] - nw["prior"]
                arrow = "▲" if diff > 0 else ("▼" if diff < 0 else "→")
                nw_line += f" ({arrow} {_fmt_money(abs(diff))})"
            lines.append(nw_line)
        budget = payload.get("budget", [])
        over = [b for b in budget if b.get("planned") is not None and b.get("actual") is not None and b["actual"] > b["planned"]]
        if over:
            over_line = ", ".join(b.get("name", "Unknown") for b in over[:3])
            lines.append(f"Over budget — {over_line}")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a finance spending-summary HTML report.")
    parser.add_argument("--period", required=True, choices=["weekly", "monthly", "annual"])
    parser.add_argument("--data-file", required=True, help="Path to a JSON payload file.")
    parser.add_argument("--narrative-file", default=None, help="annual only: the agent's narrative JSON")
    parser.add_argument("--out", default=None, help="Output .html path (default: state/finance_reports/<period>-<end date>.html)")
    args = parser.parse_args(argv)

    data_path = Path(args.data_file)
    if not data_path.exists():
        return _err(f"data file not found: {data_path}")
    try:
        payload = json.loads(data_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return _err(f"invalid JSON in data file: {exc}")

    if args.period == "annual":
        if "headline" not in payload:
            return _err("annual reports take the review JSON from `annual_review_store.py build --out`")
        if args.narrative_file:
            try:
                payload["narrative"] = json.loads(Path(args.narrative_file).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                return _err(f"can't read narrative file: {exc}")
        payload.setdefault("date_range", {"end": payload.get("as_of")})
    html = render_html(payload, args.period)
    telegram_summary = build_telegram_summary(payload, args.period)

    if args.out:
        out_path = Path(args.out)
    else:
        end_date = (payload.get("date_range") or {}).get("end", "unknown-date")
        DEFAULT_OUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = DEFAULT_OUT_DIR / f"{args.period}-{end_date}.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")

    print(json.dumps({"html_path": str(out_path), "telegram_summary": telegram_summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
