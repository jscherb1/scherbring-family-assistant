"""HTML meeting packet for the annual financial review.

Renders the review JSON from scripts/annual_review.py plus the finance-reporter agent's narrative.
Called by `scripts/finance_report.py --period annual` (the CLI). Stdlib only; the page is
self-contained (inline CSS and a small script, no external assets).

Interactive, and still readable without JavaScript:
  - Category groups, people and long lists are <details> blocks (expand / collapse, plus
    "Expand all" / "Collapse all").
  - One-time purchases each get a checkbox at the top. Unchecking one takes it out of every figure on
    the page: each number carries the path of its figure in the review (data-p) and its value with
    everything included (data-b); the review's `toggles.contributions` say how much each purchase adds
    to each path, and the script subtracts the unchecked ones and reformats. The narrative text is
    written by the agent and doesn't change.
"""

from __future__ import annotations

import json
from datetime import datetime
from html import escape

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
OTHER = "Everything else"

AGENDA = [
    ("glance", "The year at a glance"), ("income", "Income"), ("spending", "Where the money went"),
    ("people", "Spending by person"), ("events", "Events, trips and holidays"),
    ("oneoffs", "One-time purchases and vehicles"), ("networth", "Net worth"), ("budget", "Budget check"),
    ("next", "Planning next year"), ("decisions", "Decisions for today"),
]

BASIS_SHORT = {"savings transfer": "kept (savings)", "fixed bill that has mostly stopped": "stopped",
               "fixed bill at a new steady level": "new level", "12-month everyday average": "12-mo avg"}


# ---------------------------------------------------------------------------
# formatting and dynamic values
# ---------------------------------------------------------------------------


def m0(value) -> str:
    if value is None:
        return "-"
    return f"{'-' if value < 0 else ''}${abs(value):,.0f}"


def pc(value) -> str:
    return "-" if value is None else f"{value:.1f}%"


def _signed(value) -> str:
    if value is None:
        return "-"
    if abs(value) < 0.5:
        return "same"
    return f"{'+' if value > 0 else '-'}{m0(abs(value))}"


def _chg_class(value, fmt: str) -> str:
    if value is None or abs(value) < 0.5:
        return "muted"
    worse = value > 0 if fmt == "chg" else value < 0
    return "up" if worse else "down"


FORMATS = {"m0": m0, "pct": pc, "chg": _signed, "chgi": _signed}


def V(value, path: str | None = None, fmt: str = "m0") -> str:
    """A number on the page. With a path, the one-off toggles can change it."""
    text = escape(FORMATS[fmt](value))
    cls = f" {_chg_class(value, fmt)}" if fmt in ("chg", "chgi") else ""
    if path is None or value is None:
        return f'<span class="n{cls}">{text}</span>'
    return f'<span class="v{cls}" data-b="{value}" data-p="{escape(path)}" data-f="{fmt}">{text}</span>'


def _pct_of(part, whole):
    if part is None or not whole:
        return None
    return round(100 * part / whole, 1)


def P(*parts) -> str:
    return "/".join(str(p) for p in parts)


def _paras(text) -> str:
    if not text:
        return ""
    return '<div class="narrative">' + "".join(
        f"<p>{escape(p.strip())}</p>" for p in str(text).split("\n") if p.strip()) + "</div>"


def _sec(key: str, title: str, body: str, note: str | None = None, tools: bool = False) -> str:
    buttons = (f'<span class="tools"><button type="button" onclick="setAll(\'{key}\', true)">Expand all</button>'
               f'<button type="button" onclick="setAll(\'{key}\', false)">Collapse all</button></span>') if tools else ""
    return f'<section id="{key}"><h2>{escape(title)}{buttons}</h2>{_paras(note)}{body}</section>'


def _tbl(head: list[str], rows: list[str], cols: list[int] | None = None, text: tuple = (0,), cls: str = "") -> str:
    """A table; `cols` are % widths (fixed layout, so stacked tables line up); `text` columns are left-aligned."""
    colgroup = "<colgroup>" + "".join(f'<col style="width:{w}%">' for w in cols) + "</colgroup>" if cols else ""
    ths = "".join(f'<th class="{"" if i in text else "num"}">{escape(h)}</th>' for i, h in enumerate(head))
    thead = f"<thead><tr>{ths}</tr></thead>" if head else ""
    fixed = " fixed" if cols else ""
    return (f'<div class="tbl-wrap"><table class="{cls}{fixed}">{colgroup}{thead}<tbody>{"".join(rows)}'
            f'</tbody></table></div>')


def _tr(cells: list[str], cls: str = "", text: tuple = (0,), attrs: str = "") -> str:
    tds = "".join(f'<td class="{"" if i in text else "num"}">{c}</td>' for i, c in enumerate(cells))
    return f'<tr class="{cls}"{attrs}>{tds}</tr>'


def _tile(label: str, value: str, sub: str = "") -> str:
    return (f'<div class="stat"><div class="stat-label">{escape(label)}</div><div class="stat-value">{value}</div>'
            f'{f"<div class=stat-sub>{sub}</div>" if sub else ""}</div>')


