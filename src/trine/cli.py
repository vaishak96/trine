"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

from . import __version__, stats
from .agent import DISCLAIMER, Agent
from .config import Config, config_path, db_path, load_config
from .csvio import import_expenses, import_fitness
from .db import DB
from .llm import LLMClient, LLMError, OpenAICompatClient
from .parsing import AREAS, ParseError, canonical_value, clean_word, parse_date


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="trine",
        description="Local-first LLM personal agent for health, wealth and skills. "
        "Not medical or financial advice.",
    )
    p.add_argument("--version", action="version", version=f"trine {__version__}")
    p.add_argument("--today", help=argparse.SUPPRESS)  # fixed date for reproducible demos
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("log", help="log one entry, e.g. 'log health sleep 7.5h'")
    s.add_argument("area", choices=AREAS)
    s.add_argument("kind", help="sleep, steps, workout, ... | spend, income | a skill name")
    s.add_argument("value", help="7.5h, 45m, 450, ...")
    s.add_argument("category", nargs="?", default="", help="wealth only, e.g. food")
    s.add_argument("--date", dest="on", help="YYYY-MM-DD, 'yesterday' (default today)")
    s.add_argument("--note", default="")

    s = sub.add_parser("rm", help="delete one entry by id")
    s.add_argument("id", type=int)

    s = sub.add_parser("show", help="list recent entries")
    s.add_argument("--area", choices=AREAS)
    s.add_argument("--days", type=int, default=14)

    g = sub.add_parser("goal", help="manage goals").add_subparsers(dest="goal_cmd", required=True)
    s = g.add_parser("add", help="e.g. 'goal add skill python 300m --period week'")
    s.add_argument("area", choices=AREAS)
    s.add_argument("kind")
    s.add_argument("target")
    s.add_argument("--period", choices=("day", "week", "month"), default="week")
    grp = s.add_mutually_exclusive_group()
    grp.add_argument("--at-least", action="store_true")
    grp.add_argument("--at-most", action="store_true")
    s.add_argument("--category", default="")
    s.add_argument("--title", default="")
    g.add_parser("list", help="list goals with progress")
    s = g.add_parser("rm", help="deactivate a goal")
    s.add_argument("id", type=int)

    s = sub.add_parser("import", help="import a CSV").add_subparsers(dest="kind", required=True)
    e = s.add_parser("expenses", help="bank-statement-like CSV")
    e.add_argument("file", type=Path)
    e.add_argument("--negative-is-spend", action="store_true")
    f = s.add_parser("fitness", help="one-row-per-day fitness CSV")
    f.add_argument("file", type=Path)

    s = sub.add_parser("status", help="deterministic digest: goals, stats, patterns (no LLM)")
    s.add_argument("--days", type=int, default=7)
    s = sub.add_parser("patterns", help="cross-area pattern notes (no LLM)")
    s.add_argument("--days", type=int, default=28)

    for name, h in (("checkin", "daily check-in"), ("review", "weekly review")):
        s = sub.add_parser(name, help=h)
        s.add_argument("--offline", action="store_true", help="print the digest, skip the LLM")
    s = sub.add_parser("chat", help="chat with the agent (history is not saved)")
    s.add_argument("message", nargs="?", help="one-shot question instead of an interactive session")

    sub.add_parser("config", help="show effective configuration and file locations")
    sub.add_parser("disclaimer", help="print the safety disclaimer")
    return p


def _first_run_notice(db: DB) -> None:
    if db.get_meta("disclaimer_shown") is None:
        print(f"NOTE: {DISCLAIMER}\nYour data stays in {db_path()} on this device.\n",
              file=sys.stderr)
        db.set_meta("disclaimer_shown", date.today().isoformat())


def _make_client(cfg: Config) -> LLMClient:
    return OpenAICompatClient(
        cfg.base_url, cfg.model, cfg.api_key, cfg.timeout, cfg.reasoning_effort
    )


