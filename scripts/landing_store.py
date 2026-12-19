#!/usr/bin/env python3
"""Landing page layout CLI for the landing subagent.

A thin wrapper over scripts/landing.py (the shared service the dashboard uses too), so the agent and the
web UI (pin buttons, gear editor, customize mode) run the exact same code. Zero-dependency (stdlib only).

--layout accepts a layout id or name (case-insensitive); omit it for the active layout.
A widget <ref> is a widget id, a unique id prefix (4+ chars), or a widget type that appears once in the
layout (e.g. training.volume).
--opt key=value sets one option (repeatable); multi options take a comma list (--opt sports=running,cycling).

Usage:
    python scripts/landing_store.py catalog [--widget training.volume]
        (every widget type: title, group, source page, sizes, options with allowed values and defaults)

    python scripts/landing_store.py layouts list
    python scripts/landing_store.py layouts show [--layout <ref>]
    python scripts/landing_store.py layouts create --name "Race week" [--copy-from <ref>] [--activate]
    python scripts/landing_store.py layouts activate --layout <ref>
    python scripts/landing_store.py layouts rename --layout <ref> --name "New name"
    python scripts/landing_store.py layouts delete --layout <ref>

    python scripts/landing_store.py widgets list [--layout <ref>]
    python scripts/landing_store.py widgets add --widget training.volume [--opt metric=time ...] \
        [--size s|m|l] [--position N] [--title "..."] [--layout <ref>]
    python scripts/landing_store.py widgets update --id <ref> [--opt k=v ...] [--size s|m|l] [--title "..."] \
        [--layout <ref>]          (--title "" clears a title override)
    python scripts/landing_store.py widgets move --id <ref> (--to N | --up | --down | --top | --bottom) [--layout <ref>]
    python scripts/landing_store.py widgets remove --id <ref> [--layout <ref>]

All commands print JSON to stdout. Errors are {"error": ...} on stderr with exit code 1 (not found) or
2 (bad input).
"""

from __future__ import annotations

import argparse
import json
import sys

import landing

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _opts(pairs) -> dict | None:
    if not pairs:
        return None
    out = {}
    for p in pairs:
        if "=" not in p:
            raise landing.LandingError(f"--opt must look like key=value, got {p!r}", 2)
        k, v = p.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def cmd_catalog(args) -> int:
    cat = landing.catalog()
    if args.widget:
        if args.widget not in cat:
            raise landing.LandingError(f"unknown widget {args.widget!r}", 1)
        cat = {args.widget: cat[args.widget]}
    _print(cat)
    return 0


def cmd_layouts_list(args) -> int:
    _print(landing.list_layouts())
    return 0


def cmd_layouts_show(args) -> int:
    _print(landing.get_layout(args.layout))
    return 0


def cmd_layouts_create(args) -> int:
    _print(landing.create_layout(args.name, copy_from=args.copy_from, activate=args.activate))
    return 0


def cmd_layouts_activate(args) -> int:
    _print(landing.activate_layout(args.layout))
    return 0


def cmd_layouts_rename(args) -> int:
    _print(landing.rename_layout(args.layout, args.name))
    return 0


def cmd_layouts_delete(args) -> int:
    _print(landing.delete_layout(args.layout))
    return 0


def cmd_widgets_list(args) -> int:
    lay = landing.get_layout(args.layout)
    _print({"layout": lay["name"], "active": lay["active"], "widgets": lay["widgets"]})
    return 0


def cmd_widgets_add(args) -> int:
    _print(landing.add_widget(args.widget, _opts(args.opt), size=args.size, layout=args.layout,
                              position=args.position, title=args.title))
    return 0


def cmd_widgets_update(args) -> int:
    wid = landing.resolve_widget(args.id, layout=args.layout)["id"]
    kw = {}
    if args.opt:
        kw["options"] = _opts(args.opt)
    if args.size is not None:
        kw["size"] = args.size
    if args.title is not None:
        kw["title"] = args.title
    if not kw:
        raise landing.LandingError("nothing to change; give --opt, --size or --title", 2)
    _print(landing.update_widget(wid, **kw))
    return 0


def cmd_widgets_move(args) -> int:
    wid = landing.resolve_widget(args.id, layout=args.layout)["id"]
    direction = next((d for d in ("up", "down", "top", "bottom") if getattr(args, d)), None)
    _print(landing.move_widget(wid, to=args.to, direction=direction))
    return 0


def cmd_widgets_remove(args) -> int:
    wid = landing.resolve_widget(args.id, layout=args.layout)["id"]
    _print(landing.remove_widget(wid))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Landing page layouts and widgets.")
    sub = parser.add_subparsers(dest="command", required=True)

    cat = sub.add_parser("catalog", help="Widget types and their options.")
    cat.add_argument("--widget", default=None)
    cat.set_defaults(func=cmd_catalog)

    lay = sub.add_parser("layouts", help="Named layouts; one is active.")
    ls = lay.add_subparsers(dest="subcommand", required=True)
    ls.add_parser("list").set_defaults(func=cmd_layouts_list)
    lsh = ls.add_parser("show")
    lsh.add_argument("--layout", default=None)
    lsh.set_defaults(func=cmd_layouts_show)
    lc = ls.add_parser("create")
    lc.add_argument("--name", required=True)
    lc.add_argument("--copy-from", dest="copy_from", default=None)
    lc.add_argument("--activate", action="store_true")
    lc.set_defaults(func=cmd_layouts_create)
    la = ls.add_parser("activate")
    la.add_argument("--layout", required=True)
    la.set_defaults(func=cmd_layouts_activate)
    lr = ls.add_parser("rename")
    lr.add_argument("--layout", required=True)
    lr.add_argument("--name", required=True)
    lr.set_defaults(func=cmd_layouts_rename)
    ld = ls.add_parser("delete")
    ld.add_argument("--layout", required=True)
    ld.set_defaults(func=cmd_layouts_delete)

    wid = sub.add_parser("widgets", help="Widgets in a layout.")
    ws = wid.add_subparsers(dest="subcommand", required=True)
    wl = ws.add_parser("list")
    wl.add_argument("--layout", default=None)
    wl.set_defaults(func=cmd_widgets_list)
    wa = ws.add_parser("add")
    wa.add_argument("--widget", required=True)
    wa.add_argument("--opt", action="append", default=[])
    wa.add_argument("--size", default=None, choices=landing.SIZES)
    wa.add_argument("--position", type=int, default=None)
    wa.add_argument("--title", default=None)
    wa.add_argument("--layout", default=None)
    wa.set_defaults(func=cmd_widgets_add)
    wu = ws.add_parser("update")
    wu.add_argument("--id", required=True)
    wu.add_argument("--opt", action="append", default=[])
    wu.add_argument("--size", default=None, choices=landing.SIZES)
    wu.add_argument("--title", default=None)
    wu.add_argument("--layout", default=None)
    wu.set_defaults(func=cmd_widgets_update)
    wm = ws.add_parser("move")
    wm.add_argument("--id", required=True)
    wm.add_argument("--layout", default=None)
    g = wm.add_mutually_exclusive_group(required=True)
    g.add_argument("--to", type=int, default=None)
    for d in ("up", "down", "top", "bottom"):
        g.add_argument(f"--{d}", action="store_true")
    wm.set_defaults(func=cmd_widgets_move)
    wr = ws.add_parser("remove")
    wr.add_argument("--id", required=True)
    wr.add_argument("--layout", default=None)
    wr.set_defaults(func=cmd_widgets_remove)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except landing.LandingError as exc:
        print(json.dumps({"error": exc.message}), file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