def _bars(rows: list[tuple]) -> str:
    """rows: (label, value, path, delta_value or None). Bar widths follow the toggles too."""
    vals = [max(r[1] or 0, 0) for r in rows]
    mx = max(vals or [0]) or 1
    out = []
    for (label, value, path, delta), v in zip(rows, vals):
        fill = (f'<div class="bar-fill" style="width:{v / mx * 100:.1f}%"'
                + (f' data-b="{value}" data-p="{escape(path)}"' if path else "") + "></div>")
        d = f'<span class="delta">{V(delta, path, "chg")} vs last year</span>' if delta is not None else ""
        out.append(f'<div class="bar-row"><div class="bar-label">{escape(label)}</div>'
                   f'<div class="bar-track">{fill}</div><div class="bar-amount">{V(value, path)}{d}</div></div>')
    return f'<div class="bars">{"".join(out)}</div>'


def _fold(summary_cells: list[str], body: str, cols: list[int], open_: bool = False, text: tuple = (0,)) -> str:
    """A collapsible row: the summary is a one-row table with the same columns as the body table."""
    row = _tbl([], [_tr(summary_cells, "group", text)], cols, text)
    return f'<details class="fold"{" open" if open_ else ""}><summary>{row}</summary>{body}</details>'


# ---------------------------------------------------------------------------
# sections
# ---------------------------------------------------------------------------


def _glance(r: dict, n: dict) -> str:
    hl, pr, proj, nw = r["headline"], r["prior"], r.get("projection"), r["net_worth"]
    prior_ok = r["prior_window"]["covered"]

    def vs(cur, prior, path, fmt):
        return f"{V(cur - prior, path, fmt)} vs same date last year" if prior_ok and cur is not None else ""

    tiles = "".join([
        _tile("Income", V(hl["income"], "headline/income"), vs(hl["income"], pr["income"], "headline/income", "chgi")),
        _tile("Spending", V(hl["spending"], "headline/spending"),
              vs(hl["spending"], pr["spending"], "headline/spending", "chg")),
        _tile("Saved", V(hl["saved"], "headline/saved"),
              f"savings rate {V(hl['savings_rate'], 'headline/savings_rate', 'pct')}"
              + (f" (last year {pc(pr['savings_rate'])})" if prior_ok else "")),
        _tile("Net worth", m0(nw["current"]),
              f"{V(nw['change'], None, 'chgi')} this year" if nw["change"] is not None else ""),
    ])
    second = ""
    if proj:
        second = '<div class="totals">' + "".join([
            _tile("Full year, projected", V(proj["full_year_spending"], "projection/full_year_spending") + " spent",
                  f"income {m0(proj['full_year_income'])}; rest of the year from {escape(proj['basis'])}"),
            _tile("Projected savings rate", V(proj["full_year_savings_rate"], "projection/full_year_savings_rate", "pct"),
                  f"{pc(proj['full_year_savings_rate_ex_one_offs'])} without any one-time purchases"),
        ]) + "</div>"
    split = '<div class="totals">' + "".join([
        _tile("Everyday living", V(hl["everyday_spending"], "headline/everyday_spending"),
              "bills, groceries, kids, shopping, dining"),
        _tile("Events & trips", V(hl["events"], "headline/events"), "everything under a trip / holiday / event tag"),
        _tile("One-time purchases", V(hl["one_offs"], "headline/one_offs"), "large purchases that won't repeat"),
        _tile("Set aside", V(hl["set_aside"], "headline/set_aside"), "investing and 529 transfers (counted as saved)"),
    ]) + "</div>"
    trend_rows = [_tr([f"{t['year']}{' (so far)' if t['partial'] else ''}", m0(t["income"]),
                       V(t["spending"], P("trend", t["year"], "spending")),
                       V(t["living_spending"], P("trend", t["year"], "living_spending")),
                       V(t["savings_rate"], P("trend", t["year"], "savings_rate"), "pct")]) for t in r["trend"]]
    trend = "<h3>Three-year view</h3>" + _tbl(
        ["Year", "Income", "Spending", "Without one-offs & set-aside", "Savings rate"], trend_rows)
    return _sec("glance", "1. The year at a glance", f'<div class="totals">{tiles}</div>{second}{split}{trend}',
                n.get("executive_summary"))


def _income(r: dict, n: dict) -> str:
    inc = r["income"]
    rows = [_tr([escape(c["name"]), m0(c["amount"]), m0(c["prior_amount"]), V(c["change"], None, "chgi"),
                 pc(c["share_pct"])]) for c in inc["by_category"]]
    body = _tbl(["Source", "This year", "Last year (same dates)", "Change", "Share"], rows)
    if inc["irregular_months"]:
        months = ", ".join(f"{m['label']} ({m0(m['amount'])})" for m in inc["irregular_months"])
        body += (f'<p class="note">A typical month brings in about {m0(inc["typical_month"])}. Irregular months: '
                 f'{escape(months)}, about {pc(inc["irregular_share_pct"])} of the year\'s income above a typical month '
                 f'(bonus or one-time deposits).</p>')
    return _sec("income", "2. Income", body, n.get("income_note"))


CAT_COLS = [40, 16, 18, 14, 12]


