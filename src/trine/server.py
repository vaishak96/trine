"""Local web dashboard: a thin JSON view over db / stats / agent / parsing / csvio.

Standard library only. Binds 127.0.0.1, rejects foreign Host/Origin headers (DNS
rebinding and cross-site requests), takes mutating requests as JSON POST only, caps body
size, and never sends the API key to the browser. Chat history lives in memory only.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
import urllib.parse
import webbrowser
from datetime import date, datetime, time, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import stats
from .actions import add_goal, log_entry, parse_quick
from .agent import DISCLAIMER, Agent, ApprovalRequest
from .config import Config, db_path
from .csvio import import_expenses, import_fitness
from .db import DB
from .llm import LLMClient, LLMError
from .mailer import SmtpConfig
from .mcp import McpManager
from .parsing import ParseError
from .providers import list_models, listed, make_client, pick, public_info, registry
from .reminders import run_due, snooze

MAX_BODY = 2 * 1024 * 1024  # a year of bank statements is far below this
MAX_CHAT = 2000
STATIC = Path(__file__).parent / "static"
APPROVAL_TIMEOUT = 300.0  # an unanswered confirmation is a no
CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class Turn:
    """One chat turn running in a worker thread that may pause to ask the user.

    ``wait()`` returns the final answer or the pending confirmation, whichever comes first,
    so the browser needs no polling: it answers with ``/api/approve`` and gets the next state.
    """

    def __init__(self, ask_timeout: float = APPROVAL_TIMEOUT):
        self.id = secrets.token_hex(8)
        self.cv = threading.Condition()
        self.pending: dict | None = None
        self.result: dict | None = None
        self.ask_timeout = ask_timeout
        self._seq = 0
        self._answer: bool | None = None

    def approver(self, req: ApprovalRequest) -> bool:  # worker thread
        with self.cv:
            self._seq += 1
            self._answer = None
            self.pending = {"id": self._seq, "kind": req.kind, "name": req.name,
                            "summary": req.summary, "args": req.args, "server": req.server}
            self.cv.notify_all()
            got = self.cv.wait_for(lambda: self._answer is not None, timeout=self.ask_timeout)
            self.pending = None
            ok = bool(self._answer) if got else False
            self._answer = None
            return ok

    def finish(self, result: dict) -> None:
        with self.cv:
            self.result = result
            self.cv.notify_all()

    def answer(self, rid: object, approve: bool) -> bool:
        with self.cv:
            if self.pending is None or self.pending["id"] != rid:
                return False
            self._answer = approve
            self.pending = None
            self.cv.notify_all()
            return True

    def cancel(self) -> None:
        with self.cv:
            if self.pending is not None:
                self._answer, self.pending = False, None
                self.cv.notify_all()

    def wait(self, timeout: float | None = None) -> dict:
        with self.cv:
            self.cv.wait_for(lambda: self.result is not None or self.pending is not None,
                             timeout=timeout)
            if self.result is not None:
                return {**self.result, "done": True}
            if self.pending is not None:
                return {"ok": True, "done": False, "turn": self.id, "pending": self.pending}
            return {"ok": False, "done": True, "error": "no reply yet"}


class App:
    """Shared state: config, model choice, MCP manager, in-memory chat history."""

    def __init__(self, cfg: Config, client: LLMClient | None = None, today: date | None = None,
                 database: str | Path | None = None, mcp: McpManager | None = None):
        self.cfg, self.client, self.fixed_today = cfg, client, today
        self.database = database or db_path()
        self.history: list[dict] = []
        self.tools_ok = True
        self.chat_lock = threading.Lock()
        self.provider: str | None = None  # picker choice for this session (never persisted)
        self.model: str | None = None
        self.mcp = mcp if mcp is not None else (
            McpManager(cfg.mcp_servers, cfg.mcp_allow) if cfg.mcp_servers else None)
        self.turn: Turn | None = None
        self.approval_timeout = APPROVAL_TIMEOUT
        self.smtp = SmtpConfig.from_dict(cfg.smtp) if cfg.smtp else None
        self._stop = threading.Event()

    def now(self) -> datetime:
        return datetime.combine(self.fixed_today, time(9, 0)) if self.fixed_today \
            else datetime.now()

    def start_scheduler(self, interval: float = 30.0) -> None:
        """Deliver due reminders while the dashboard runs. Desktop notification only."""
        def loop() -> None:
            while not self._stop.wait(interval):
                db = self.open_db()
                try:
                    run_due(db, self.now())
                except Exception:  # noqa: BLE001 - a bad tick must not kill the thread
                    pass
                finally:
                    db.close()
        threading.Thread(target=loop, daemon=True).start()

    def today(self) -> date:
        return self.fixed_today or date.today()

    def spec(self):
        return pick(self.cfg, self.provider, self.model)

    def llm(self) -> LLMClient:
        return self.client or make_client(self.spec())

    def open_db(self) -> DB:
        return DB(self.database)  # one connection per request: sqlite is not thread-shared

    def close(self) -> None:
        self._stop.set()
        if self.turn:
            self.turn.cancel()
        if self.mcp:
            self.mcp.close()


def _entry_json(e) -> dict:
    return {"id": e.id, "day": e.day, "area": e.area, "kind": e.kind, "category": e.category,
            "value": e.value, "unit": e.unit, "note": e.note, "source": e.source}


def _series(db: DB, today: date, days: int = 30) -> dict:
    """Per-day chart data for the last ``days`` days (oldest first)."""
    since = today - timedelta(days=days - 1)
    labels = [str(since + timedelta(days=i)) for i in range(days)]

    def by_day(entries, mean=False):
        acc: dict[str, list[float]] = {}
        for e in entries:
            acc.setdefault(e.day, []).append(e.value)
        return [(sum(acc[d]) / len(acc[d]) if mean else sum(acc[d])) if d in acc else None
                for d in labels]

    q = lambda area, kind: db.entries(area=area, kind=kind, since=since, until=today)  # noqa: E731
    spend = db.entries(area="wealth", kind="spend", since=since, until=today)

    def cats(rows) -> list[dict]:
        tot: dict[str, float] = {}
        for e in rows:
            k = e.category or "uncategorised"
            tot[k] = tot.get(k, 0) + e.value
        return [{"category": k, "total": round(v, 2)}
                for k, v in sorted(tot.items(), key=lambda kv: -kv[1])]

    week = str(today - timedelta(days=6))
    skill_rows = db.entries(area="skill", since=since, until=today)
    return {
        "days": labels,
        "sleep": by_day(q("health", "sleep"), mean=True),
        "steps": by_day(q("health", "steps")),
        "spend": by_day(spend),
        "practice": by_day(skill_rows),
        "spend_by_category": {"7": cats(e for e in spend if e.day >= week), "30": cats(spend)},
    }


def _goal_json(db: DB, g, today: date) -> dict:
    p = stats.goal_progress(db, g, today)
    return {"id": g.id, "area": g.area, "kind": g.kind, "category": g.category,
            "title": g.title, "target": g.target, "unit": g.unit, "period": g.period,
            "direction": g.direction, "actual": p.actual, "pct": p.pct,
            "on_track": p.on_track, "since": p.since, "until": p.until, "line": p.line()}


def today_card(db: DB, today: date) -> dict:
    """The daily nudge: computed locally from the logs, no model call, nothing sent anywhere."""
    logged = [f"{e.area}/{e.kind}{'/' + e.category if e.category else ''} {e.value:g}"
              f"{' ' + e.unit if e.unit else ''}"
              for e in db.entries(since=today, until=today, newest_first=True)]
    short = [p.line() for p in (stats.goal_progress(db, g, today) for g in db.goals())
             if not p.on_track]
    notes = stats.patterns(db, today)
    return {"logged": logged, "goals_short": short[:3],
            "pattern": notes[0].text if notes else ""}


def dashboard(app: App, db: DB) -> dict:
    today = app.today()
    spec = app.spec()
    return {
        "today": str(today),
        "model": spec.model,
        "base_url": spec.base_url,
        "current": {"provider": spec.name, "model": spec.model, "local": spec.local},
        "providers": [public_info(sp) for sp in listed(app.cfg)],
        "mcp": app.mcp.status() if app.mcp else [],
        "memory": db.memories(100),
        "reminders": {"due": db.reminders(("fired",)),
                      "upcoming": [r for r in db.reminders(("pending",))]},
        "audit": db.audit(20),
        "email": {"enabled": app.smtp is not None, "from": app.smtp.sender if app.smtp else "",
                  "sent": db.sent_mail(5)},
        "hosted_warning": not spec.local,
        "today_card": today_card(db, today),
        "disclaimer": DISCLAIMER,
        "entries": [_entry_json(e) for e in db.entries(
            since=today - timedelta(days=29), until=today, limit=12, newest_first=True)],
        "total_entries": db.count_entries(),
        "goals": [_goal_json(db, g, today) for g in db.goals()],
        "series": _series(db, today),
        "patterns": [n.as_dict() for n in stats.patterns(db, today)],
    }


def _import(db: DB, body: dict) -> dict:
    kind, text = body.get("kind"), body.get("content")
    if kind not in ("expenses", "fitness") or not isinstance(text, str):
        raise ApiError(400, "send {kind: 'expenses'|'fitness', content: <csv text>}")
    name = os.path.basename(str(body.get("filename") or "upload.csv"))[:60] or "upload.csv"
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / name
        path.write_text(text, encoding="utf-8")
        try:
            if kind == "expenses":
                res = import_expenses(
                    db, path, negative_is_spend=bool(body.get("negative_is_spend")))
            else:
                res = import_fitness(db, path)
        except UnicodeDecodeError:
            raise ParseError("file is not valid UTF-8 text") from None
    return {"inserted": res.inserted, "duplicates": res.duplicates,
            "errors": res.errors[:10], "n_errors": len(res.errors), "summary": res.summary()}


def _run_turn(app: App, turn: Turn, action: str, msg: str) -> None:
    """Worker thread body: owns its own DB connection and releases the chat lock."""
    db = app.open_db()
    try:
        today = app.today()
        agent = Agent(app.llm(), db, today, approver=turn.approver, mcp=app.mcp,
                      mailer=app.smtp, contacts=app.cfg.email_contacts, now=app.now)
        agent.history, agent.tools_ok = list(app.history), app.tools_ok
        try:
            res = (agent.ask(msg) if action == "ask"
                   else agent.checkin() if action == "checkin" else agent.review())
        except LLMError as e:
            turn.finish({"ok": False, "error": str(e), "digest": stats.digest(db, today, 7)})
            return
        app.history, app.tools_ok = agent.history[-40:], agent.tools_ok  # memory only
        turn.finish({"ok": True, "text": res.text or "(empty reply)",
                     "tools": [name for name, _ in res.tool_calls]})
    except Exception:  # noqa: BLE001 - never leak internals or secrets
        turn.finish({"ok": False, "error": "internal error"})
    finally:
        db.close()
        app.chat_lock.release()


def _chat(app: App, db: DB, body: dict) -> dict:
    action = body.get("action", "ask")
    msg = str(body.get("message") or "").strip()
    if action not in ("ask", "checkin", "review", "reset"):
        raise ApiError(400, "unknown chat action")
    if action == "reset":
        if app.turn:
            app.turn.cancel()
        app.history, app.tools_ok = [], True
        return {"ok": True}
    if action == "ask" and (not msg or len(msg) > MAX_CHAT):
        raise ApiError(400, f"message must be 1-{MAX_CHAT} characters")
    if not app.chat_lock.acquire(blocking=False):
        raise ApiError(409, "a reply is still in progress")
    turn = Turn(app.approval_timeout)
    app.turn = turn
    threading.Thread(target=_run_turn, args=(app, turn, action, msg), daemon=True).start()
    return turn.wait()


def _approve(app: App, body: dict) -> dict:
    turn = app.turn
    if turn is None or body.get("turn") != turn.id or not isinstance(body.get("approve"), bool):
        raise ApiError(409, "no such pending confirmation")
    if not turn.answer(body.get("id"), body["approve"]):
        raise ApiError(409, "that confirmation was already answered or expired")
    return turn.wait()


def _set_model(app: App, body: dict) -> dict:
    name, model = body.get("provider"), body.get("model")
    if not isinstance(name, str) or name not in registry(app.cfg):
        raise ApiError(400, "unknown provider")
    if (not isinstance(model, str) or not 0 < len(model.strip()) <= 120
            or any(ord(ch) < 32 for ch in model)):
        raise ApiError(400, "model must be a short string")
    app.provider, app.model = name, model.strip()
    app.tools_ok = True  # the new model may support tools
    spec = app.spec()
    return {"provider": spec.name, "model": spec.model, "local": spec.local}


def _models(app: App, query: str) -> dict:
    name = ""
    for part in query.split("&"):
        k, _, v = part.partition("=")
        if k == "provider":
            name = urllib.parse.unquote(v)
    if name not in registry(app.cfg):
        raise ApiError(400, "unknown provider")
    models, err = list_models(registry(app.cfg)[name])
    return {"provider": name, "models": models, "error": err}


def route_post(app: App, db: DB, path: str, body: dict) -> dict:
    today = app.today()
    if path == "/api/log":
        text = body.get("text")
        if isinstance(text, str) and text.strip():
            area, kind, value, cat = parse_quick(text, body.get("area") or None)
        else:
            area, kind = str(body.get("area", "")), str(body.get("kind", ""))
            value, cat = str(body.get("value", "")), str(body.get("category", ""))
        if area not in ("health", "wealth", "skill"):
            raise ParseError("area must be health, wealth or skill")
        return log_entry(db, area, kind, value, cat or str(body.get("category") or ""),
                         body.get("date") or None, str(body.get("note") or ""), today)
    if path == "/api/delete":
        eid = body.get("id")
        if not isinstance(eid, int) or isinstance(eid, bool):
            raise ApiError(400, "id must be an integer")
        if not db.delete_entry(eid):
            raise ApiError(404, "no such entry")
        return {"deleted": eid}
    if path == "/api/goal":
        return add_goal(db, str(body.get("area", "")), str(body.get("kind", "")),
                        str(body.get("target", "")), str(body.get("period") or "week"),
                        body.get("direction") or None, str(body.get("category") or ""),
                        str(body.get("title") or ""))
    if path == "/api/goal/delete":
        gid = body.get("id")
        if not isinstance(gid, int) or isinstance(gid, bool) or not db.remove_goal(gid):
            raise ApiError(404, "no such active goal")
        return {"removed": gid}
    if path == "/api/import":
        return _import(db, body)
    if path == "/api/chat":
        return _chat(app, db, body)
    if path == "/api/approve":
        return _approve(app, body)
    if path == "/api/model":
        return _set_model(app, body)
    if path in ("/api/reminder/done", "/api/reminder/delete", "/api/reminder/snooze"):
        rid = body.get("id")
        if not isinstance(rid, int) or isinstance(rid, bool):
            raise ApiError(400, "id must be an integer")
        if path.endswith("snooze"):
            mins = body.get("minutes", 10)
            if not isinstance(mins, int) or isinstance(mins, bool):
                raise ApiError(400, "minutes must be an integer")
            ok = snooze(db, rid, mins, app.now())
        elif path.endswith("done"):
            ok = db.update_reminder(rid, state="done")
        else:
            ok = db.delete_reminder(rid)
        if not ok:
            raise ApiError(404, "no such reminder")
        return {"ok": True, "id": rid}
    if path == "/api/memory/delete":
        mid = body.get("id")
        if not isinstance(mid, int) or isinstance(mid, bool) or not db.delete_memory(mid):
            raise ApiError(404, "no such note")
        return {"deleted": mid}
    raise ApiError(404, "not found")


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "trine-ui"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # quiet; never log bodies
            pass

        # -- helpers ---------------------------------------------------
        def _allowed_hosts(self) -> set[str]:
            port = self.server.server_address[1]
            return {f"127.0.0.1:{port}", f"localhost:{port}"}

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj: dict) -> None:
            self._send(status, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def _guard(self) -> bool:
            if self.headers.get("Host", "") not in self._allowed_hosts():
                self._json(HTTPStatus.FORBIDDEN, {"error": "bad Host header"})
                return False
            return True

        # -- verbs -----------------------------------------------------
        def do_GET(self):  # noqa: N802
            if not self._guard():
                return
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif path == "/api/models":
                try:
                    self._json(200, _models(app, self.path.partition("?")[2]))
                except ApiError as e:
                    self._json(e.status, {"error": e.message})
            elif path == "/api/dashboard":
                db = app.open_db()
                try:
                    self._json(200, dashboard(app, db))
                finally:
                    db.close()
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._guard():
                return
            try:
                origin = self.headers.get("Origin")
                if origin is not None and origin not in {
                        f"http://{h}" for h in self._allowed_hosts()}:
                    raise ApiError(403, "bad Origin header")
                ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if ctype != "application/json":
                    raise ApiError(415, "Content-Type must be application/json")
                try:
                    n = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    raise ApiError(411, "Content-Length required") from None
                if n < 0 or n > MAX_BODY:
                    self.close_connection = True
                    raise ApiError(413, f"body larger than {MAX_BODY // 1024} KB")
                try:
                    body = json.loads(self.rfile.read(n).decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    raise ApiError(400, "body is not valid JSON") from None
                if not isinstance(body, dict):
                    raise ApiError(400, "body must be a JSON object")
                db = app.open_db()
                try:
                    out = route_post(app, db, self.path.split("?", 1)[0], body)
                finally:
                    db.close()
                self._json(200, out)
            except ApiError as e:
                self._json(e.status, {"error": e.message})
            except ParseError as e:
                self._json(400, {"error": str(e)})
            except Exception:  # noqa: BLE001 - never leak internals or secrets
                self._json(500, {"error": "internal error"})

    return Handler


def create_server(app: App, port: int = 8765) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    srv.daemon_threads = True
    return srv


def serve(cfg: Config, port: int = 8765, open_browser: bool = True,
          client: LLMClient | None = None, today: date | None = None) -> int:
    app = App(cfg, client, today)
    try:
        srv = create_server(app, port)
    except OSError as e:
        print(f"error: cannot listen on 127.0.0.1:{port}: {e.strerror or e}")
        return 1
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    db = app.open_db()  # creates the database and shows the first-run notice once
    if db.get_meta("disclaimer_shown") is None:
        print(f"NOTE: {DISCLAIMER}")
        db.set_meta("disclaimer_shown", date.today().isoformat())
    db.close()
    app.start_scheduler()
    print(f"trine dashboard on {url} (this device only). Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.3, webbrowser.open, args=(url,)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        srv.server_close()
        app.close()
    return 0
