import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import annual_review as ar  # noqa: E402
import annual_review_store  # noqa: E402
import finance_report  # noqa: E402
import money  # noqa: E402
import money_sync  # noqa: E402

TODAY = date(2026, 12, 12)

# category id -> (name, group, group_type)
CATS = {
    "c_groc": ("Groceries", "Groceries & Alcohol", "expense"),
    "c_mort": ("Mortgage / Rent", "Housing", "expense"),
    "c_care": ("Babysitter & Daycare", "Kids", "expense"),
    "c_tuit": ("School / Tuition", "Kids", "expense"),
    "c_elec": ("Electronics", "Shopping", "expense"),
    "c_shop": ("Shopping", "Shopping", "expense"),
    "c_trav": ("Travel & Vacation", "Travel", "expense"),
    "c_inv": ("Transfer to Invest", "Savings Transfers", "expense"),
    "c_riv": ("Rivian", "Auto & Transport", "expense"),
    "c_tax": ("Taxes", "Unbudgeted", "expense"),
    "c_pay": ("Justin Income", "Income", "income"),
}
_seq = [0]


def t(d, amount, cat, tags=(), hidden=False):
    _seq[0] += 1
    name, group, gtype = CATS[cat]
    return {"id": f"t{_seq[0]}", "date": d, "amount": amount, "merchant": f"M-{name}", "category_id": cat,
            "category": name, "category_group": group, "group_type": gtype, "tags": list(tags),
            "hide_from_reports": hidden}


def budget(month, planned=None):
    planned = planned or {}
    lines = [
        {"line_id": "c_groc", "name": "Groceries", "group_name": "Groceries & Alcohol", "group_type": "expense",
         "level": "category", "variability": "flexible", "planned": planned.get("c_groc", 500), "actual": 0},
        {"line_id": "c_mort", "name": "Mortgage / Rent", "group_name": "Housing", "group_type": "expense",
         "level": "category", "variability": "fixed", "planned": 2000, "actual": 0},
        {"line_id": "c_care", "name": "Babysitter & Daycare", "group_name": "Kids", "group_type": "expense",
         "level": "category", "variability": "fixed", "planned": 1000, "actual": 0},
        {"line_id": "c_tuit", "name": "School / Tuition", "group_name": "Kids", "group_type": "expense",
         "level": "category", "variability": "fixed", "planned": 400, "actual": 0},
        {"line_id": "g_shop", "name": "Shopping", "group_name": "Shopping", "group_type": "expense",
         "level": "group", "variability": None, "planned": 300, "actual": 0},
        {"line_id": "g_trav", "name": "Travel", "group_name": "Travel", "group_type": "expense",
         "level": "group", "variability": "flexible", "planned": 400, "actual": 0},
        {"line_id": "c_inv", "name": "Transfer to Invest", "group_name": "Savings Transfers", "group_type": "expense",
         "level": "category", "variability": "fixed", "planned": 100, "actual": 0},
        {"line_id": "c_riv", "name": "Rivian", "group_name": "Auto & Transport", "group_type": "expense",
         "level": "category", "variability": "fixed", "planned": 0, "actual": 0},
        {"line_id": "c_pay", "name": "Justin Income", "group_name": "Income", "group_type": "income",
         "level": "category", "variability": None, "planned": 5000, "actual": 0},
    ]
    return {"month": month, "totals": [], "lines": lines}