def _cat_cells(label: str, item: dict, base: str) -> list[str]:
    return [label, V(item["amount"], P(base, "amount")), m0(item["prior_amount"]),
            V(item["change"], P(base, "change"), "chg"), V(item["share_pct"], P(base, "share_pct"), "pct")]


def _spending(r: dict, n: dict) -> str:
    head = _tbl(["Category group", "This year", "Last year (same dates)", "Change", "Share"], [], CAT_COLS, cls="head")
    folds = []
    for g in r["by_group"]:
        gp = P("by_group", g["name"])
        rows = []
        for c in g["categories"]:
            label = escape(c["name"]) + (f' <span class="muted small">(incl. {V(c["one_off_amount"], P(gp, "categories", c["name"], "one_off_amount"))} one-time)</span>'
                                         if c.get("one_off_amount") else "")
            rows.append(_tr(_cat_cells(label, c, P(gp, "categories", c["name"])), "sub"))
        folds.append(_fold(_cat_cells(f'{escape(g["name"])} <span class="muted small">({len(g["categories"])})</span>',
                                      g, gp), _tbl([], rows, CAT_COLS), CAT_COLS))
    body = head + "".join(folds) + '<p class="note">Click a group to see its categories.</p>'
    var = r["by_variability"]
    body += "<h3>Fixed vs flexible (savings transfers left out)</h3>" + _bars(
        [(v["name"].replace("_", "-"), v["amount"], P("by_variability", v["name"], "amount"), None) for v in var])
    last = r["as_of"][:7]
    covered = r["prior_window"]["covered"]
    body += "<h3>By month, compared with the same month last year</h3>" + _bars(
        [(m["label"] + (" (so far)" if m["month"] == last and not r["complete"] else ""), m["spending"],
          P("by_month", m["month"], "spending"), (m["spending"] - m["prior_spending"]) if covered else None)
         for m in r["by_month"] if m["month"] <= last])
    return _sec("spending", "3. Where the money went", body, n.get("spending_note"), tools=True)


def _people(r: dict, n: dict) -> str:
    w = r["who"]
    if not w.get("matrix"):
        return ""
    cats = w["top_categories"] + [OTHER]
    head = ["Person"] + cats + ["Total", "Last year", "Change"]
    rows = []
    for m in w["matrix"]:
        mp = P("who/matrix", m["tag"])
        label = escape(m["tag"].replace("WHO - ", ""))
        rows.append(_tr([label] + [V(m["cells"].get(c, 0), P(mp, "cells", c)) for c in cats]
                        + [f'<b>{V(m["total"], P(mp, "total"))}</b>', m0(m["prior_total"]),
                           V(m["change"], P(mp, "change"), "chg")], "muted-row" if m["tag"] == "No WHO tag" else ""))
    rows.append(_tr(["<b>All</b>"] + [V(w["column_totals"][c], P("who/column_totals", c)) for c in cats]
                    + [f'<b>{V(w["total"], "who/total")}</b>', "", ""], "group"))
    body = _tbl(head, rows, cls="matrix")
    body += (f'<p class="note">Top {len(w["top_categories"])} categories by spending, the rest in "{OTHER}". Savings '
             f'transfers left out; a transaction with two WHO tags counts for both. {pc(w["coverage_pct"])} of this '
             f'year\'s spending transactions carry a WHO tag (last year {pc(w["prior_coverage_pct"])}), so changes '
             f'against last year partly reflect tagging, not spending.</p>')
    srows = []
    for m in w["matrix"]:
        mp = P("who/matrix", m["tag"])
        srows.append(_tr([escape(m["tag"].replace("WHO - ", "")), V(m.get("everyday"), P(mp, "everyday")),
                          V(m.get("events"), P(mp, "events")), V(m.get("one_offs"), P(mp, "one_offs")),
                          f'<b>{V(m["total"], P(mp, "total"))}</b>',
                          V(_pct_of(m.get("events"), m["total"]), None, "pct")],
                         "muted-row" if m["tag"] == "No WHO tag" else ""))
    st = w.get("split_totals") or {}
    srows.append(_tr(["<b>All</b>", V(st.get("everyday"), "who/split_totals/everyday"),
                      V(st.get("events"), "who/split_totals/events"), V(st.get("one_offs"), "who/split_totals/one_offs"),
                      f'<b>{V(w["total"], "who/total")}</b>', V(_pct_of(st.get("events"), w["total"]), None, "pct")],
                     "group"))
    body += ("<h3>Everyday vs events, by person</h3>"
             + _tbl(["Person", "Everyday", "Events & trips", "One-time", "Total", "Events share"], srows)
             + '<p class="note">Everyday = everything not under an event/trip tag and not a one-time purchase. Open a '
               'person below to see which events their spending went to.</p>')
    pcols = [46, 18, 20, 16]
    folds = []
    by_tag = {m["tag"]: m for m in w["matrix"]}
    for person in w["people"]:
        pp = P("who/people", person["tag"])
        mrow = by_tag.get(person["tag"], {})
        prow = [_tr([escape(c["name"]), V(c["amount"], P(pp, "categories", c["name"], "amount")), m0(c["prior_amount"]),
                     V(c["amount"] - c["prior_amount"], P(pp, "categories", c["name"], "amount"), "chg")], "sub")
                for c in person["categories"]]
        if person.get("events"):
            prow.append(_tr(['<span class="subhead">Events &amp; trips</span>', V(mrow.get("events"),
                             P("who/matrix", person["tag"], "events")), "", ""], "sub"))
            prow += [_tr([f'<span class="indent">{escape(e["tag"])}</span>', m0(e["amount"]), "", ""], "sub")
                     for e in person["events"]]
        folds.append(_fold([escape(person["tag"].replace("WHO - ", "")), V(person["total"], P(pp, "total")),
                            m0(mrow.get("prior_total")),
                            V(mrow.get("change"), P("who/matrix", person["tag"], "change"), "chg")],
                           _tbl([], prow, pcols), pcols))
    body += ("<h3>Each person's top categories and events</h3>"
             + _tbl(["Person / category", "This year", "Last year", "Change"], [], pcols, cls="head") + "".join(folds))
    return _sec("people", "4. Spending by person", body, n.get("people_note"), tools=True)


