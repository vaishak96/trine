"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from . import __version__, stats
from .actions import add_goal, log_entry
from .agent import DISCLAIMER, Agent, ApprovalRequest
from .config import Config, config_path, db_path, load_config
from .csvio import import_expenses, import_fitness
from .db import DB
from .llm import LLMClient, LLMError
from .mailer import SmtpConfig
from .mcp import McpManager
from .parsing import AREAS, ParseError, parse_date
from .providers import active_name, listed, make_client, pick
from .reminders import describe_reminder, preview_reminder, run_due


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
    s.add_argument("--provider", help="provider name (see 'trine providers')")
    s.add_argument("--model", help="model name for this chat")
    s.add_argument("--no-mcp", action="store_true", help="do not start configured MCP servers")

    sub.add_parser("providers", help="list known model providers (keys are never shown)")
    m = sub.add_parser("mcp", help="MCP servers from config.json").add_subparsers(
        dest="mcp_cmd", required=True)
    m.add_parser("list", help="start each configured server, list its tools, stop it")
    r = sub.add_parser("remind", help="reminders").add_subparsers(dest="rem_cmd", required=True)
    s = r.add_parser("add", help='e.g. remind add "call mom" --at "2026-12-13 18:00"')
    s.add_argument("text")
    s.add_argument("--at", required=True, help="local time, YYYY-MM-DD HH:MM")
    s.add_argument("--repeat", choices=("none", "daily", "weekly"), default="none")
    r.add_parser("list", help="pending and due reminders")
    for nm, h in (("done", "mark a due reminder done"), ("rm", "delete a reminder")):
        s = r.add_parser(nm, help=h)
        s.add_argument("id", type=int)
    s = r.add_parser("run", help="deliver due reminders once and exit (for launchd or cron)")
    s.add_argument("--quiet", action="store_true")
    sub.add_parser("audit", help="what the agent asked to do, and your answer")
    m = sub.add_parser("memory", help="notes the agent may use").add_subparsers(
        dest="mem_cmd", required=True)
    m.add_parser("list", help="show saved notes")
    s = m.add_parser("rm", help="forget one note")
    s.add_argument("id", type=int)

    s = sub.add_parser("ui", help="open the local dashboard in your browser")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-open", action="store_true", help="do not open a browser window")

    sub.add_parser("config", help="show effective configuration and file locations")
    sub.add_parser("disclaimer", help="print the safety disclaimer")
    return p


def _first_run_notice(db: DB) -> None:
    if db.get_meta("disclaimer_shown") is None:
        print(f"NOTE: {DISCLAIMER}\nYour data stays in {db_path()} on this device.\n",
              file=sys.stderr)
        db.set_meta("disclaimer_shown", date.today().isoformat())


def _make_client(cfg: Config, provider: str | None = None, model: str | None = None) -> LLMClient:
    return make_client(pick(cfg, provider, model))


def _smtp(cfg: Config) -> SmtpConfig | None:
    return SmtpConfig.from_dict(cfg.smtp) if cfg.smtp else None


