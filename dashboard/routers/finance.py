"""Money section: the overview (budget, spending, net worth, review queue), tagging, reports & planning.

The overview and the live review counts come from the shared service in scripts/money.py (via
data/money.py) over the local Monarch snapshot; the tagging-history and reports summaries come from
data/finance.py. The annual review card and the next-year event plan call the shared service
scripts/annual_review.py (the finance-reporter agent's CLI runs the same code).

Writes: Refresh (starts a quick snapshot sync) and the event plan's add / update / delete. All are
guarded by the same-origin check the ask box uses. Budget proposals are read-only here: Monarch's
budget only changes when the user approves a line with the finance agent.
"""
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ..data import common, finance
from ..data import money as money_data
from ..web import render
from .ask import _same_origin

router = APIRouter()
annual_service = finance.annual_service


@router.get("/finance", include_in_schema=False)
def overview(request: Request, refreshing: str = ""):
    return render(request, "finance/overview.html", "finance", "home", "Money",
                  data=money_data.get_overview(), refreshing=bool(refreshing))


@router.get("/finance/tagging", include_in_schema=False)
def tagging(request: Request):
    return render(request, "finance/tagging.html", "finance", "tagging", "Transaction Tagging",
                  data=finance.get_tagging(), queue=money_data.get_review_queue())


@router.get("/finance/reports", include_in_schema=False)
def reports(request: Request, year: str = "", error: str = ""):
    annual = finance.get_annual(_int(year))
    plan_year = annual["year"] + 1 if annual.get("year") else None
    return render(request, "finance/reports.html", "finance", "reports", "Reports & Planning",
                  data=finance.get_reports(), annual=annual, plan=finance.get_plan(plan_year), error=error)


def _int(value):
    try:
        return int(value) if str(value).strip() else None
    except ValueError:
        return None


def _blocked(request: Request):
    if not _same_origin(request):
        return JSONResponse({"error": "Blocked: the request didn't come from this site."}, status_code=403)
    return None


def _back(plan_year, error: str | None = None):
    year = f"year={int(plan_year) - 1}" if _int(plan_year) else ""
    err = f"&error={quote(error)}" if error else ""
    return RedirectResponse(f"/finance/reports?{year}{err}#plan", status_code=303)


def _plan_fields(name, estimate, kind, month, reference_tag, notes):
    est = float(estimate) if str(estimate).strip() else None
    return {"name": name.strip() or None, "estimate": est, "kind": kind or None, "month": _int(month),
            "reference_tag": reference_tag.strip() or None, "notes": notes.strip() or None}


@router.post("/finance/plan", include_in_schema=False)
def plan_add(request: Request, plan_year: str = Form(""), name: str = Form(""), estimate: str = Form(""),
             kind: str = Form("event"), month: str = Form(""), reference_tag: str = Form(""), notes: str = Form("")):
    if (resp := _blocked(request)):
        return resp
    try:
        f = _plan_fields(name, estimate, kind, month, reference_tag, notes)
        if f["estimate"] is None:
            return _back(plan_year, "Enter an estimate")
        annual_service.add_event(int(plan_year), f["name"] or "", f["estimate"], kind=f["kind"] or "event",
                                 month=f["month"], reference_tag=f["reference_tag"], notes=f["notes"],
                                 db_path=common.db_path())
    except ValueError:
        return _back(plan_year, "Estimate must be a number")
    except annual_service.AnnualReviewError as exc:
        return _back(plan_year, exc.message)
    return _back(plan_year)


@router.post("/finance/plan/{event_id}/update", include_in_schema=False)
def plan_update(request: Request, event_id: str, plan_year: str = Form(""), name: str = Form(""),
                estimate: str = Form(""), kind: str = Form(""), month: str = Form(""), reference_tag: str = Form(""),
                notes: str = Form("")):
    if (resp := _blocked(request)):
        return resp
    try:
        f = _plan_fields(name, estimate, kind, month, reference_tag, notes)
        if f["month"] is None and str(month).strip() == "":
            f["month"] = 0      # cleared
        annual_service.update_event(event_id, db_path=common.db_path(), **f)
    except ValueError:
        return _back(plan_year, "Estimate must be a number")
    except annual_service.AnnualReviewError as exc:
        return _back(plan_year, exc.message)
    return _back(plan_year)


@router.post("/finance/plan/{event_id}/delete", include_in_schema=False)
def plan_delete(request: Request, event_id: str, plan_year: str = Form("")):
    if (resp := _blocked(request)):
        return resp
    try:
        annual_service.delete_event(event_id, db_path=common.db_path())
    except annual_service.AnnualReviewError as exc:
        return _back(plan_year, exc.message)
    return _back(plan_year)


@router.post("/finance/refresh", include_in_schema=False)
def refresh(request: Request):
    if not _same_origin(request):
        return JSONResponse({"error": "Blocked: the request didn't come from this site."}, status_code=403)
    started = money_data.start_refresh()
    return RedirectResponse("/finance?refreshing=1" if started else "/finance", status_code=303)


@router.get("/api/finance/overview")
def api_overview():
    return money_data.get_overview()


@router.get("/api/finance/tagging")
def api_tagging():
    return {**finance.get_tagging(), "queue": money_data.get_review_queue()}


@router.get("/api/finance/reports")
def api_reports():
    return finance.get_reports()


@router.get("/api/finance/annual")
def api_annual(year: int | None = None):
    return finance.get_annual(year)


@router.get("/api/finance/annual/plan")
def api_annual_plan(year: int | None = None):
    return finance.get_plan(year)
