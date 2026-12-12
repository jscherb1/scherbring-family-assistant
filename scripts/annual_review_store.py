#!/usr/bin/env python3
"""Annual financial review CLI for the finance-reporter and finance subagents.

A thin wrapper over scripts/annual_review.py (the shared service the dashboard uses too), so the
agents and the web UI run the exact same code. Zero-dependency (Python stdlib only). Read-only against
Monarch: it works from the local snapshot, which `money_sync.py --mode history` backfills.

Usage:
    python scripts/annual_review_store.py build [--year 2026] [--as-of YYYY-MM-DD] [--out <path.json>] [--save-proposals]
        (the whole review as JSON; --out writes it to a file and prints a short summary instead;
         --save-proposals stores the flagged budget lines as next year's proposals)

    python scripts/annual_review_store.py plan list --year 2027
    python scripts/annual_review_store.py plan add --year 2027 --name "Disney" --estimate 6000 \
        [--kind vacation|holiday|event|other] [--month 3] [--reference-tag "Disney 2025"] [--notes "..."]
    python scripts/annual_review_store.py plan update --id <id> [--name ...] [--estimate ...] [--kind ...] \
        [--month ...] [--reference-tag ...] [--notes ...]
    python scripts/annual_review_store.py plan delete --id <id>

    python scripts/annual_review_store.py proposals list --year 2027 [--status proposed|applied|declined]
    python scripts/annual_review_store.py proposals mark --year 2027 --line "<line id or name>" \
        --status applied|declined|proposed

    python scripts/annual_review_store.py config get
    python scripts/annual_review_store.py config set --key one_off_threshold --value 3000

All commands print JSON to stdout. Errors are {"error": ...} on stderr with exit code 1
(not found) or 2 (bad input).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import annual_review as ar

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_build(args) -> int:
    review = ar.build(args.year, args.as_of)
    if args.save_proposals:
        review["next_year"]["proposals"] = ar.save_proposals(review)
    if not args.out:
        _print(review)
        return 0
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(review, ensure_ascii=False, indent=1), encoding="utf-8")
    hl, proj = review["headline"], review.get("projection") or {}
    _print({"path": str(out), "year": review["year"], "as_of": review["as_of"], "headline": hl,
            "projection": proj or None, "events_total": review["events"]["total"],
            "one_offs": len(review["one_offs"]["items"]), "budget_lines_flagged": review["budget"]["flagged"],
            "data_quality": review["data_quality"],
            "proposals": review["next_year"]["proposals"]["counts"]})
    return 0


def cmd_plan_list(args) -> int:
    _print(ar.list_events(args.year))
    return 0


def cmd_plan_add(args) -> int:
    _print(ar.add_event(args.year, args.name, args.estimate, kind=args.kind, month=args.month,
                        reference_tag=args.reference_tag, notes=args.notes))
    return 0


def cmd_plan_update(args) -> int:
    _print(ar.update_event(args.id, name=args.name, estimate=args.estimate, kind=args.kind, month=args.month,
                           reference_tag=args.reference_tag, notes=args.notes))
    return 0


def cmd_plan_delete(args) -> int:
    _print(ar.delete_event(args.id))
    return 0


def cmd_proposals_list(args) -> int:
    _print(ar.list_proposals(args.year, args.status))
    return 0


def cmd_proposals_mark(args) -> int:
    _print(ar.mark_proposal(args.year, args.line, args.status))
    return 0


def cmd_config_get(args) -> int:
    _print(ar.get_config())
    return 0


def cmd_config_set(args) -> int:
    _print(ar.set_config(args.key, args.value))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build")
    b.add_argument("--year", type=int, default=None)
    b.add_argument("--as-of", default=None)
    b.add_argument("--out", default=None)
    b.add_argument("--save-proposals", action="store_true")
    b.set_defaults(func=cmd_build)

    plan = sub.add_parser("plan").add_subparsers(dest="plan_cmd", required=True)
    pl = plan.add_parser("list")
    pl.add_argument("--year", type=int, required=True)
    pl.set_defaults(func=cmd_plan_list)
    pa = plan.add_parser("add")
    pa.add_argument("--year", type=int, required=True)
    pa.add_argument("--name", required=True)
    pa.add_argument("--estimate", type=float, required=True)
    pa.add_argument("--kind", default="event", choices=ar.EVENT_KINDS)
    pa.add_argument("--month", type=int, default=None)
    pa.add_argument("--reference-tag", default=None)
    pa.add_argument("--notes", default=None)
    pa.set_defaults(func=cmd_plan_add)
    pu = plan.add_parser("update")
    pu.add_argument("--id", required=True)
    pu.add_argument("--name", default=None)
    pu.add_argument("--estimate", type=float, default=None)
    pu.add_argument("--kind", default=None, choices=ar.EVENT_KINDS)
    pu.add_argument("--month", type=int, default=None)
    pu.add_argument("--reference-tag", default=None)
    pu.add_argument("--notes", default=None)
    pu.set_defaults(func=cmd_plan_update)
    pd = plan.add_parser("delete")
    pd.add_argument("--id", required=True)
    pd.set_defaults(func=cmd_plan_delete)

    prop = sub.add_parser("proposals").add_subparsers(dest="prop_cmd", required=True)
    ql = prop.add_parser("list")
    ql.add_argument("--year", type=int, required=True)
    ql.add_argument("--status", default=None, choices=ar.PROPOSAL_STATUSES)
    ql.set_defaults(func=cmd_proposals_list)
    qm = prop.add_parser("mark")
    qm.add_argument("--year", type=int, required=True)
    qm.add_argument("--line", required=True)
    qm.add_argument("--status", required=True, choices=ar.PROPOSAL_STATUSES)
    qm.set_defaults(func=cmd_proposals_mark)

    cfg = sub.add_parser("config").add_subparsers(dest="config_cmd", required=True)
    cfg.add_parser("get").set_defaults(func=cmd_config_get)
    cs = cfg.add_parser("set")
    cs.add_argument("--key", required=True)
    cs.add_argument("--value", required=True)
    cs.set_defaults(func=cmd_config_set)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ar.AnnualReviewError as exc:
        print(json.dumps({"error": exc.message}), file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