def _ask_tty(req: ApprovalRequest) -> bool:
    """y/N prompt for CLI chat. Without a terminal the answer is no."""
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        print(f"[denied: {req.summary} (no terminal to ask)]", file=sys.stderr)
        return False
    print(f"\n{req.summary}", file=sys.stderr)
    if req.kind == "email":  # show the whole draft, not a summary
        for k in ("to", "subject", "body"):
            print(f"  {k}: {req.args[k]}", file=sys.stderr)
    else:
        print(f"  arguments: {json.dumps(req.args)}", file=sys.stderr)
    try:
        return input("  allow? [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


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
    if args.cmd == "providers":
        act = active_name(cfg)
        for sp in listed(cfg):
            where = "this device" if sp.local else "leaves this device"
            mark = "*" if sp.name == act else " "
            print(f"{mark} {sp.name:<11} {sp.type:<9} {sp.base_url:<38} "
                  f"model={sp.model or '(none)'}  {where}")
        return 0
    if args.cmd == "mcp":
        return _mcp_list(cfg)

    if args.cmd == "ui":
        from .server import serve

        return serve(cfg, args.port, open_browser=not args.no_open, client=client,
                     today=today if args.today else None)

    db = DB(db_path())
    try:
        _first_run_notice(db)
        return _dispatch(args, db, cfg, today, client)
    except (ParseError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    finally:
        db.close()


def _dispatch(args, db: DB, cfg: Config, today: date, client: LLMClient | None) -> int:
    cmd = args.cmd
    if cmd == "log":
        r = log_entry(db, args.area, args.kind, args.value, args.category, args.on,
                      args.note, today)
        cat, unit = r["category"], r["unit"]
        print(f"logged #{r['id']}: {r['day']} {r['area']}/{r['kind']}{'/' + cat if cat else ''} "
              f"{r['value']:g}{' ' + unit if unit else ''}")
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
    if cmd == "remind":
        return _remind(args, db)
    if cmd == "audit":
        for a in db.audit(50):
            print(f"{a['at']}  {a['kind']:<9} {a['outcome']:<11} {a['summary']}")
        return 0
    if cmd == "memory":
        if args.mem_cmd == "list":
            for n in db.memories(100):
                print(f"#{n['id']:<4} {n['created_at'][:10]}  {n['text']}")
            return 0
        ok = db.delete_memory(args.id)
        print("forgotten" if ok else "no such note")
        return 0 if ok else 1
    if cmd in ("checkin", "review"):
        if args.offline:
            print(stats.digest(db, today, 7))
            return 0
        agent = Agent(client or _make_client(cfg), db, today, approver=_ask_tty,
                      contacts=cfg.email_contacts)
        return _run_llm(lambda: agent.checkin() if cmd == "checkin" else agent.review(), db, today)
    if cmd == "chat":
        mcp = (McpManager(cfg.mcp_servers, cfg.mcp_allow)
               if cfg.mcp_servers and not args.no_mcp else None)
        try:
            return _chat(args, db, cfg, today, client, mcp)
        finally:
            if mcp:
                mcp.close()
    return 2


def _chat(args, db: DB, cfg: Config, today: date, client: LLMClient | None,
          mcp: McpManager | None) -> int:
    try:
        llm = client or _make_client(cfg, args.provider, args.model)
    except LLMError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    agent = Agent(llm, db, today, approver=_ask_tty, mcp=mcp)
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


def _remind(args, db: DB) -> int:
    now = datetime.now()
    if args.rem_cmd == "add":
        p = preview_reminder(args.text, args.at, args.repeat, now)
        rid = db.add_reminder(p["text"], p["at"], p["repeat"])
        print(f"reminder #{rid}: {describe_reminder(p)}")
        return 0
    if args.rem_cmd == "list":
        rows = db.reminders()
        for r in rows:
            mark = "DUE " if r["state"] == "fired" else "    "
            rep = f" (repeats {r['repeat']})" if r["repeat"] else ""
            print(f"#{r['id']:<4}{mark}{r['due_at']}  {r['text']}{rep}")
        if not rows:
            print("(no reminders)")
        return 0
    if args.rem_cmd == "run":
        fired = run_due(db, now)
        if not args.quiet:
            for r in fired:
                print(f"delivered: {r['text']}")
        return 0
    ok = (db.update_reminder(args.id, state="done") if args.rem_cmd == "done"
          else db.delete_reminder(args.id))
    print("ok" if ok else "no such reminder")
    return 0 if ok else 1


def _mcp_list(cfg: Config) -> int:
    if not cfg.mcp_servers:
        print('no MCP servers configured. Add an "mcpServers" block to '
              f"{config_path()} (see README).")
        return 0
    mcp = McpManager(cfg.mcp_servers, cfg.mcp_allow)
    try:
        mcp.start()
        bad = 0
        for st in mcp.status():
            if st["error"]:
                bad += 1
                print(f"{st['name']}: FAILED - {st['error']}")
                continue
            print(f"{st['name']}: {len(st['tools'])} tools ({st['command']})")
            for t in st["tools"]:
                print(f"  {t['name']}  {'allowlisted' if t['allowed'] else 'asks each time'}")
        return 1 if bad else 0
    finally:
        mcp.close()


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
        direction = "at_most" if args.at_most else "at_least" if args.at_least else None
        g = add_goal(db, args.area, args.kind, args.target, args.period, direction,
                     args.category, args.title)
        print(f"goal #{g['id']} added: {g['area']}/{g['kind']} "
              f"{g['direction'].replace('_', ' ')} "
              f"{g['target']:g}{' ' + g['unit'] if g['unit'] else ''} per {g['period']}")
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