def _events(r: dict, n: dict) -> str:
    ev = r["events"]
    if not ev["items"]:
        return _sec("events", "5. Events, trips and holidays", '<p class="muted">No event tags this year.</p>',
                    n.get("events_note"))
    shown = [e for e in ev["items"] if abs(e["amount"] or 0) >= 50]
    small = [e for e in ev["items"] if abs(e["amount"] or 0) < 50]
    head = ["Event / trip tag", "This year", "Paid in other years", "Total cost", "Share", "Txns", "Mostly"]
    ecols = [27, 11, 13, 11, 8, 6, 24]

    def mini(title, items, total):
        rows = [_tr([escape(i["name"].replace("WHO - ", "")), m0(i["amount"]), pc(_pct_of(i["amount"], total))])
                for i in items]
        return f'<div class="mini"><h4>{title}</h4>' + _tbl([], rows) + "</div>"

    def fold(e):
        summary = [escape(e["tag"]), m0(e["amount"]),
                   m0(e["outside_window_amount"]) if e["outside_window_amount"] else '<span class="muted">-</span>',
                   m0(e["total_cost"]), V(e["share_pct"], P("events/items", e["tag"], "share_pct"), "pct"),
                   str(e["count"]), f'<span class="small">{escape(", ".join(c["name"] for c in e["top_categories"]))}</span>']
        detail = ('<div class="minis">' + mini("By category", e.get("by_category") or [], e["amount"])
                  + mini("By person", e.get("by_person") or [], e["amount"]) + "</div>")
        return _fold(summary, detail, ecols, text=(0, 6))

    body = _tbl(head, [], ecols, text=(0, 6), cls="head") + "".join(fold(e) for e in shown[:10])
    if len(shown) > 10:
        body += (f'<details class="more"><summary>Show {len(shown) - 10} more</summary>'
                 + "".join(fold(e) for e in shown[10:]) + "</details>")
    body += '<p class="note">Click an event to see it by category and by person (WHO tag).</p>'
    body += (f'<p class="note">{m0(ev["total"])} across {len(ev["items"])} tags, '
             f'{V(ev["share_pct"], "events/share_pct", "pct")} of the year\'s spending. "Paid in other years" is '
             f'spending under the same tag dated outside this year (a deposit paid last year, a December trip settled '
             f'in January).'
             + (f' Untagged travel this year: {m0(ev["untagged_travel"])}.' if ev.get("untagged_travel") else "")
             + (" Under $50 this year, not shown: " + escape(", ".join(f'{e["tag"]} ({m0(e["amount"])})' for e in small))
                + "." if small else "") + "</p>")
    return _sec("events", "5. Events, trips and holidays", body, n.get("events_note"), tools=True)


def _oneoffs(r: dict) -> str:
    oo, veh = r["one_offs"], r["vehicles"]
    body = ""
    if oo["items"]:
        rows = [_tr([escape(o["date"]), escape(o["merchant"] or ""), escape(o["category"] or ""), m0(o["amount"])],
                    text=(0, 1, 2), attrs=f' data-oid="{escape(str(o.get("id", "")))}"') for o in oo["items"]]
        body += _tbl(["Date", "Merchant", "Category", "Amount"], rows, text=(0, 1, 2))
        body += (f'<p class="note">{escape(r["definitions"]["one_offs"])}. Left out of next year\'s everyday budget. '
                 f'Use the checkboxes at the top to see the whole report with or without each one.</p>')
    else:
        body += '<p class="muted">No one-time purchases this year.</p>'
    if veh["items"]:
        rows = [_tr([escape(v["tag"]), V(v["amount"], P("vehicles/items", v["tag"], "amount")), str(v["count"]),
                     escape(", ".join(c["name"] for c in v["top_categories"]))], text=(0, 3)) for v in veh["items"]]
        body += "<h3>Vehicles (by VEHICLE tag)</h3>" + _tbl(["Vehicle", "This year", "Txns", "Mostly"], rows, text=(0, 3))
    return _sec("oneoffs", "6. One-time purchases and vehicles", body)