def months(year, upto=12):
    return [f"{year}-{m:02d}" for m in range(1, upto + 1)]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "agent_results.db"
    txns = [t("2024-01-03", -100, "c_groc")]                       # coverage back to 2024
    for y in (2025, 2026):
        last = 12 if y == 2025 else 12
        for ym in months(y, last):
            if y == 2026 and ym > "2026-12":
                break
            d = f"{ym}-05"
            if ym > TODAY.isoformat()[:7]:
                continue
            txns += [t(d, 5000, "c_pay"), t(d, -600, "c_groc"), t(d, -2000, "c_mort"), t(d, -100, "c_inv")]
            # daycare: stops after August 2026
            if not (y == 2026 and ym >= "2026-09"):
                txns.append(t(d, -1000, "c_care"))
            # tuition: steps up from 400 to 900 from Sep 2026
            txns.append(t(d, -900 if (y == 2026 and ym >= "2026-09") else -400, "c_tuit"))
    txns += [
        t("2026-01-20", 20000, "c_pay"),                              # a bonus month
        t("2026-11-09", -35000, "c_riv", ["VEHICLE - Rivian", "WHO - Family"]),  # one-off by category
        t("2026-04-09", -3000, "c_tax"),                              # one-off by size
        t("2026-06-10", -3000, "c_trav", ["Disney 2026", "WHO - Family"]),  # big, but an event
        t("2026-06-11", -400, "c_shop", ["Disney 2026", "Retail Sync"]),
        t("2025-12-15", -1200, "c_trav", ["Disney 2026"]),            # deposit paid last year
        t("2026-12-01", -250, "c_shop", ["Christmas 2026", "WHO - Kids"]),
        t("2025-12-10", -900, "c_shop", ["Christmas 2025"]),          # last December, for the projection
        t("2026-03-01", -999, "c_shop", hidden=True),                 # hidden from reports: ignored
        t("2026-05-02", -2600, "c_mort"),                             # big but fixed: not a one-off
    ]
    money.apply_snapshot({
        "transactions": {"start": "2024-01-01", "end": TODAY.isoformat(), "items": txns},
        "budgets": [budget(f"{ym}-01") for ym in months(2026)],
        "networth": [{"date": "2024-12-31", "value": 800000}, {"date": "2025-12-31", "value": 900000},
                     {"date": "2025-12-12", "value": 880000}, {"date": "2026-10-31", "value": 990000},
                     {"date": "2026-11-30", "value": 950000}, {"date": "2026-12-12", "value": 960000}],
        "accounts": [
            {"id": "a1", "name": "RIVIAN ACCOUNT (...4502)", "type": "loan", "balance": 30000, "is_asset": False},
            {"id": "a2", "name": "RoundPoint Mortgage", "type": "loan", "balance": 300000, "is_asset": False},
            {"id": "a3", "name": "123 Main St", "type": "real_estate", "balance": 600000},
            {"id": "a4", "name": "2019 Volkswagen Atlas", "type": "vehicle", "balance": 16000},
            {"id": "a5", "name": "Atlas Loan", "type": "loan", "balance": 5000, "is_asset": False},
            {"id": "a6", "name": "Old Stafford - INACTIVE", "type": "loan", "balance": 0, "is_asset": False},
            {"id": "a7", "name": "Fidelity 401k", "type": "brokerage", "balance": 1, "update_required": True},
        ],
    }, db_path=path)
    return path


@pytest.fixture
def review(db):
    return ar.build(2026, db_path=db, today=TODAY)


# ---- headline and definitions ----

def test_headline_counts_set_aside_as_saved_and_separates_one_offs(review):
    hl = review["headline"]
    # Dec 2026 is in the year too (Dec 5 rows are before Dec 12)
    assert hl["income"] == 12 * 5000 + 20000
    assert hl["set_aside"] == 12 * 100
    assert hl["one_offs"] == 35000 + 3000
    assert hl["events"] == 3400 + 250
    spending = hl["spending"]
    assert hl["saved"] == round(hl["income"] - spending + hl["set_aside"], 2)
    assert hl["savings_rate"] == round(100 * hl["saved"] / hl["income"], 1)
    assert hl["savings_rate_ex_one_offs"] == round(100 * (hl["saved"] + 38000) / hl["income"], 1)
    assert hl["living_spending"] == round(spending - hl["set_aside"] - hl["one_offs"], 2)
    assert hl["everyday_spending"] == round(hl["living_spending"] - hl["events"], 2)


def test_hidden_transactions_are_left_out(review):
    shopping = next(g for g in review["by_group"] if g["name"] == "Shopping")
    assert shopping["amount"] == 400 + 250


def test_one_offs_skip_fixed_bills_and_tagged_events(review):
    items = {(o["category"], o["amount"]) for o in review["one_offs"]["items"]}
    assert items == {("Rivian", 35000), ("Taxes", 3000)}


