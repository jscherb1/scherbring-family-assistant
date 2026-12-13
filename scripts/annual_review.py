"""Annual financial review: the shared service behind the family's year-end money meeting.

Zero-dependency (Python stdlib only). Every number comes from the local Monarch snapshot
(money_* tables, filled by scripts/money_sync.py; `--mode history` backfills earlier years), so the
report, the slide deck, the finance-reporter agent and the dashboard all see the same figures.

Front ends, all thin wrappers over this module:
  - scripts/annual_review_store.py   the CLI the finance-reporter (and finance) agents run
  - scripts/finance_report.py        renders the review JSON (+ the agent's narrative) as HTML
  - scripts/annual_deck.py           renders it as a .pptx slide deck
  - dashboard/data/finance.py        the Reports & planning page and its /api twins

What it stores: only next year's plan (event estimates, annual_event_plan) and the proposed monthly
budget (annual_budget_proposals). Monarch's budget is never changed from here; the finance agent
applies a proposal only after the user approves it, then marks it applied.

Definitions (the advisor view, stated in the report):
  spending          every expense-type transaction not hidden from reports (Monarch's own total)
  set aside         the savings-transfer groups (Transfer to Invest, 529s): money saved, not spent
  one-offs          large one-time purchases (config: one_off_categories, or one transaction of at least
                    one_off_threshold that isn't a fixed bill and isn't part of a tagged event)
  living spending   spending minus set-aside minus one-offs: the cost of ordinary life plus events
  savings rate      (income - spending + set aside) / income
  events            every non-WHO tag (trips, holidays, parties), by transaction date; VEHICLE - * tags are
                    reported separately; ignore_tags are left out

Every function takes an optional `db_path`. Failures raise AnnualReviewError with a CLI-style code:
1 = not found, 2 = bad input.
"""

from __future__ import annotations

import json
import re
import sqlite3
import statistics
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "state" / "agent_results.db"
SCHEMA_PATH = REPO_ROOT / "state" / "schema.sql"

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
EVENT_KINDS = ("vacation", "holiday", "event", "other")
PROPOSAL_STATUSES = ("proposed", "applied", "declined")

CONFIG_DEFAULTS = {
    "one_off_threshold": "2500",                    # one transaction this big counts as a one-off
    "one_off_categories": "Rivian",                 # whole categories that are one-offs (comma separated)
    "savings_groups": "Savings Transfers",          # category groups that are money set aside, not spent
    "ignore_tags": "Retail Sync,Receipt Import,Reimbursable,Work",  # bookkeeping tags, not events
    "vehicle_tag_prefix": "VEHICLE",
    "proposal_flag_pct": "15",                      # flag a proposed budget line this far from Monarch's
    "proposal_flag_min": "25",                      # ... and at least this many dollars a month
    "irregular_income_factor": "1.75",              # a month this far above the median holds a bonus
    "who_top_categories": "5",                      # spending by person: named categories before "Everything else"
}
NUMERIC_KEYS = {"one_off_threshold", "proposal_flag_pct", "proposal_flag_min", "irregular_income_factor",
                "who_top_categories"}
OTHER = "Everything else"
NO_WHO = "No WHO tag"

# Words that say nothing about which asset a loan pays for.
_LOAN_STOPWORDS = {"account", "loan", "auto", "mortgage", "installment", "inactive", "the", "bank", "credit",
                   "line", "home", "equity", "direct", "unsub", "sub", "stafford", "payment"}


class AnnualReviewError(Exception):
    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.message = message
        self.code = code


# ---------------------------------------------------------------------------
# plumbing
# ---------------------------------------------------------------------------


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return conn


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


def _pct(part: float | None, whole: float | None) -> float | None:
    if part is None or not whole:
        return None
    return round(100 * part / whole, 1)


def _same_date(d: date, year: int) -> date:
    try:
        return d.replace(year=year)
    except ValueError:  # Feb 29
        return d.replace(year=year, day=28)


def _is_who(tag: str) -> bool:
    return tag.startswith("WHO") or tag in {"Adults", "Kids", "Family"}


def _csv(value: str) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------


def get_config(db_path=None) -> dict:
    conn = connect(db_path)
    try:
        stored = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM annual_review_config")}
    finally:
        conn.close()
    return {**CONFIG_DEFAULTS, **stored}