def _networth(r: dict, n: dict) -> str:
    nw, dq = r["net_worth"], r["data_quality"]
    tiles = [_tile("Start of year", m0(nw["start"]), escape(nw["start_date"] or "")),
             _tile("Now", m0(nw["current"]), escape(nw["current_date"] or "")),
             _tile("Change", V(nw["change"], None, "chgi") if nw["change"] is not None else "-",
                   f"last year, same dates: {V(nw['prior_year_change_same_window'], None, 'chgi')}"
                   if nw.get("prior_year_change_same_window") is not None else "")]
    if nw.get("bridge"):
        tiles.append(_tile("Of which", f"{V(nw['bridge']['saved'], 'net_worth/bridge/saved')} saved",
                           f"{V(nw['bridge']['market_and_other'], 'net_worth/bridge/market_and_other')} markets, "
                           f"home value, debt and other"))
    body = f'<div class="totals">{"".join(tiles)}</div>'
    yrs = [_tr([str(y["year"]) + (f" (to {y['as_of']})" if not y["as_of"].endswith("12-31") else ""), m0(y["value"]),
                V(y["change"], None, "chgi") if y["change"] is not None else '<span class="muted">-</span>'])
           for y in nw["by_year"]]
    body += "<h3>By year</h3>" + _tbl(["Year end", "Net worth", "Change"], yrs)
    months = [m for m in nw["by_month"] if m["change"] is not None]
    if months:
        body += ('<details class="more"><summary>Month by month</summary>'
                 + _tbl(["Month", "Change"], [_tr([m["label"], V(m["change"], None, "chgi")]) for m in months])
                 + "</details>")
    flags = [f"{escape(loan['loan'])} ({m0(loan['balance'])} owed): {escape(loan['note'])}."
             for loan in dq["loans_without_asset"]]
    if dq["accounts_needing_relink"]:
        flags.append("Accounts that need re-linking in Monarch (their balances may be stale): "
                     + escape(", ".join(dq["accounts_needing_relink"])) + ".")
    if flags:
        body += '<div class="callout"><h2>Check before reading too much into net worth</h2><ul>' + "".join(
            f"<li>{f}</li>" for f in flags) + "</ul></div>"
    return _sec("networth", "7. Net worth", body, n.get("net_worth_note"))


def _budget(r: dict, n: dict) -> str:
    b = r["budget"]
    lines = [ln for ln in b["lines"] if ln["ytd_planned"] or ln["ytd_actual"]]
    lines.sort(key=lambda ln: -(ln["ytd_over"] or 0))

    def row(ln):
        bp = P("budget/lines", ln["line_id"])
        return _tr([escape(ln["name"]), m0(ln["ytd_planned"]), V(ln["ytd_actual"], P(bp, "ytd_actual")),
                    V(ln["ytd_over"], P(bp, "ytd_over"), "chg")], "over" if (ln["ytd_over"] or 0) > 0 else "")

    over = [ln for ln in lines if (ln["ytd_over"] or 0) > 0]
    rest = [ln for ln in lines if (ln["ytd_over"] or 0) <= 0]
    through = b["through"] or r["as_of"][:7]
    body = (f'<p class="note">Monarch budget vs actual spending, January through {escape(through)} ({b["months"]} '
            f'complete months). Actuals include events and one-time purchases.</p>'
            + _tbl(["Over budget", "Planned", "Actual", "Over / under"], [row(ln) for ln in over])
            + (f'<details class="more"><summary>{len(rest)} lines at or under budget</summary>'
               + _tbl(["Budget line", "Planned", "Actual", "Over / under"], [row(ln) for ln in rest]) + "</details>"
               if rest else ""))
    return _sec("budget", "8. Budget check", body, n.get("budget_note"))