def test_prior_window_is_same_dates_last_year(review):
    assert review["prior_window"] == {"start": "2025-01-01", "end": "2025-12-12", "covered": True}
    assert review["prior"]["income"] == 12 * 5000


# ---- events, vehicles ----

def test_events_by_tag_with_ignore_list_vehicle_split_and_other_year_amounts(review):
    ev = {e["tag"]: e for e in review["events"]["items"]}
    assert set(ev) == {"Disney 2026", "Christmas 2026"}          # Retail Sync and WHO tags ignored
    assert ev["Disney 2026"]["amount"] == 3400
    assert ev["Disney 2026"]["outside_window_amount"] == 1200     # the deposit paid in Dec 2025
    assert ev["Disney 2026"]["total_cost"] == 4600
    assert review["vehicles"]["items"][0]["tag"] == "VEHICLE - Rivian"


def test_ignore_list_is_configurable(db):
    ar.set_config("ignore_tags", "Retail Sync,Christmas 2026", db_path=db)
    r = ar.build(2026, db_path=db, today=TODAY)
    assert {e["tag"] for e in r["events"]["items"]} == {"Disney 2026"}


# ---- income ----

def test_irregular_income_months_are_found(review):
    inc = review["income"]
    assert [m["label"] for m in inc["irregular_months"]] == ["Jan"]
    assert inc["typical_month"] == 5000
    assert inc["irregular_months"][0]["above_typical"] == 20000


# ---- projection ----

def test_rest_of_year_projected_from_last_years_same_weeks(db):
    r = ar.build(2026, "2026-11-28", db_path=db, today=TODAY)
    proj = r["projection"]
    assert proj["basis"].startswith("last year's Nov 29")
    # last year Nov 29 - Dec 31: Dec 5 bills + Christmas 2025 + the Disney deposit (an event, not a one-off)
    dec = 600 + 2000 + 100 + 1000 + 400 + 900 + 1200
    assert proj["rest_of_year_spending"] == dec
    assert proj["full_year_spending"] == round(r["headline"]["spending"] + dec, 2)


def test_projection_falls_back_to_recent_pace_without_last_year(db):
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM money_transactions WHERE date < '2026-01-01'")
    conn.commit()
    conn.close()
    r = ar.build(2026, "2026-11-28", db_path=db, today=TODAY)
    assert "90 days" in r["projection"]["basis"]
    assert r["prior_window"]["covered"] is False


def test_complete_year_has_no_projection(db):
    r = ar.build(2025, db_path=db, today=TODAY)
    assert r["complete"] and r["projection"] is None and r["as_of"] == "2025-12-31"


# ---- net worth and data quality ----

def test_net_worth_change_bridge_and_months(review):
    nw = review["net_worth"]
    assert nw["start"] == 900000 and nw["current"] == 960000 and nw["change"] == 60000
    assert nw["prior_year_change_same_window"] == 80000
    assert nw["bridge"]["market_and_other"] == round(60000 - review["headline"]["saved"], 2)
    nov = next(m for m in nw["by_month"] if m["label"] == "Nov")
    assert nov["change"] == -40000


def test_loan_without_asset_is_flagged_but_mortgage_and_matched_loans_are_not(review):
    dq = review["data_quality"]
    assert [x["loan"] for x in dq["loans_without_asset"]] == ["RIVIAN ACCOUNT (...4502)"]
    assert dq["accounts_needing_relink"] == ["Fidelity 401k"]
    assert dq["snapshot_starts"] == "2024-01-03"


# ---- budget and proposals ----

def _line(review, name):
    return next(ln for ln in review["budget"]["lines"] if ln["name"] == name)


def test_budget_check_uses_complete_months_only(review):
    b = review["budget"]
    assert b["through"] == "2026-11" and b["months"] == 11
    assert _line(review, "Groceries")["ytd_planned"] == 11 * 500


def test_proposals_price_stopped_and_stepped_fixed_bills_at_recent_cost(review):
    care, tuit = _line(review, "Babysitter & Daycare"), _line(review, "School / Tuition")
    assert care["proposed_monthly"] == 0 and care["basis"].startswith("fixed bill that has mostly stopped")
    assert tuit["proposed_monthly"] == 900 and tuit["basis"].startswith("fixed bill at a new steady level")
    assert care["flag"] and tuit["flag"]


