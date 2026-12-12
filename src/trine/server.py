"""Local web dashboard: a thin JSON view over db / stats / agent / parsing / csvio.

Standard library only. Binds 127.0.0.1, rejects foreign Host/Origin headers (DNS
rebinding and cross-site requests), takes mutating requests as JSON POST only, caps body
size, and never sends the API key to the browser. Chat history lives in memory only.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import webbrowser
from datetime import date, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import stats
from .actions import add_goal, log_entry, parse_quick
from .agent import DISCLAIMER, Agent
from .config import Config, db_path
from .csvio import import_expenses, import_fitness
from .db import DB
from .llm import LLMClient, LLMError, OpenAICompatClient
from .parsing import ParseError

MAX_BODY = 2 * 1024 * 1024  # a year of bank statements is far below this
MAX_CHAT = 2000
STATIC = Path(__file__).parent / "static"
CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; connect-src 'self'; img-src 'self' data:; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class App:
    """Shared state: config, LLM client factory, and in-memory chat history."""

    def __init__(self, cfg: Config, client: LLMClient | None = None, today: date | None = None,
                 database: str | Path | None = None):
        self.cfg, self.client, self.fixed_today = cfg, client, today
        self.database = database or db_path()
        self.history: list[dict] = []
        self.tools_ok = True
        self.chat_lock = threading.Lock()

    def today(self) -> date:
        return self.fixed_today or date.today()

    def llm(self) -> LLMClient:
        c = self.cfg
        return self.client or OpenAICompatClient(
            c.base_url, c.model, c.api_key, c.timeout, c.reasoning_effort)

    def open_db(self) -> DB:
        return DB(self.database)  # one connection per request: sqlite is not thread-shared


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


def dashboard(app: App, db: DB) -> dict:
    today = app.today()
    c = app.cfg
    return {
        "today": str(today),
        "model": c.model,
        "base_url": c.base_url,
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


def _chat(app: App, db: DB, body: dict) -> dict:
    action = body.get("action", "ask")
    msg = str(body.get("message") or "").strip()
    if action not in ("ask", "checkin", "review", "reset"):
        raise ApiError(400, "unknown chat action")
    if action == "reset":
        app.history, app.tools_ok = [], True
        return {"ok": True}
    if action == "ask" and (not msg or len(msg) > MAX_CHAT):
        raise ApiError(400, f"message must be 1-{MAX_CHAT} characters")
    today = app.today()
    with app.chat_lock:
        agent = Agent(app.llm(), db, today)
        agent.history, agent.tools_ok = list(app.history), app.tools_ok
        try:
            res = (agent.ask(msg) if action == "ask"
                   else agent.checkin() if action == "checkin" else agent.review())
        except LLMError as e:
            return {"ok": False, "error": str(e), "digest": stats.digest(db, today, 7)}
        app.history, app.tools_ok = agent.history[-40:], agent.tools_ok  # memory only
    return {"ok": True, "text": res.text or "(empty reply)",
            "tools": [name for name, _ in res.tool_calls]}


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
    print(f"trine dashboard on {url} (this device only). Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.3, webbrowser.open, args=(url,)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        srv.server_close()
    return 0