def _next(r: dict, n: dict) -> str:
    ny, b = r["next_year"], r["budget"]
    s, py = ny["summary"], ny["plan_year"]
    tiles = "".join([
        _tile("Everyday budget", m0(s["everyday_annual"]), f"{m0(b['proposed_monthly_total'])} a month"),
        _tile("Events & trips", m0(s["events_annual"]), escape(s["events_source"])),
        _tile("Set aside", m0(s["set_aside_annual"]), "investing and 529 transfers"),
        _tile("Savings rate at this plan", pc(s["savings_rate_at_this_years_income"]),
              f"{pc(s['savings_rate_without_irregular_income'])} without this year's irregular income"),
    ])
    body = f'<div class="totals">{tiles}</div>'

    def basis(text):
        return next((v for k, v in BASIS_SHORT.items() if (text or "").startswith(k)), text or "")

    def row(ln):
        return _tr([escape(ln["name"]), m0(ln["current_monthly"]), m0(ln["proposed_monthly"]),
                    V(ln["change_monthly"], None, "chg"), m0(ln["avg_12mo"]), m0(ln["avg_3mo"]),
                    f'<span class="small">{escape(basis(ln["basis"]))}</span>'], "flag" if ln["flag"] else "",
                   text=(0, 6))

    lines = [ln for ln in b["lines"] if not ln["set_aside"] and (ln["current_monthly"] or ln["proposed_monthly"])]
    head = ["Budget line", "Monarch now", "Proposed", "Change", "12-mo avg", "Last 3 mo", "Basis"]
    flagged = [ln for ln in lines if ln["flag"]]
    others = [ln for ln in lines if not ln["flag"]]
    body += (f"<h3>Proposed {py} monthly budget: {len(flagged)} lines that differ from Monarch's</h3>"
             + _tbl(head, [row(ln) for ln in flagged], text=(0, 6))
             + (f'<details class="more"><summary>{len(others)} lines that stay about the same</summary>'
                + _tbl(head, [row(ln) for ln in others], text=(0, 6)) + "</details>" if others else "")
             + f'<p class="note">Built from everyday spending only: tagged events and one-time purchases are planned '
               f'separately below. Basis: <b>12-mo avg</b> = average of the last 12 full months; <b>stopped</b> = a '
               f'fixed bill that has mostly ended, priced at its last 3 months; <b>new level</b> = a fixed bill that '
               f'has settled at a new amount, priced at its last 3 months. Proposed total '
               f'{m0(b["proposed_monthly_total"])} a month vs {m0(b["current_monthly_total"])} in Monarch now. '
               f'Nothing changes in Monarch until you approve specific lines.</p>')
    plan = ny["events"]
    if plan["items"]:
        prow = [_tr([escape(e["name"]), escape(e["kind"]), MONTHS[e["month"] - 1] if e["month"] else "-",
                     m0(e["estimate"]), escape(e.get("reference_tag") or "")], text=(0, 1, 2, 4))
                for e in plan["items"]]
        body += f"<h3>{py} event plan ({m0(plan['total'])})</h3>" + _tbl(
            ["Event", "Kind", "Month", "Estimate", "Based on"], prow, text=(0, 1, 2, 4))
    else:
        ref = [_tr([escape(e["tag"]), m0(e["total_cost"])]) for e in r["events"]["items"] if (e["total_cost"] or 0) >= 100]
        body += (f"<h3>{py} event plan</h3><p class=\"note\">No events entered yet. This year's costs, for reference "
                 f"while you set estimates:</p>" + _tbl(["This year's event", "Total cost"], ref))
    return _sec("next", f"9. Planning {py}", body, n.get("looking_ahead"))


def _decisions(n: dict) -> str:
    items = n.get("decisions") or []
    if not items:
        return ""
    lis = "".join(f"<li>{escape(d)}</li>" for d in items)
    return f'<section id="decisions" class="decisions"><h2>10. Decisions for today</h2><ol>{lis}</ol></section>'


def _appendix(r: dict, n: dict) -> str:
    defs = "".join(f"<li><b>{escape(k.replace('_', ' '))}</b>: {escape(v)}</li>" for k, v in r["definitions"].items())
    dq = r["data_quality"]
    body = (f'<ul class="small">{defs}</ul><p class="note">Data: Monarch snapshot from '
            f'{escape(dq["snapshot_starts"] or "?")}; {dq["needs_review"]} transactions still need review, '
            f'{dq["no_who_tag"]} have no WHO tag, {dq["uncategorized"]} are uncategorized.</p>')
    gaps = n.get("data_gaps") or []
    if gaps:
        body += ('<div class="callout"><h2>What would sharpen this</h2><ul>'
                 + "".join(f"<li>{escape(g)}</li>" for g in gaps) + "</ul></div>")
    return _sec("appendix", "Appendix: how the numbers are defined", body)


def _toggle_bar(r: dict) -> str:
    t = r.get("toggles") or {}
    if not t.get("items"):
        return ""
    boxes = "".join(
        f'<label><input type="checkbox" checked value="{escape(i["id"])}" onchange="applyToggles()"> '
        f'{escape(i["label"])} <b>{m0(i["amount"])}</b></label>' for i in t["items"])
    return (f'<div class="toggles" id="toggles"><span class="toggles-title">One-time purchases included:</span>{boxes}'
            f'<span class="toggles-note" id="toggles-note">Uncheck one to see every number without it.</span></div>')