def test_flexible_lines_use_12_month_everyday_average(review):
    groc = _line(review, "Groceries")
    assert groc["avg_12mo"] == 600 and groc["proposed_monthly"] == 600 and groc["flag"]     # 500 -> 600 is 20%
    travel = _line(review, "Travel")
    assert travel["proposed_monthly"] == 0       # the only travel was tagged Disney: planned as an event instead


def test_savings_transfers_are_kept_and_never_flagged(review):
    inv = _line(review, "Transfer to Invest")
    assert inv["set_aside"] and inv["proposed_monthly"] == 100 and not inv["flag"]


def test_stable_fixed_bill_is_not_flagged(review):
    mort = _line(review, "Mortgage / Rent")
    assert not mort["flag"]


def test_save_proposals_keeps_applied_lines(db, review):
    saved = ar.save_proposals(review, db_path=db)
    assert saved["plan_year"] == 2027 and saved["counts"]["proposed"] == review["budget"]["flagged"]
    ar.mark_proposal(2027, "Groceries", "applied", db_path=db)
    review["budget"]["lines"][[ln["name"] for ln in review["budget"]["lines"]].index("Groceries")]["proposed_monthly"] = 999
    ar.save_proposals(review, db_path=db)
    groc = next(p for p in ar.list_proposals(2027, db_path=db)["items"] if p["name"] == "Groceries")
    assert groc["status"] == "applied" and groc["proposed"] == 600


def test_mark_proposal_errors(db, review):
    ar.save_proposals(review, db_path=db)
    with pytest.raises(ar.AnnualReviewError) as e:
        ar.mark_proposal(2027, "Nope", "applied", db_path=db)
    assert e.value.code == 1
    with pytest.raises(ar.AnnualReviewError) as e:
        ar.mark_proposal(2027, "Groceries", "done", db_path=db)
    assert e.value.code == 2


def test_plan_summary_uses_this_years_events_until_a_plan_exists(db, review):
    s = review["next_year"]["summary"]
    assert s["events_annual"] == review["events"]["total"] and "no plan" in s["events_source"]
    ar.add_event(2027, "Disney", 6000, kind="vacation", month=3, db_path=db)
    s2 = ar.build(2026, db_path=db, today=TODAY)["next_year"]["summary"]
    assert s2["events_annual"] == 6000 and s2["events_source"] == "event plan"


# ---- event plan ----

def test_event_plan_crud_and_validation(db):
    e = ar.add_event(2027, "Christmas", 2500, kind="holiday", month=12, reference_tag="Christmas 2026",
                     db_path=db)
    ar.add_event(2027, "Branson", 6500, kind="vacation", month=7, db_path=db)
    lst = ar.list_events(2027, db_path=db)
    assert [i["name"] for i in lst["items"]] == ["Branson", "Christmas"] and lst["total"] == 9000
    assert ar.update_event(e["id"], estimate=3000, db_path=db)["estimate"] == 3000
    ar.delete_event(e["id"], db_path=db)
    assert ar.list_events(2027, db_path=db)["total"] == 6500
    for bad in ({"estimate": -1}, {"kind": "party"}, {"month": 13}, {"name": " "}):
        args = {"name": "X", "estimate": 1, **bad}
        with pytest.raises(ar.AnnualReviewError) as exc:
            ar.add_event(2027, args.pop("name"), args.pop("estimate"), db_path=db, **args)
        assert exc.value.code == 2
    with pytest.raises(ar.AnnualReviewError) as exc:
        ar.delete_event("missing", db_path=db)
    assert exc.value.code == 1


def test_build_rejects_future_years_and_empty_years(db):
    with pytest.raises(ar.AnnualReviewError) as e:
        ar.build(2027, db_path=db, today=TODAY)
    assert e.value.code == 2
    with pytest.raises(ar.AnnualReviewError) as e:
        ar.build(2023, db_path=db, today=TODAY)
    assert e.value.code == 1
    with pytest.raises(ar.AnnualReviewError):
        ar.build(2026, "2025-05-01", db_path=db, today=TODAY)