def main(argv: list[str] | None = None, client: LLMClient | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config()
    try:
        today = parse_date(args.today) if args.today else date.today()
    except ParseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if args.cmd == "disclaimer":
        print(DISCLAIMER)
        return 0
    if args.cmd == "config":
        print(f"config file : {config_path()} ({'found' if config_path().is_file() else 'absent'})")
        print(f"database    : {db_path()}")
        for k, v in cfg.masked().items():
            print(f"{k:<12}: {v}")
        return 0

    db = DB(db_path())
    try:
        _first_run_notice(db)
        return _dispatch(args, db, cfg, today, client)
    except ParseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    finally:
        db.close()


def _dispatch(args, db: DB, cfg: Config, today: date, client: LLMClient | None) -> int:
    cmd = args.cmd
    if cmd == "log":
        area, kind = args.area, clean_word(args.kind, "kind")
        value, unit = canonical_value(area, kind, args.value)
        cat = clean_word(args.category, "category") if args.category else ""
        if cat and area != "wealth":
            raise ParseError("a category is only used for wealth entries; use --note instead")
        day = parse_date(args.on, today)
        eid = db.add_entry(day, area, kind, value, unit, cat, args.note[:200])
        print(f"logged #{eid}: {day} {area}/{kind}{'/' + cat if cat else ''} "
              f"{value:g}{' ' + unit if unit else ''}")
        return 0
    if cmd == "rm":
        ok = db.delete_entry(args.id)
        print("deleted" if ok else "no such entry")
        return 0 if ok else 1
    if cmd == "show":
        rows = db.entries(area=args.area, since=today - timedelta(days=args.days - 1),
                          until=today, newest_first=True)
        for e in rows:
            cat = f"/{e.category}" if e.category else ""
            note = f"  # {e.note}" if e.note else ""
            print(f"#{e.id:<4} {e.day} {e.area}/{e.kind}{cat} {e.value:g}"
                  f"{' ' + e.unit if e.unit else ''}{note}")
        if not rows:
            print("(no entries)")
        return 0
    if cmd == "goal":
        return _goal(args, db, today)
    if cmd == "import":
        fn = import_expenses if args.kind == "expenses" else import_fitness
        kw = {"negative_is_spend": args.negative_is_spend} if args.kind == "expenses" else {}
        res = fn(db, args.file, **kw)
        print(res.summary())
        for err in res.errors[:10]:
            print(f"  {err}", file=sys.stderr)
        return 0 if not res.errors else 1
    if cmd == "status":
        print(stats.digest(db, today, args.days))
        return 0
    if cmd == "patterns":
        notes = stats.patterns(db, today, args.days)
        print("\n".join(f"- {n.text}" for n in notes) or "(no patterns yet; log more days)")
        return 0
    if cmd in ("checkin", "review"):
        if args.offline:
            print(stats.digest(db, today, 7))
            return 0
        agent = Agent(client or _make_client(cfg), db, today)
        return _run_llm(lambda: agent.checkin() if cmd == "checkin" else agent.review(), db, today)
    if cmd == "chat":
        agent = Agent(client or _make_client(cfg), db, today)
        if args.message:
            return _run_llm(lambda: agent.ask(args.message), db, today)
        print("trine chat (not saved). Type /quit to leave.")
        while True:
            try:
                line = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if line in ("/quit", "/exit"):
                return 0
            if line:
                _run_llm(lambda line=line: agent.ask(line), db, today)
    return 2


def _run_llm(fn, db: DB, today: date) -> int:
    try:
        res = fn()
    except LLMError as e:
        print(f"LLM unavailable: {e}\nShowing the local digest instead:\n", file=sys.stderr)
        print(stats.digest(db, today, 7))
        return 3
    print(res.text or "(empty reply)")
    return 0


def _goal(args, db: DB, today: date) -> int:
    if args.goal_cmd == "add":
        kind = clean_word(args.kind, "kind")
        target, unit = canonical_value(args.area, kind, args.target)
        direction = "at_most" if (args.at_most or (
            args.area == "wealth" and kind == "spend" and not args.at_least)) else "at_least"
        cat = clean_word(args.category, "category") if args.category else ""
        gid = db.add_goal(args.area, kind, target, unit, args.period, direction, cat,
                          args.title[:80])
        print(f"goal #{gid} added: {args.area}/{kind} {direction.replace('_', ' ')} "
              f"{target:g}{' ' + unit if unit else ''} per {args.period}")
        return 0
    if args.goal_cmd == "list":
        goals = db.goals()
        for g in goals:
            print(stats.goal_progress(db, g, today).line())
        if not goals:
            print("(no goals; add one with 'trine goal add ...')")
        return 0
    ok = db.remove_goal(args.id)
    print("goal removed" if ok else "no such active goal")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