CSS = """
body { font-family: -apple-system, Segoe UI, Helvetica, Arial, sans-serif; background:#f7f7f8; color:#1c1c1e; margin:0; padding:32px; }
.report { max-width:960px; margin:0 auto; background:#fff; border-radius:12px; padding:32px; box-shadow:0 1px 3px rgba(0,0,0,0.08); }
h1 { font-size:22px; margin:0 0 4px; }
.subtitle { color:#6b6b70; font-size:14px; margin:0 0 24px; }
section { margin-bottom:32px; }
h2 { font-size:15px; text-transform:uppercase; letter-spacing:0.03em; color:#3a3a3c; border-bottom:1px solid #e5e5ea; padding-bottom:6px; margin-bottom:12px; display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
h3 { font-size:13px; margin:18px 0 6px; color:#3a3a3c; }
.tools { margin-left:auto; display:flex; gap:6px; text-transform:none; letter-spacing:0; }
.tools button { font-size:12px; border:1px solid #d1d1d6; background:#fff; border-radius:6px; padding:3px 8px; cursor:pointer; color:#3a3a3c; }
.agenda { background:#f2f2f5; border-radius:8px; padding:12px 16px 12px 36px; font-size:13px; margin:0 0 24px; columns:2; }
.totals { display:flex; gap:12px; flex-wrap:wrap; margin-bottom:12px; }
.stat { flex:1; min-width:170px; background:#f2f2f5; border-radius:8px; padding:12px 16px; }
.stat-label { font-size:12px; color:#6b6b70; text-transform:uppercase; letter-spacing:0.04em; }
.stat-value { font-size:20px; font-weight:600; margin-top:2px; }
.stat-sub { font-size:12px; color:#6b6b70; margin-top:2px; }
.narrative p { font-size:14px; line-height:1.5; margin:0 0 10px; color:#2c2c2e; }
.tbl-wrap { overflow-x:auto; }
table { width:100%; border-collapse:collapse; font-size:13px; }
table.fixed { table-layout:fixed; }
th, td { text-align:left; padding:6px 8px; border-bottom:1px solid #eceef1; overflow:hidden; text-overflow:ellipsis; }
th { font-size:12px; color:#6b6b70; font-weight:600; }
td.num, th.num { text-align:right; white-space:nowrap; }
tr.group td { font-weight:600; }
tr.sub td:first-child { padding-left:26px; }
tr.over td:first-child { color:#c0392b; }
tr.flag td { background:#fff8e6; }
tr.muted-row td { color:#8e8e93; }
tr.off td { text-decoration:line-through; color:#8e8e93; }
table.head { margin-bottom:0; }
table.head th:first-child { padding-left:26px; }
table.matrix td, table.matrix th { white-space:nowrap; }
details.fold { border-bottom:1px solid #eceef1; }
details.fold > summary { list-style:none; cursor:pointer; position:relative; }
details.fold > summary::-webkit-details-marker { display:none; }
details.fold > summary td { border-bottom:none; white-space:nowrap; }
details.fold > summary td:first-child { padding-left:26px; }
details.fold > summary::before { content:"\\25B8"; position:absolute; left:8px; top:7px; font-size:12px; color:#8e8e93; transition:transform .15s; }
details.fold[open] > summary::before { transform:rotate(90deg); }
details.fold > summary:hover td { background:#f7f7fa; }
details.fold .tbl-wrap table { background:#fbfbfd; }
details.more { margin-top:6px; }
details.more > summary { cursor:pointer; font-size:13px; color:#5a67f2; padding:4px 0; }
.bar-row { display:flex; align-items:center; gap:10px; margin-bottom:8px; }
.bar-label { flex:0 0 120px; font-size:13px; color:#3a3a3c; }
.bar-track { flex:1; background:#eceef1; border-radius:4px; height:10px; overflow:hidden; }
.bar-fill { background:#5a67f2; height:100%; border-radius:4px; transition:width .2s; }
.bar-amount { flex:0 0 150px; font-size:13px; font-weight:600; text-align:right; }
.delta { display:block; font-size:11px; font-weight:400; color:#6b6b70; }
.up { color:#c0392b; } .down { color:#1e8e5a; } .muted { color:#8e8e93; }
.small { font-size:12px; }
.subhead { font-weight:600; color:#3a3a3c; }
.indent { padding-left:14px; color:#3a3a3c; }
.minis { display:flex; gap:20px; flex-wrap:wrap; padding:6px 8px 12px 26px; background:#fbfbfd; }
.mini { flex:1 1 260px; }
.mini h4 { font-size:12px; margin:6px 0 2px; color:#6b6b70; text-transform:uppercase; letter-spacing:0.03em; }
.mini td { padding:3px 6px; font-size:12px; }
.note { font-size:12px; color:#6b6b70; margin:6px 0 0; }
.callout { background:#fff8e6; border:1px solid #f0dca0; border-radius:8px; padding:16px 20px; margin-top:14px; }
.callout h2 { border-bottom:none; margin-bottom:8px; color:#8a6d1d; }
.callout ul { margin:0; padding-left:20px; font-size:13px; color:#5c4a13; }
.decisions { background:#eef1ff; border:1px solid #c9d0ff; border-radius:8px; padding:16px 20px; }
.decisions h2 { border-bottom:none; color:#2f3aa8; margin-bottom:8px; }
.decisions ol { margin:0; padding-left:22px; font-size:14px; line-height:1.5; }
.toggles { position:sticky; top:0; z-index:5; background:#eef1ff; border:1px solid #c9d0ff; border-radius:8px; padding:10px 14px; margin:0 0 20px; display:flex; flex-wrap:wrap; gap:8px 18px; align-items:center; font-size:13px; }
.toggles-title { font-weight:600; color:#2f3aa8; }
.toggles label { cursor:pointer; white-space:nowrap; }
.toggles-note { color:#6b6b70; font-size:12px; flex-basis:100%; }
.toggles.excluding { background:#fff1e6; border-color:#f3c9a0; }
.v.changed { background:#fff1e6; border-radius:3px; }
footer { margin-top:24px; font-size:11px; color:#9a9a9e; }
@media (max-width:640px) { body { padding:8px; } .report { padding:16px; } .agenda { columns:1; } .bar-label { flex-basis:80px; } .bar-amount { flex-basis:110px; } .toggles { position:static; } .toggles label { white-space:normal; } }
@media print { .toggles, .tools { display:none; } }
"""