def test_config_validation(db):
    with pytest.raises(ar.AnnualReviewError):
        ar.set_config("one_off_threshold", "lots", db_path=db)
    with pytest.raises(ar.AnnualReviewError):
        ar.set_config("unknown", "1", db_path=db)
    assert ar.set_config("one_off_threshold", "5000", db_path=db)["one_off_threshold"] == "5000"


# ---- CLI ----

@pytest.fixture
def cli_db(db, monkeypatch):
    monkeypatch.setattr(ar, "DB_PATH", db)
    real_build = ar.build
    def build(year=None, as_of=None, db_path=None, today=None, **kw):
        return real_build(year, as_of, db_path, TODAY, **kw)

    monkeypatch.setattr(ar, "build", build)
    return db


def test_cli_build_out_and_save_proposals(cli_db, tmp_path, capsys):
    out = tmp_path / "review.json"
    assert annual_review_store.main(["build", "--year", "2026", "--out", str(out), "--save-proposals"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["path"] == str(out) and summary["proposals"]["proposed"] > 0
    assert json.loads(out.read_text())["headline"]["one_offs"] == 38000


def test_cli_plan_and_exit_codes(cli_db, capsys):
    assert annual_review_store.main(["plan", "add", "--year", "2027", "--name", "Disney", "--estimate", "6000",
                                     "--kind", "vacation"]) == 0
    eid = json.loads(capsys.readouterr().out)["id"]
    assert annual_review_store.main(["plan", "update", "--id", eid, "--estimate", "-5"]) == 2
    assert "error" in json.loads(capsys.readouterr().err)
    assert annual_review_store.main(["plan", "delete", "--id", "nope"]) == 1
    assert annual_review_store.main(["proposals", "mark", "--year", "2027", "--line", "x", "--status", "applied"]) == 1
    assert annual_review_store.main(["build", "--year", "2030"]) == 2


# ---- renderers ----

def test_annual_html_report_renders_every_agenda_section_and_escapes(review, tmp_path):
    review["events"]["items"][0]["tag"] = "<script>alert(1)</script>"
    n = {"executive_summary": "We saved more.", "decisions": ["Approve the budget"], "data_gaps": ["gap"],
         "telegram_highlights": ["Saved 30%"], "events_note": "Trips <b>cost</b> more."}
    html = finance_report.render_html({**review, "narrative": n}, "annual")
    for anchor in ("glance", "income", "spending", "people", "events", "oneoffs", "networth", "budget", "next",
                   "decisions"):
        assert f'id="{anchor}"' in html
    assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)" in html and "&lt;b&gt;cost" in html
    assert "RIVIAN ACCOUNT" in html                      # the loan-without-asset callout
    assert "Approve the budget" in html and "2027" in html
    tg = finance_report.build_telegram_summary({**review, "narrative": n}, "annual")
    assert tg.splitlines()[0] == "📊 2026 Family Financial Review" and "Saved 30%" in tg
    assert "nothing changes in Monarch until you approve" in tg


def test_finance_report_cli_annual_takes_review_and_narrative(review, tmp_path, capsys):
    data, narr, out = tmp_path / "r.json", tmp_path / "n.json", tmp_path / "out.html"
    data.write_text(json.dumps(review))
    narr.write_text(json.dumps({"executive_summary": "Hi."}))
    assert finance_report.main(["--period", "annual", "--data-file", str(data), "--narrative-file", str(narr),
                                "--out", str(out)]) == 0
    assert "Hi." in out.read_text() and json.loads(capsys.readouterr().out)["html_path"] == str(out)
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"period_label": "x", "totals": {}}))
    assert finance_report.main(["--period", "annual", "--data-file", str(old)]) == 2


def test_weekly_report_is_unchanged(tmp_path):
    payload = {"period_label": "Week", "totals": {"income": 100, "expenses": -50, "savings": 50, "savings_rate": 0.5,
                                                  "prior_expenses": -40},
               "by_category": [{"name": "Food", "amount": 50, "prior_amount": 40}]}
    html = finance_report.render_html(payload, "weekly")
    assert "Spending by category" in html and "+$10.00 vs prior period" in html