def set_config(key: str, value: str, db_path=None) -> dict:
    if key not in CONFIG_DEFAULTS:
        raise AnnualReviewError(f"unknown setting {key!r}; known: {', '.join(sorted(CONFIG_DEFAULTS))}")
    if key in NUMERIC_KEYS:
        try:
            if float(value) < 0:
                raise ValueError
        except ValueError:
            raise AnnualReviewError(f"{key} must be a non-negative number") from None
    conn = connect(db_path)
    try:
        conn.execute("INSERT INTO annual_review_config(key, value) VALUES(?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))
        conn.commit()
    finally:
        conn.close()
    return get_config(db_path)


class _Rules:
    """Config parsed once per build."""

    def __init__(self, cfg: dict):
        self.one_off_threshold = float(cfg["one_off_threshold"])
        self.one_off_categories = set(_csv(cfg["one_off_categories"]))
        self.savings_groups = set(_csv(cfg["savings_groups"]))
        self.ignore_tags = set(_csv(cfg["ignore_tags"]))
        self.vehicle_prefix = cfg["vehicle_tag_prefix"].strip()
        self.flag_pct = float(cfg["proposal_flag_pct"])
        self.flag_min = float(cfg["proposal_flag_min"])
        self.irregular_factor = float(cfg["irregular_income_factor"])
        self.who_top = max(1, int(float(cfg["who_top_categories"])))

    def event_tags(self, tags: list[str]) -> list[str]:
        return [t for t in tags if not _is_who(t) and t not in self.ignore_tags and not self.is_vehicle(t)]

    def is_vehicle(self, tag: str) -> bool:
        return bool(self.vehicle_prefix) and tag.startswith(self.vehicle_prefix)


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------


def _load(conn, start: date, end: date) -> list[dict]:
    rows = conn.execute(
        "SELECT id, date, amount, merchant, category_id, category, category_group, group_type, tags_json, "
        "has_who_tag FROM money_transactions WHERE date BETWEEN ? AND ? AND hide_from_reports = 0 ORDER BY date",
        (start.isoformat(), end.isoformat())).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["tags"] = json.loads(d.pop("tags_json") or "[]")
        out.append(d)
    return out


def _budget_lines(conn, month: str | None = None) -> list[dict]:
    """The budget lines of one month (default: the latest month on file)."""
    if month is None:
        row = conn.execute("SELECT MAX(month) AS m FROM money_budget_lines").fetchone()
        month = row["m"] if row else None
    if not month:
        return []
    return [dict(r) for r in conn.execute("SELECT * FROM money_budget_lines WHERE month = ?", (month,))]


class _LineMap:
    """Which Monarch budget line a transaction falls under: its category's line, else its group's."""

    def __init__(self, lines: list[dict]):
        self.by_cat = {ln["line_id"]: ln for ln in lines if ln["level"] == "category"}
        self.by_cat_name = {ln["name"]: ln for ln in lines if ln["level"] == "category"}
        self.by_group = {ln["group_name"]: ln for ln in lines if ln["level"] == "group"}
        self.lines = lines

    def line(self, t: dict) -> dict | None:
        return (self.by_cat.get(str(t.get("category_id"))) or self.by_cat_name.get(t.get("category"))
                or self.by_group.get(t.get("category_group")))

    def variability(self, t: dict) -> str:
        ln = self.line(t)
        return (ln or {}).get("variability") or "flexible"  # Monarch's default when none is set


def _spend(t: dict) -> float:
    return -t["amount"]


def _expenses(txns: list[dict]) -> list[dict]:
    return [t for t in txns if t["group_type"] == "expense"]


def _classify(txns: list[dict], rules: _Rules, lines: _LineMap) -> None:
    """Mark each expense as set_aside / one_off / event in place."""
    for t in txns:
        if t["group_type"] != "expense":
            continue
        t["set_aside"] = t["category_group"] in rules.savings_groups
        t["events"] = rules.event_tags(t["tags"])
        big = _spend(t) >= rules.one_off_threshold and lines.variability(t) != "fixed" and not t["events"]
        t["one_off"] = not t["set_aside"] and (t["category"] in rules.one_off_categories or big)


# ---------------------------------------------------------------------------
# the review
# ---------------------------------------------------------------------------


def _headline(txns: list[dict]) -> dict:
    exp = _expenses(txns)
    income = sum(t["amount"] for t in txns if t["group_type"] == "income")
    spending = sum(_spend(t) for t in exp)
    set_aside = sum(_spend(t) for t in exp if t.get("set_aside"))
    one_offs = sum(_spend(t) for t in exp if t.get("one_off"))
    events = sum(_spend(t) for t in exp if t.get("events") and not t.get("set_aside") and not t.get("one_off"))
    saved = income - spending + set_aside
    return {
        "income": _r(income), "spending": _r(spending), "set_aside": _r(set_aside), "one_offs": _r(one_offs),
        "events": _r(events), "living_spending": _r(spending - set_aside - one_offs),
        "everyday_spending": _r(spending - set_aside - one_offs - events),
        "cash_flow": _r(income - spending),
        "cash_flow_rate": _pct(income - spending, income),
        "saved": _r(saved), "savings_rate": _pct(saved, income),
        "savings_rate_ex_one_offs": _pct(saved + one_offs, income),
    }


def _with_prior(cur: dict[str, float], prior: dict[str, float], total: float) -> list[dict]:
    out = []
    for name in set(cur) | set(prior):
        a, p = cur.get(name, 0.0), prior.get(name, 0.0)
        if abs(a) < 0.005 and abs(p) < 0.005:
            continue
        out.append({"name": name, "amount": _r(a), "prior_amount": _r(p), "change": _r(a - p),
                    "share_pct": _pct(a, total)})
    return sorted(out, key=lambda r: -r["amount"])


def _by_group(cur: list[dict], prior: list[dict], lines: _LineMap) -> list[dict]:
    total = sum(_spend(t) for t in _expenses(cur))
    g_cur, g_pri = defaultdict(float), defaultdict(float)
    c_cur, c_pri = defaultdict(lambda: defaultdict(float)), defaultdict(lambda: defaultdict(float))
    one_off = defaultdict(float)
    var = {}
    for t in _expenses(cur):
        g = t["category_group"] or "Uncategorized"
        c = t["category"] or "Uncategorized"
        g_cur[g] += _spend(t)
        c_cur[g][c] += _spend(t)
        if t.get("one_off"):
            one_off[c] += _spend(t)
        var[c] = lines.variability(t)
    for t in _expenses(prior):
        g = t["category_group"] or "Uncategorized"
        g_pri[g] += _spend(t)
        c_pri[g][t["category"] or "Uncategorized"] += _spend(t)
    groups = _with_prior(g_cur, g_pri, total)
    for g in groups:
        cats = _with_prior(c_cur[g["name"]], c_pri[g["name"]], total)
        for c in cats:
            c["variability"] = var.get(c["name"], "flexible")
            c["one_off_amount"] = _r(one_off.get(c["name"], 0.0))
        g["categories"] = cats
    return groups


def _by_variability(txns: list[dict], lines: _LineMap) -> list[dict]:
    totals = defaultdict(float)
    for t in _expenses(txns):
        if t.get("set_aside"):
            continue
        totals["one-off" if t.get("one_off") else lines.variability(t)] += _spend(t)
    whole = sum(totals.values())
    order = ["fixed", "flexible", "non_monthly", "one-off"]
    return [{"name": k, "amount": _r(totals[k]), "share_pct": _pct(totals[k], whole)} for k in order if k in totals]


def _by_month(cur: list[dict], prior: list[dict], year: int) -> list[dict]:
    rows = {m: {"month": f"{year}-{m:02d}", "label": MONTHS[m - 1], "spending": 0.0, "income": 0.0,
                "one_offs": 0.0, "events": 0.0, "prior_spending": 0.0} for m in range(1, 13)}
    for t in cur:
        m = int(t["date"][5:7])
        if t["group_type"] == "income":
            rows[m]["income"] += t["amount"]
        elif t["group_type"] == "expense":
            rows[m]["spending"] += _spend(t)
            if t.get("one_off"):
                rows[m]["one_offs"] += _spend(t)
            elif t.get("events") and not t.get("set_aside"):
                rows[m]["events"] += _spend(t)
    for t in _expenses(prior):
        rows[int(t["date"][5:7])]["prior_spending"] += _spend(t)
    return [{k: (_r(v) if isinstance(v, float) else v) for k, v in r.items()} for r in rows.values()]


def _income(cur: list[dict], prior: list[dict], months: list[dict], rules: _Rules) -> dict:
    total = sum(t["amount"] for t in cur if t["group_type"] == "income")
    c_cur, c_pri = defaultdict(float), defaultdict(float)
    for t in cur:
        if t["group_type"] == "income":
            c_cur[t["category"] or "Uncategorized"] += t["amount"]
    for t in prior:
        if t["group_type"] == "income":
            c_pri[t["category"] or "Uncategorized"] += t["amount"]
    seen = [m["income"] for m in months if m["income"]]
    median = statistics.median(seen) if seen else 0.0
    irregular = [{"month": m["month"], "label": m["label"], "amount": m["income"],
                  "above_typical": _r(m["income"] - median)}
                 for m in months if median and m["income"] > rules.irregular_factor * median]
    return {"total": _r(total), "by_category": _with_prior(c_cur, c_pri, total),
            "typical_month": _r(median), "irregular_months": irregular,
            "irregular_share_pct": _pct(sum(i["above_typical"] for i in irregular), total)}


def _people(t: dict) -> list[str]:
    """The WHO tags on a transaction, or the "No WHO tag" bucket."""
    return [x for x in t["tags"] if _is_who(x)] or [NO_WHO]


def _tag_rows(txns: list[dict], pick, total_spend: float, outside: dict[str, float]) -> list[dict]:
    agg = {}
    for t in _expenses(txns):
        for tag in pick(t):
            a = agg.setdefault(tag, {"tag": tag, "amount": 0.0, "count": 0, "first_date": t["date"],
                                     "last_date": t["date"], "cats": defaultdict(float),
                                     "who": defaultdict(float)})
            a["amount"] += _spend(t)
            a["count"] += 1
            a["last_date"] = t["date"]
            a["cats"][t["category"] or "Uncategorized"] += _spend(t)
            for who in _people(t):
                a["who"][who] += _spend(t)
    out = []
    for a in agg.values():
        cats = sorted(a.pop("cats").items(), key=lambda kv: -kv[1])
        who = sorted(a.pop("who").items(), key=lambda kv: (kv[0] == NO_WHO, -kv[1]))
        out.append({**a, "amount": _r(a["amount"]), "share_pct": _pct(a["amount"], total_spend),
                    "top_categories": [{"name": k, "amount": _r(v)} for k, v in cats[:3]],
                    "by_category": [{"name": k, "amount": _r(v)} for k, v in cats if abs(v) >= 0.005],
                    "by_person": [{"name": k, "amount": _r(v)} for k, v in who if abs(v) >= 0.005],
                    "outside_window_amount": _r(outside.get(a["tag"], 0.0)),
                    "total_cost": _r(a["amount"] + outside.get(a["tag"], 0.0))})
    return sorted(out, key=lambda r: -r["amount"])


def _outside(conn, tags: set[str], start: date, end: date) -> dict[str, float]:
    """Spending under these tags dated outside [start, end] (a trip booked last year, say)."""
    if not tags:
        return {}
    out = defaultdict(float)
    for r in conn.execute("SELECT amount, tags_json FROM money_transactions WHERE (date < ? OR date > ?) "
                          "AND hide_from_reports = 0 AND group_type = 'expense' AND tags_json != '[]'",
                          (start.isoformat(), end.isoformat())):
        for tag in json.loads(r["tags_json"]):
            if tag in tags:
                out[tag] += -r["amount"]
    return out


def _one_offs(txns: list[dict]) -> list[dict]:
    rows = [{"id": t["id"], "date": t["date"], "merchant": t["merchant"], "category": t["category"],
             "amount": _r(_spend(t)),
             "tags": [x for x in t["tags"] if not _is_who(x)]} for t in _expenses(txns) if t.get("one_off")]
    return sorted(rows, key=lambda r: -r["amount"])


def _projection(conn, cur_hl: dict, as_of: date, rules: _Rules, lines: _LineMap) -> dict | None:
    """Rest of the year (as_of+1 .. Dec 31), from last year's same weeks with one-offs removed, so
    December's holidays are in it. Falls back to the last 90 days' pace when last year isn't on file."""
    year_end = date(as_of.year, 12, 31)
    if as_of >= year_end:
        return None
    start_ly, end_ly = _same_date(as_of + timedelta(days=1), as_of.year - 1), date(as_of.year - 1, 12, 31)
    basis_txns = _load(conn, start_ly, end_ly)
    covered = conn.execute("SELECT MIN(date) AS d FROM money_transactions").fetchone()["d"]
    if covered and covered <= start_ly.isoformat() and basis_txns:
        _classify(basis_txns, rules, lines)
        basis = f"last year's {start_ly:%b %d} - Dec 31 (one-offs removed)"
        exp = [t for t in _expenses(basis_txns) if not t.get("one_off")]
        rest_spend = sum(_spend(t) for t in exp)
        rest_income = sum(t["amount"] for t in basis_txns if t["group_type"] == "income")
        rest_set_aside = sum(_spend(t) for t in exp if t.get("set_aside"))
    else:
        trail = _load(conn, as_of - timedelta(days=89), as_of)
        _classify(trail, rules, lines)
        days = (year_end - as_of).days / 90
        basis = "the last 90 days' pace (last year's December isn't on file)"
        exp = [t for t in _expenses(trail) if not t.get("one_off")]
        rest_spend = days * sum(_spend(t) for t in exp)
        rest_income = days * sum(t["amount"] for t in trail if t["group_type"] == "income")
        rest_set_aside = days * sum(_spend(t) for t in exp if t.get("set_aside"))
    income = cur_hl["income"] + rest_income
    spending = cur_hl["spending"] + rest_spend
    set_aside = cur_hl["set_aside"] + rest_set_aside
    saved = income - spending + set_aside
    return {"basis": basis, "rest_of_year_spending": _r(rest_spend), "rest_of_year_income": _r(rest_income),
            "full_year_spending": _r(spending), "full_year_income": _r(income), "full_year_saved": _r(saved),
            "full_year_savings_rate": _pct(saved, income),
            "full_year_savings_rate_ex_one_offs": _pct(saved + cur_hl["one_offs"], income)}


def _networth(conn, year: int, as_of: date) -> dict:
    def on_or_before(d: date) -> tuple[str, float] | None:
        r = conn.execute("SELECT date, value FROM money_networth_history WHERE date <= ? ORDER BY date DESC LIMIT 1",
                         (d.isoformat(),)).fetchone()
        return (r["date"], r["value"]) if r else None

    def first_on_or_after(d: date) -> tuple[str, float] | None:
        r = conn.execute("SELECT date, value FROM money_networth_history WHERE date >= ? ORDER BY date LIMIT 1",
                         (d.isoformat(),)).fetchone()
        return (r["date"], r["value"]) if r else None

    start = on_or_before(date(year - 1, 12, 31)) or first_on_or_after(date(year, 1, 1))
    now = on_or_before(as_of)
    p_start = on_or_before(date(year - 2, 12, 31)) or first_on_or_after(date(year - 1, 1, 1))
    p_now = on_or_before(_same_date(as_of, year - 1))
    years = []
    for y in range(year - 2, year + 1):
        end = on_or_before(min(date(y, 12, 31), as_of))
        if end and end[0] >= f"{y}-01-01":
            years.append({"year": y, "value": _r(end[1]), "as_of": end[0]})
    for i, y in enumerate(years):
        y["change"] = _r(y["value"] - years[i - 1]["value"]) if i else None
    # the biggest single-month moves this year, so a sudden drop gets looked at
    monthly = []
    prev = start
    for m in range(1, as_of.month + 1):
        end_m = min((date(year, m, 1) + timedelta(days=32)).replace(day=1) - timedelta(days=1), as_of)
        cur = on_or_before(end_m)
        if cur and prev:
            monthly.append({"month": f"{year}-{m:02d}", "label": MONTHS[m - 1], "change": _r(cur[1] - prev[1])})
        prev = cur or prev
    return {
        "start": _r(start[1]) if start else None, "start_date": start[0] if start else None,
        "current": _r(now[1]) if now else None, "current_date": now[0] if now else None,
        "change": _r(now[1] - start[1]) if now and start else None,
        "prior_same_date": _r(p_now[1]) if p_now else None,
        "prior_year_change_same_window": _r(p_now[1] - p_start[1]) if p_now and p_start else None,
        "by_year": years, "by_month": monthly,
    }


def _loans_without_asset(conn) -> list[dict]:
    accts = [dict(r) for r in conn.execute("SELECT name, type, balance, is_asset, hidden FROM money_accounts")]
    assets = [a for a in accts if a["is_asset"] and not a["hidden"]]
    has_home = any(a["type"] == "real_estate" for a in assets)
    words = " ".join(a["name"].lower() for a in assets)
    out = []
    for a in accts:
        if a["type"] != "loan" or a["hidden"] or not a["balance"] or abs(a["balance"]) < 1:
            continue
        name = a["name"].lower()
        if "mortgage" in name and has_home:
            continue
        tokens = [w for w in re.findall(r"[a-z]{4,}", name) if w not in _LOAN_STOPWORDS]
        if tokens and not any(w in words for w in tokens):
            out.append({"loan": a["name"], "balance": _r(abs(a["balance"])),
                        "note": "no matching asset account in Monarch, so net worth counts the debt but not what "
                                "it bought (add the asset as a manual account)"})
    return out


def _data_quality(conn, cur: list[dict], start: date, end: date) -> dict:
    exp = _expenses(cur)
    relink = [r["name"] for r in conn.execute(
        "SELECT name FROM money_accounts WHERE hidden = 0 AND (update_required = 1 OR disconnected_at IS NOT NULL)")]
    cov = conn.execute("SELECT MIN(date) AS d FROM money_transactions").fetchone()["d"]
    review = conn.execute("SELECT COUNT(*) AS n FROM money_transactions WHERE needs_review = 1 AND pending = 0 "
                          "AND date BETWEEN ? AND ?", (start.isoformat(), end.isoformat())).fetchone()["n"]
    return {
        "snapshot_starts": cov,
        "loans_without_asset": _loans_without_asset(conn),
        "accounts_needing_relink": relink,
        "uncategorized": sum(1 for t in exp if (t["category"] or "Uncategorized") == "Uncategorized"),
        "no_who_tag": sum(1 for t in exp if not t["has_who_tag"]),
        "needs_review": review,
    }


def _who(cur: list[dict], prior: list[dict], top_n: int) -> dict:
    """Spending by person (WHO tag) and category. The named categories are chosen from spending without
    one-offs, so the columns stay the same whether a large purchase is included or not; the rest goes to
    "Everything else". Spending with no WHO tag is its own row, so the rows add up to the year's spending
    (savings transfers left out)."""
    people = _people
    def spend_rows(txns):
        return [t for t in _expenses(txns) if not t.get("set_aside")]

    cur_rows, prior_rows = spend_rows(cur), spend_rows(prior)
    by_cat = defaultdict(float)
    for t in cur_rows:
        if not t.get("one_off"):
            by_cat[t["category"] or "Uncategorized"] += _spend(t)
    top = [c for c, _ in sorted(by_cat.items(), key=lambda kv: -kv[1])[:top_n]]

    tot, ptot = defaultdict(float), defaultdict(float)
    split = defaultdict(lambda: {"everyday": 0.0, "events": 0.0, "one_offs": 0.0})
    person_events = defaultdict(lambda: defaultdict(float))
    cells = defaultdict(lambda: defaultdict(float))
    cats, pcats = defaultdict(lambda: defaultdict(float)), defaultdict(lambda: defaultdict(float))
    for t in cur_rows:
        c = t["category"] or "Uncategorized"
        kind = "one_offs" if t.get("one_off") else ("events" if t.get("events") else "everyday")
        for who in people(t):
            tot[who] += _spend(t)
            cells[who][c if c in top else OTHER] += _spend(t)
            cats[who][c] += _spend(t)
            split[who][kind] += _spend(t)
            if kind == "events":
                for ev in t["events"]:
                    person_events[who][ev] += _spend(t)
    for t in prior_rows:
        for who in people(t):
            ptot[who] += _spend(t)
            pcats[who][t["category"] or "Uncategorized"] += _spend(t)

    def own_top(who):
        base = {c: a for c, a in cats[who].items()}
        ranked = sorted(((c, a) for c, a in base.items()), key=lambda kv: -kv[1])
        # rank on spending without one-offs, like the columns
        no_oo = defaultdict(float)
        for t in cur_rows:
            if not t.get("one_off") and who in people(t):
                no_oo[t["category"] or "Uncategorized"] += _spend(t)
        named = [c for c, _ in sorted(no_oo.items(), key=lambda kv: -kv[1])[:top_n]]
        rows = [{"name": c, "amount": _r(base.get(c, 0.0)), "prior_amount": _r(pcats[who].get(c, 0.0))} for c in named]
        rest = sum(a for c, a in ranked if c not in named)
        prest = sum(a for c, a in pcats[who].items() if c not in named)
        rows.append({"name": OTHER, "amount": _r(rest), "prior_amount": _r(prest)})
        return rows

    names = sorted(set(tot) | set(ptot), key=lambda w: (w == NO_WHO, -tot.get(w, 0.0)))
    total = sum(tot.values())
    matrix = [{"tag": w, "cells": {c: _r(cells[w].get(c, 0.0)) for c in top + [OTHER]}, "total": _r(tot.get(w, 0.0)),
               "everyday": _r(split[w]["everyday"]), "events": _r(split[w]["events"]),
               "one_offs": _r(split[w]["one_offs"]),
               "prior_total": _r(ptot.get(w, 0.0)), "change": _r(tot.get(w, 0.0) - ptot.get(w, 0.0)),
               "share_pct": _pct(tot.get(w, 0.0), total)} for w in names]
    column_totals = {c: _r(sum(cells[w].get(c, 0.0) for w in names)) for c in top + [OTHER]}

    def coverage(txns):
        exp = _expenses(txns)
        return _pct(sum(1 for t in exp if t["has_who_tag"]), len(exp))

    return {"top_categories": top, "matrix": matrix, "column_totals": column_totals, "total": _r(total),
            "people": [{"tag": w, "total": _r(tot.get(w, 0.0)), "categories": own_top(w),
                        "events": [{"tag": e, "amount": _r(a)} for e, a in
                                   sorted(person_events[w].items(), key=lambda kv: -kv[1]) if abs(a) >= 0.005]}
                       for w in names if tot.get(w, 0.0)],
            "split_totals": {k: _r(sum(split[w][k] for w in names)) for k in ("everyday", "events", "one_offs")},
            "by_tag": [{"name": m["tag"], "amount": m["total"], "prior_amount": m["prior_total"],
                        "change": m["change"], "share_pct": m["share_pct"]} for m in matrix],
            "coverage_pct": coverage(cur), "prior_coverage_pct": coverage(prior)}


def _round_budget(x: float) -> float:
    if x <= 0:
        return 0.0
    step = 5 if x < 100 else 25
    return float(round(x / step) * step)


def _budget(conn, cur: list[dict], year: int, as_of: date, rules: _Rules, lines: _LineMap) -> dict:
    """Planned vs actual per budget line over the year's complete months, then next year's proposed
    monthly amount from everyday spending (tagged events, one-offs and savings transfers left out):
    the last 12 full months' average. A fixed bill is priced at what it costs now instead when it has
    mostly stopped (daycare ending) or stepped to a new steady level (tuition, a refinanced mortgage);
    seasonal bills like utilities vary month to month, so they keep the 12-month average."""
    last_full = as_of if (as_of + timedelta(days=1)).day == 1 else as_of.replace(day=1) - timedelta(days=1)
    months = [f"{year}-{m:02d}-01" for m in range(1, last_full.month + 1)] if last_full.year == year else []
    ytd = defaultdict(lambda: {"planned": 0.0, "actual": 0.0})
    if months:
        for r in conn.execute(f"SELECT line_id, planned FROM money_budget_lines WHERE month IN "
                              f"({','.join('?' * len(months))}) AND group_type = 'expense'", months):
            ytd[r["line_id"]]["planned"] += r["planned"] or 0.0
        # actuals from the same transactions as the rest of the review (so they follow the one-off toggles)
        through = last_full.isoformat()
        for t in _expenses(cur):
            ln = lines.line(t)
            if ln and t["date"] <= through:
                ytd[ln["line_id"]]["actual"] += _spend(t)

    base_end = last_full
    base_start = _same_date(base_end + timedelta(days=1), base_end.year - 1)
    m0 = base_end.year * 12 + base_end.month - 1 - 2          # two months before base_end's month
    recent_start = date(m0 // 12, m0 % 12 + 1, 1)
    base_txns = _load(conn, base_start, base_end)
    _classify(base_txns, rules, lines)
    base = defaultdict(float)
    net3 = defaultdict(lambda: defaultdict(float))     # line -> month -> net spend, last 3 months
    gross3 = defaultdict(float)                         # line -> charges only (refunds/reimbursements ignored)
    for t in _expenses(base_txns):
        if t.get("events") or t.get("one_off"):
            continue
        ln = lines.line(t)
        key = ln["line_id"] if ln else f"group:{t['category_group']}"
        base[key] += _spend(t)
        if t["date"] >= recent_start.isoformat():
            net3[key][t["date"][:7]] += _spend(t)
            gross3[key] += max(_spend(t), 0.0)
    recent_months = [f"{(m0 + i) // 12}-{(m0 + i) % 12 + 1:02d}" for i in range(3)]

    out = []
    for ln in lines.lines:
        if ln["group_type"] != "expense":
            continue
        current = ln["planned"] or 0.0
        lid = ln["line_id"]
        avg12 = base.get(lid, 0.0) / 12
        months3 = [net3[lid].get(m, 0.0) for m in recent_months]
        avg3, charges3 = sum(months3) / 3, gross3.get(lid, 0.0) / 3
        steady = avg3 > 0 and all(abs(m - avg3) <= 0.1 * avg3 for m in months3)
        set_aside = ln["group_name"] in rules.savings_groups
        fixed = (ln["variability"] or "flexible") == "fixed"
        if set_aside:
            proposed, why = current, "savings transfer: kept at the current amount"
        elif fixed and avg12 > 0 and charges3 < 0.25 * avg12:
            proposed, why = _round_budget(charges3), "fixed bill that has mostly stopped: last 3 months' charges"
        elif fixed and steady and abs(avg3 - avg12) >= rules.flag_min:
            proposed, why = _round_budget(avg3), "fixed bill at a new steady level: last 3 months"
        else:
            proposed, why = _round_budget(avg12), "12-month everyday average (tagged events and one-offs left out)"
        shift = abs(avg3 - avg12) >= max(rules.flag_min, 0.25 * avg12) and not set_aside
        diff = proposed - current
        flag = not set_aside and abs(diff) >= rules.flag_min and (current == 0 or abs(diff) / current * 100 >= rules.flag_pct)
        y = ytd.get(ln["line_id"], {"planned": 0.0, "actual": 0.0})
        if not (current or y["planned"] or y["actual"] or avg12 or proposed):
            continue
        out.append({"line_id": ln["line_id"], "name": ln["name"], "group": ln["group_name"], "level": ln["level"],
                    "variability": ln["variability"] or "flexible", "set_aside": set_aside,
                    "ytd_planned": _r(y["planned"]), "ytd_actual": _r(y["actual"]),
                    "ytd_over": _r(y["actual"] - y["planned"]),
                    "current_monthly": _r(current), "avg_12mo": _r(avg12), "avg_3mo": _r(avg3),
                    "proposed_monthly": _r(proposed), "change_monthly": _r(diff), "flag": flag,
                    "recent_shift": shift, "basis": why})
    out.sort(key=lambda r: (not r["flag"], -abs(r["change_monthly"])))
    unbudgeted = sorted(((k[6:], v / 12) for k, v in base.items() if k.startswith("group:")), key=lambda kv: -kv[1])
    everyday = [r for r in out if not r["set_aside"]]
    return {
        "through": months[-1][:7] if months else None, "months": len(months),
        "baseline_window": {"start": base_start.isoformat(), "end": base_end.isoformat()},
        "lines": out, "flagged": sum(r["flag"] for r in out),
        "current_monthly_total": _r(sum(r["current_monthly"] for r in everyday)),
        "proposed_monthly_total": _r(sum(r["proposed_monthly"] for r in everyday)),
        "set_aside_monthly": _r(sum(r["proposed_monthly"] for r in out if r["set_aside"])),
        "unbudgeted_monthly": [{"group": g, "monthly": _r(v)} for g, v in unbudgeted if v >= 1],
    }


def _plan_summary(review: dict) -> dict:
    """Next year at a glance: everyday budget x 12 + planned events (or, until any are entered, what this
    year's events cost) + savings transfers, against this year's income with and without the irregular months."""
    b, inc, plan = review["budget"], review["income"], review["next_year"]["events"]
    everyday = (b["proposed_monthly_total"] or 0.0) * 12
    events_source = "event plan" if plan["items"] else "this year's tagged events (no plan entered yet)"
    events = plan["total"] if plan["items"] else (review["events"]["total"] or 0.0)
    proj = review.get("projection")
    income = proj["full_year_income"] if proj else inc["total"]
    regular = (income or 0.0) - sum(i["above_typical"] for i in inc["irregular_months"])
    spend = everyday + events
    set_aside = (b["set_aside_monthly"] or 0.0) * 12
    return {
        "everyday_annual": _r(everyday), "events_annual": _r(events), "events_source": events_source,
        "set_aside_annual": _r(set_aside), "planned_spending": _r(spend),
        "income_reference": _r(income), "regular_income_reference": _r(regular),
        "savings_rate_at_this_years_income": _pct((income or 0.0) - spend, income),
        "savings_rate_without_irregular_income": _pct(regular - spend, regular),
    }


def build(year: int | None = None, as_of: date | str | None = None, db_path=None, today: date | None = None,
          *, exclude_ids: frozenset = frozenset(), toggles: bool = True) -> dict:
    """The full review for `year` through `as_of` (default: today for the current year, Dec 31 for a past one).

    `exclude_ids` leaves those transactions out of the year (used to price each one-off). With `toggles`,
    the result carries `toggles`: each one-off and how much it adds to every figure, so a report can
    include or exclude it everywhere (subtract its contributions; see one_off_contributions)."""
    today = today or date.today()
    year = int(year or today.year)
    if isinstance(as_of, str):
        try:
            as_of = date.fromisoformat(as_of)
        except ValueError:
            raise AnnualReviewError("as_of must be YYYY-MM-DD") from None
    if as_of is None:
        as_of = today if year == today.year else date(year, 12, 31)
    if year > today.year or as_of.year != year:
        raise AnnualReviewError(f"as_of must fall in {year}, and the year can't be in the future")
    as_of = min(as_of, today)
    start, p_start, p_end = date(year, 1, 1), date(year - 1, 1, 1), _same_date(as_of, year - 1)

    rules = _Rules(get_config(db_path))
    conn = connect(db_path)
    try:
        if not conn.execute("SELECT 1 FROM money_transactions WHERE date BETWEEN ? AND ? LIMIT 1",
                            (start.isoformat(), as_of.isoformat())).fetchone():
            raise AnnualReviewError(f"no transactions on file for {year}; run the money sync "
                                    f"(history mode for past years)", 1)
        lines = _LineMap(_budget_lines(conn, f"{as_of:%Y-%m}-01") or _budget_lines(conn))
        cur, prior = _load(conn, start, as_of), _load(conn, p_start, p_end)
        if exclude_ids:
            cur = [t for t in cur if t["id"] not in exclude_ids]
        _classify(cur, rules, lines)
        _classify(prior, rules, lines)
        coverage = conn.execute("SELECT MIN(date) AS d FROM money_transactions").fetchone()["d"]
        prior_covered = bool(coverage and coverage <= p_start.isoformat())

        hl, phl = _headline(cur), _headline(prior)
        months = _by_month(cur, prior, year)
        spend_total = hl["spending"] or 0.0
        events_pick = lambda t: [] if t.get("set_aside") else t.get("events", [])  # noqa: E731
        vehicle_pick = lambda t: [x for x in t["tags"] if rules.is_vehicle(x)]  # noqa: E731
        ev_tags = {x for t in _expenses(cur) for x in events_pick(t)}
        events = _tag_rows(cur, events_pick, spend_total, _outside(conn, ev_tags, start, as_of))
        vehicles = _tag_rows(cur, vehicle_pick, spend_total, {})
        trend = []
        for y in (year - 2, year - 1):
            tx = _load(conn, date(y, 1, 1), date(y, 12, 31))
            if tx and conn.execute("SELECT 1 FROM money_transactions WHERE date <= ? LIMIT 1",
                                   (f"{y}-01-05",)).fetchone():
                _classify(tx, rules, lines)
                h = _headline(tx)
                trend.append({"year": y, "partial": False, "income": h["income"], "spending": h["spending"],
                              "living_spending": h["living_spending"], "savings_rate": h["savings_rate"]})
        trend.append({"year": year, "partial": as_of < date(year, 12, 31), "income": hl["income"],
                      "spending": hl["spending"], "living_spending": hl["living_spending"],
                      "savings_rate": hl["savings_rate"]})

        review = {
            "year": year, "as_of": as_of.isoformat(), "complete": as_of == date(year, 12, 31),
            "window": {"start": start.isoformat(), "end": as_of.isoformat()},
            "prior_window": {"start": p_start.isoformat(), "end": p_end.isoformat(), "covered": prior_covered},
            "definitions": {
                "spending": "every expense not hidden from reports (matches Monarch's total)",
                "set_aside": f"{', '.join(sorted(rules.savings_groups))}: money moved to savings, counted as saved",
                "one_offs": f"categories {', '.join(sorted(rules.one_off_categories)) or '(none)'}, or one purchase "
                            f"of ${rules.one_off_threshold:,.0f}+ that isn't a fixed bill or part of a tagged event",
                "savings_rate": "(income - spending + set aside) / income; payroll 401(k)/HSA contributions never "
                                "reach the bank, so they aren't in it",
                "events": "spending under each non-WHO tag, by transaction date",
            },
            "headline": hl, "prior": phl,
            "projection": _projection(conn, hl, as_of, rules, lines),
            "by_group": _by_group(cur, prior, lines),
            "by_variability": _by_variability(cur, lines),
            "by_month": months,
            "income": _income(cur, prior, months, rules),
            "events": {"items": events, "total": _r(sum(e["amount"] for e in events)),
                       "share_pct": _pct(sum(e["amount"] for e in events), spend_total),
                       "untagged_travel": _r(sum(_spend(t) for t in _expenses(cur) if t["category_group"] == "Travel"
                                                 and not t.get("events")))},
            "vehicles": {"items": vehicles, "total": _r(sum(v["amount"] for v in vehicles))},
            "one_offs": {"items": _one_offs(cur), "total": hl["one_offs"]},
            "net_worth": _networth(conn, year, as_of),
            "trend": trend,
            "budget": _budget(conn, cur, year, as_of, rules, lines),
            "who": _who(cur, prior, rules.who_top),
            "data_quality": _data_quality(conn, cur, start, as_of),
        }
        nw = review["net_worth"]
        if nw["change"] is not None:
            nw["bridge"] = {"saved": hl["saved"], "market_and_other": _r(nw["change"] - hl["saved"])}
        review["next_year"] = {"plan_year": year + 1, "events": list_events(year + 1, db_path=db_path),
                               "proposals": list_proposals(year + 1, db_path=db_path)}
        review["next_year"]["summary"] = _plan_summary(review)
    finally:
        conn.close()
    if toggles and not exclude_ids:
        review["toggles"] = one_off_contributions(review, year, as_of, db_path, today)
    return review


# ---------------------------------------------------------------------------
# one-off toggles
# ---------------------------------------------------------------------------

_LIST_KEYS = ("line_id", "tag", "month", "year", "id", "name")
_NO_TOGGLE = {"toggles", "next_year", "definitions", "data_quality", "prior", "prior_window", "window",
              "one_offs"}


def flatten(obj, prefix: str = "") -> dict[str, float]:
    """Every number in a review, keyed by a stable path. List items are keyed by their name / tag / month /
    line id rather than position, so a path means the same figure in two reviews."""
    out = {}
    if isinstance(obj, bool) or obj is None:
        return out
    if isinstance(obj, (int, float)):
        out[prefix] = float(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not prefix and k in _NO_TOGGLE:
                continue
            out.update(flatten(v, f"{prefix}/{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            key = next((str(item[k]) for k in _LIST_KEYS if isinstance(item, dict) and item.get(k) is not None), str(i))
            out.update(flatten(item, f"{prefix}/{key}"))
    return out


def one_off_contributions(review: dict, year: int, as_of: date, db_path=None, today: date | None = None) -> dict:
    """For each one-off: how much each figure drops when that purchase is left out (path -> amount).
    Sums are exact; a share or rate is exact for one purchase and very close for several at once."""
    base = flatten(review)
    items, contrib = [], {}
    for o in review["one_offs"]["items"]:
        without = flatten(build(year, as_of, db_path, today, exclude_ids=frozenset({o["id"]}), toggles=False))
        diff = {}
        for path, value in base.items():
            d = value - without.get(path, 0.0)
            if abs(d) >= 0.005:
                diff[path] = round(d, 4)
        items.append({"id": o["id"], "label": f"{o['merchant'] or o['category']} ({o['date']})", "amount": o["amount"]})
        contrib[o["id"]] = diff
    return {"items": items, "contributions": contrib}


# ---------------------------------------------------------------------------
# next year's plan: event estimates
# ---------------------------------------------------------------------------


def _event_fields(name=None, estimate=None, kind=None, month=None) -> None:
    if name is not None and not str(name).strip():
        raise AnnualReviewError("name can't be empty")
    if estimate is not None:
        try:
            if float(estimate) < 0:
                raise ValueError
        except (TypeError, ValueError):
            raise AnnualReviewError("estimate must be a non-negative number") from None
    if kind is not None and kind not in EVENT_KINDS:
        raise AnnualReviewError(f"kind must be one of {', '.join(EVENT_KINDS)}")
    if month is not None and not (1 <= int(month) <= 12):
        raise AnnualReviewError("month must be 1-12")


def list_events(plan_year: int, db_path=None) -> dict:
    conn = connect(db_path)
    try:
        items = [dict(r) for r in conn.execute(
            "SELECT * FROM annual_event_plan WHERE plan_year = ? ORDER BY COALESCE(month, 13), name", (int(plan_year),))]
    finally:
        conn.close()
    return {"plan_year": int(plan_year), "items": items, "total": _r(sum(i["estimate"] for i in items))}


def get_event(event_id: str, db_path=None) -> dict:
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT * FROM annual_event_plan WHERE id = ?", (event_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        raise AnnualReviewError(f"no planned event with id {event_id}", 1)
    return dict(row)


def add_event(plan_year: int, name: str, estimate: float, *, kind: str = "event", month: int | None = None,
              reference_tag: str | None = None, notes: str | None = None, db_path=None) -> dict:
    _event_fields(name, estimate, kind, month)
    eid, now = uuid.uuid4().hex, _now_iso()
    conn = connect(db_path)
    try:
        conn.execute("INSERT INTO annual_event_plan(id, plan_year, name, kind, month, estimate, reference_tag, notes, "
                     "created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (eid, int(plan_year), name.strip(), kind, int(month) if month else None, float(estimate),
                      reference_tag or None, notes or None, now, now))
        conn.commit()
    finally:
        conn.close()
    return get_event(eid, db_path)


def update_event(event_id: str, db_path=None, **fields) -> dict:
    """Change some fields of a planned event. month=0 clears the month."""
    allowed = {"name", "estimate", "kind", "month", "reference_tag", "notes"}
    fields = {k: v for k, v in fields.items() if k in allowed and v is not None}
    get_event(event_id, db_path)
    if not fields:
        raise AnnualReviewError("nothing to change")
    clear_month = fields.get("month") in (0, "0")
    _event_fields(fields.get("name"), fields.get("estimate"), fields.get("kind"),
                  None if clear_month else fields.get("month"))
    if "estimate" in fields:
        fields["estimate"] = float(fields["estimate"])
    if "month" in fields:
        fields["month"] = None if clear_month else int(fields["month"])
    conn = connect(db_path)
    try:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE annual_event_plan SET {sets}, updated_at = ? WHERE id = ?",
                     (*fields.values(), _now_iso(), event_id))
        conn.commit()
    finally:
        conn.close()
    return get_event(event_id, db_path)


def delete_event(event_id: str, db_path=None) -> dict:
    ev = get_event(event_id, db_path)
    conn = connect(db_path)
    try:
        conn.execute("DELETE FROM annual_event_plan WHERE id = ?", (event_id,))
        conn.commit()
    finally:
        conn.close()
    return {"deleted": ev}


# ---------------------------------------------------------------------------
# next year's plan: budget proposals
# ---------------------------------------------------------------------------


def save_proposals(review: dict, db_path=None) -> dict:
    """Store the review's flagged budget lines as next year's proposals. Lines the user already applied
    or declined keep their status; a still-pending line gets the new numbers."""
    plan_year, now = review["next_year"]["plan_year"], _now_iso()
    flagged = [ln for ln in review["budget"]["lines"] if ln["flag"]]
    conn = connect(db_path)
    try:
        for ln in flagged:
            conn.execute(
                "INSERT INTO annual_budget_proposals(plan_year, line_id, name, level, current_planned, proposed, basis, "
                "status, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?) "
                "ON CONFLICT(plan_year, line_id) DO UPDATE SET name = excluded.name, level = excluded.level, "
                "current_planned = excluded.current_planned, proposed = excluded.proposed, basis = excluded.basis, "
                "updated_at = excluded.updated_at WHERE annual_budget_proposals.status = 'proposed'",
                (plan_year, ln["line_id"], ln["name"], ln["level"], ln["current_monthly"], ln["proposed_monthly"],
                 ln["basis"], now, now))
        conn.commit()
    finally:
        conn.close()
    return list_proposals(plan_year, db_path=db_path)


def list_proposals(plan_year: int, status: str | None = None, db_path=None) -> dict:
    if status is not None and status not in PROPOSAL_STATUSES:
        raise AnnualReviewError(f"status must be one of {', '.join(PROPOSAL_STATUSES)}")
    conn = connect(db_path)
    try:
        sql, args = "SELECT * FROM annual_budget_proposals WHERE plan_year = ?", [int(plan_year)]
        if status:
            sql, args = sql + " AND status = ?", args + [status]
        items = [dict(r) for r in conn.execute(sql + " ORDER BY name", args)]
    finally:
        conn.close()
    return {"plan_year": int(plan_year), "items": items,
            "counts": {s: sum(1 for i in items if i["status"] == s) for s in PROPOSAL_STATUSES}}


def mark_proposal(plan_year: int, line: str, status: str, db_path=None) -> dict:
    """Mark one proposal applied/declined (or back to proposed). `line` is its line id or exact name."""
    if status not in PROPOSAL_STATUSES:
        raise AnnualReviewError(f"status must be one of {', '.join(PROPOSAL_STATUSES)}")
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT line_id FROM annual_budget_proposals WHERE plan_year = ? AND (line_id = ? OR "
                            "lower(name) = lower(?))", (int(plan_year), line, line)).fetchall()
        if not rows:
            raise AnnualReviewError(f"no {plan_year} budget proposal for {line!r}", 1)
        if len(rows) > 1:
            raise AnnualReviewError(f"{line!r} matches more than one proposal; use the line id")
        conn.execute("UPDATE annual_budget_proposals SET status = ?, updated_at = ? WHERE plan_year = ? AND line_id = ?",
                     (status, _now_iso(), int(plan_year), rows[0]["line_id"]))
        conn.commit()
        row = dict(conn.execute("SELECT * FROM annual_budget_proposals WHERE plan_year = ? AND line_id = ?",
                                (int(plan_year), rows[0]["line_id"])).fetchone())
    finally:
        conn.close()
    return row