SCRIPT = """
const T = JSON.parse(document.getElementById('toggle-data').textContent || '{}');
const fmtMoney = v => (v < 0 ? '-' : '') + '$' + Math.round(Math.abs(v)).toLocaleString('en-US');
const FMT = {
  m0: fmtMoney,
  pct: v => v.toFixed(1) + '%',
  chg: v => Math.abs(v) < 0.5 ? 'same' : (v > 0 ? '+' : '-') + fmtMoney(Math.abs(v)),
};
FMT.chgi = FMT.chg;
function excluded() {
  return [...document.querySelectorAll('#toggles input')].filter(i => !i.checked).map(i => i.value);
}
function value(el, ids) {
  let v = parseFloat(el.dataset.b);
  for (const id of ids) v -= ((T.contributions || {})[id] || {})[el.dataset.p] || 0;
  return v;
}
function applyToggles() {
  const ids = excluded();
  document.querySelectorAll('.v[data-p]').forEach(el => {
    const v = value(el, ids), f = el.dataset.f;
    el.textContent = FMT[f](v);
    el.classList.toggle('changed', ids.length > 0 && Math.abs(v - parseFloat(el.dataset.b)) >= 0.05);
    if (f === 'chg' || f === 'chgi') {
      el.classList.remove('up', 'down', 'muted');
      el.classList.add(Math.abs(v) < 0.5 ? 'muted' : ((f === 'chg' ? v > 0 : v < 0) ? 'up' : 'down'));
    }
  });
  document.querySelectorAll('.bars').forEach(g => {
    const fills = [...g.querySelectorAll('.bar-fill[data-p]')];
    if (!fills.length) return;
    const vs = fills.map(f => Math.max(0, value(f, ids)));
    const mx = Math.max(...vs) || 1;
    fills.forEach((f, i) => { f.style.width = (vs[i] / mx * 100).toFixed(1) + '%'; });
  });
  document.querySelectorAll('tr[data-oid]').forEach(tr => tr.classList.toggle('off', ids.includes(tr.dataset.oid)));
  const bar = document.getElementById('toggles'), note = document.getElementById('toggles-note');
  if (bar) {
    bar.classList.toggle('excluding', ids.length > 0);
    note.textContent = ids.length ? 'Showing every number without the unchecked purchase(s); changed figures are highlighted. The written commentary doesn\\'t change.'
                                  : 'Uncheck one to see every number without it.';
  }
}
function setAll(section, open) {
  document.querySelectorAll('#' + section + ' details').forEach(d => { d.open = open; });
}
window.addEventListener('beforeprint', () => document.querySelectorAll('details').forEach(d => { d.open = true; }));
"""


def render(r: dict, n: dict) -> str:
    title = f"{r['year']} Family Financial Review"
    as_of = datetime.strptime(r["as_of"], "%Y-%m-%d")
    when = (f"Jan 1 - Dec 31, {r['year']}" if r["complete"]
            else f"Jan 1 - {as_of:%b} {as_of.day}, {r['year']}, with the rest of the year projected")
    agenda = "".join(f'<li><a href="#{k}">{escape(t)}</a></li>' for k, t in AGENDA
                     if k != "decisions" or n.get("decisions"))
    sections = [_glance(r, n), _income(r, n), _spending(r, n), _people(r, n), _events(r, n), _oneoffs(r),
                _networth(r, n), _budget(r, n), _next(r, n), _decisions(n), _appendix(r, n)]
    data = json.dumps(r.get("toggles") or {}).replace("</", "<\\/")
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{CSS}</style>
</head>
<body>
  <div class="report">
    <h1>{escape(title)}</h1>
    <p class="subtitle">{escape(when)} &middot; family meeting packet</p>
    {_toggle_bar(r)}
    <ol class="agenda">{agenda}</ol>
    {''.join(sections)}
    <footer>Numbers from scripts/annual_review.py over the local Monarch snapshot; commentary by the finance-reporter agent.</footer>
  </div>
<script type="application/json" id="toggle-data">{data}</script>
<script>{SCRIPT}</script>
</body>
</html>"""


def telegram(r: dict, n: dict) -> str:
    hl, proj, nw = r["headline"], r.get("projection"), r["net_worth"]
    lines = [f"📊 {r['year']} Family Financial Review"]
    lines.extend(n.get("telegram_highlights") or [])
    lines.append(f"Income {m0(hl['income'])}, spent {m0(hl['spending'])}, saved {m0(hl['saved'])} "
                 f"({pc(hl['savings_rate'])}; {pc(hl['savings_rate_ex_one_offs'])} without one-time purchases)")
    if proj:
        lines.append(f"Full year projected: {m0(proj['full_year_spending'])} spent, savings rate "
                     f"{pc(proj['full_year_savings_rate'])}")
    if r["events"]["items"]:
        top = ", ".join(f"{e['tag']} {m0(e['total_cost'])}" for e in r["events"]["items"][:3])
        lines.append(f"Events & trips {m0(r['events']['total'])}: {top}")
    if nw["current"] is not None and nw["change"] is not None:
        lines.append(f"Net worth {m0(nw['current'])} ({'+' if nw['change'] >= 0 else '-'}{m0(abs(nw['change']))} this year)")
    b = r["budget"]
    if b["flagged"]:
        lines.append(f"{b['flagged']} budget lines to revisit for {r['next_year']['plan_year']}; "
                     f"nothing changes in Monarch until you approve.")
    return "\n".join(lines)