def test_deck_builds_with_charts(review, tmp_path):
    pytest.importorskip("pptx")
    import annual_deck
    from pptx import Presentation
    out = tmp_path / "deck.pptx"
    assert annual_deck.main(["--data-file", str(_dump(review, tmp_path)), "--out", str(out)]) == 0
    prs = Presentation(out)
    assert len(prs.slides) == 18
    charts = [sh for s in prs.slides for sh in s.shapes if sh.has_chart]
    assert len(charts) >= 6
    text = " ".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    assert "2026 Family Financial Review" in text and "Planning 2027" in text
    for s in prs.slides:
        for sh in s.shapes:
            assert sh.left + sh.width <= prs.slide_width + 10 and sh.top + sh.height <= prs.slide_height + 10


def _dump(review, tmp_path):
    p = tmp_path / "review.json"
    p.write_text(json.dumps(review))
    return p


# ---- history sync plumbing ----

def test_history_sync_helpers():
    assert money_sync.month_starts(date(2024, 11, 15), date(2025, 2, 1)) == [
        "2024-11-01", "2024-12-01", "2025-01-01", "2025-02-01"]
    assert money_sync.year_chunks(date(2024, 6, 1), date(2026, 3, 1)) == [
        (date(2024, 6, 1), date(2024, 12, 31)), (date(2025, 1, 1), date(2025, 12, 31)),
        (date(2026, 1, 1), date(2026, 3, 1))]


def test_history_runs_need_since_and_dont_count_as_fresh(tmp_path):
    db = tmp_path / "x.db"
    assert money_sync.run("history", db)["status"] == "error"
    rid = money.start_sync("history", db)
    money.finish_sync(rid, "ok", db_path=db)
    assert money.sync_status(db)["has_data"] is False
    counts = money.apply_snapshot({"budgets": [budget("2025-01-01"), budget("2025-02-01")]}, db_path=db)
    assert counts["budget_months"] == 2


# ---- spending by person ----

def test_who_matrix_top_categories_ignore_one_offs_and_rows_add_up(review):
    w = review["who"]
    assert w["top_categories"] == ["Mortgage / Rent", "Babysitter & Daycare", "Groceries", "School / Tuition",
                                   "Travel & Vacation"]
    rows = {m["tag"]: m for m in w["matrix"]}
    assert set(rows) == {"WHO - Family", "WHO - Kids", "No WHO tag"}
    fam = rows["WHO - Family"]
    assert fam["cells"]["Travel & Vacation"] == 3000 and fam["cells"]["Everything else"] == 35000   # the Rivian
    assert fam["total"] == 38000
    assert w["matrix"][-1]["tag"] == "No WHO tag"
    spend_ex_set_aside = review["headline"]["spending"] - review["headline"]["set_aside"]
    assert round(sum(m["total"] for m in w["matrix"]), 2) == round(spend_ex_set_aside, 2) == w["total"]
    assert w["column_totals"]["Mortgage / Rent"] == 2000 * 12 + 2600


def test_each_person_gets_top_categories_plus_everything_else(review):
    fam = next(p for p in review["who"]["people"] if p["tag"] == "WHO - Family")
    names = [c["name"] for c in fam["categories"]]
    assert names[-1] == "Everything else" and "Rivian" not in names[:-1]
    assert round(sum(c["amount"] for c in fam["categories"]), 2) == fam["total"]


def test_who_top_n_is_configurable(db):
    ar.set_config("who_top_categories", "2", db_path=db)
    assert len(ar.build(2026, db_path=db, today=TODAY)["who"]["top_categories"]) == 2


# ---- one-off toggles ----

def test_toggles_list_each_one_off_with_its_contributions(review):
    t = review["toggles"]
    assert [i["amount"] for i in t["items"]] == [35000, 3000]
    rivian = t["contributions"][t["items"][0]["id"]]
    assert rivian["headline/spending"] == 35000
    assert rivian["headline/one_offs"] == 35000
    assert rivian["by_group/Auto & Transport/categories/Rivian/amount"] == 35000
    assert rivian["by_month/2026-11/spending"] == 35000
    assert rivian["who/matrix/WHO - Family/cells/Everything else"] == 35000
    assert rivian["budget/lines/c_riv/ytd_actual"] == 35000
    assert "headline/income" not in rivian


def test_subtracting_contributions_matches_a_review_without_the_purchase(db, review):
    rid = review["toggles"]["items"][0]["id"]
    without = ar.flatten(ar.build(2026, db_path=db, today=TODAY, exclude_ids=frozenset({rid}), toggles=False))
    base, contrib = ar.flatten(review), review["toggles"]["contributions"][rid]
    for path in ("headline/spending", "headline/savings_rate", "headline/saved", "by_month/2026-11/spending",
                 "events/items/Disney 2026/share_pct", "net_worth/bridge/saved"):
        assert round(base[path] - contrib.get(path, 0), 2) == round(without[path], 2), path


def test_flatten_keys_list_items_by_name_not_position():
    flat = ar.flatten({"by_group": [{"name": "B", "amount": 2}, {"name": "A", "amount": 1}],
                       "by_month": [{"month": "2026-01", "spending": 5}], "next_year": {"x": 1}})
    assert flat == {"by_group/B/amount": 2.0, "by_group/A/amount": 1.0, "by_month/2026-01/spending": 5.0}


def test_budget_actuals_come_from_the_reviews_transactions(review):
    assert _line(review, "Groceries")["ytd_actual"] == 11 * 600
    assert _line(review, "Rivian")["ytd_actual"] == 35000


def test_html_has_toggles_collapsible_groups_and_dynamic_numbers(review):
    html = finance_report.render_html({**review, "narrative": {}}, "annual")
    assert 'id="toggles"' in html and html.count('type="checkbox"') == 2
    assert 'details class="fold"' in html and "Expand all" in html
    assert 'data-p="headline/spending"' in html and 'id="toggle-data"' in html
    data = html.split('id="toggle-data">', 1)[1].split("</script>", 1)[0]
    assert json.loads(data.replace("<\\/", "</"))["items"][0]["amount"] == 35000
    assert "<script>alert" not in html


def test_html_without_one_offs_has_no_toggle_bar(db):
    r = ar.build(2025, db_path=db, today=TODAY)
    html = finance_report.render_html({**r, "narrative": {}}, "annual")
    assert 'id="toggles"' not in html
def test_update_event_month_zero_clears_it(db):
    e = ar.add_event(2027, "Trip", 1000, month=6, db_path=db)
    assert ar.update_event(e["id"], month=0, db_path=db)["month"] is None


# ---- person x event, event x category / person ----

def test_each_person_splits_into_everyday_events_and_one_offs(review):
    rows = {m["tag"]: m for m in review["who"]["matrix"]}
    fam = rows["WHO - Family"]
    assert (fam["everyday"], fam["events"], fam["one_offs"]) == (0, 3000, 35000)
    assert rows["WHO - Kids"]["events"] == 250
    for m in rows.values():
        assert round(m["everyday"] + m["events"] + m["one_offs"], 2) == m["total"]
    st = review["who"]["split_totals"]
    assert round(st["everyday"] + st["events"] + st["one_offs"], 2) == review["who"]["total"]
    fam_p = next(p for p in review["who"]["people"] if p["tag"] == "WHO - Family")
    assert fam_p["events"] == [{"tag": "Disney 2026", "amount": 3000}]


def test_each_event_breaks_down_by_category_and_person(review):
    disney = next(e for e in review["events"]["items"] if e["tag"] == "Disney 2026")
    assert disney["by_category"] == [{"name": "Travel & Vacation", "amount": 3000}, {"name": "Shopping", "amount": 400}]
    assert disney["by_person"] == [{"name": "WHO - Family", "amount": 3000}, {"name": "No WHO tag", "amount": 400}]
    assert sum(c["amount"] for c in disney["by_category"]) == disney["amount"]


def test_html_shows_person_event_split_and_event_breakdowns(review):
    html = finance_report.render_html({**review, "narrative": {}}, "annual")
    assert "Everyday vs events, by person" in html and "By category" in html and "By person" in html
    assert 'data-p="who/matrix/WHO - Family/one_offs"' in html
