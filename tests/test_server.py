import http.client
import json
import threading

import pytest

from conftest import TODAY, FakeLLM
from trine.config import Config
from trine.llm import LLMError
from trine.server import MAX_BODY, App, create_server


class Live:
    def __init__(self, app):
        self.app = app
        self.srv = create_server(app, 0)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def req(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Content-Type": "application/json", **(headers or {})}
        data = raw if raw is not None else (None if body is None else json.dumps(body))
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        txt = r.read().decode()
        c.close()
        try:
            return r.status, json.loads(txt)
        except ValueError:
            return r.status, txt

    def post(self, path, body, **kw):
        return self.req("POST", path, body, **kw)


def make(tmp_path, client=None):
    app = App(Config(api_key="sk-secret-key"), client, TODAY, tmp_path / "t.db")
    return app, Live(app)


@pytest.fixture
def live(tmp_path):
    app, lv = make(tmp_path)
    yield lv
    lv.srv.shutdown()
    lv.srv.server_close()


def test_page_and_dashboard_never_leak_key(live):
    st, html = live.req("GET", "/")
    assert st == 200 and "trine dashboard" in html
    st, d = live.req("GET", "/api/dashboard")
    assert st == 200 and d["today"] == str(TODAY) and d["model"]
    assert "sk-secret-key" not in json.dumps(d) and "api_key" not in json.dumps(d)
    assert "not medical or financial advice" in d["disclaimer"]


def test_log_text_area_guess_and_errors(live):
    st, r = live.post("/api/log", {"text": "sleep 7.5h"})
    assert st == 200
    assert (r["area"], r["kind"], r["value"], r["unit"]) == ("health", "sleep", 7.5, "h")
    st, r = live.post("/api/log", {"text": "spend 450 food"})
    assert r["area"] == "wealth" and r["category"] == "food" and r["value"] == 450
    st, r = live.post("/api/log", {"text": "python 45m", "date": "yesterday"})
    assert r["area"] == "skill" and r["day"] == "2026-12-11"
    st, r = live.post("/api/log", {"text": "banana 3x", "area": "skill"})
    assert st == 400 and "cannot read duration '3x'" in r["error"]
    st, r = live.post("/api/log", {"text": "sleep banana"})
    assert st == 400 and "cannot read duration 'banana'" in r["error"]
    st, r = live.post("/api/log", {"text": "sleep"})
    assert st == 400
    d = live.req("GET", "/api/dashboard")[1]
    assert len(d["entries"]) == 3
    assert d["series"]["sleep"][-1] == 7.5


def test_delete_and_goal(live):
    eid = live.post("/api/log", {"text": "python 30m"})[1]["id"]
    assert live.post("/api/delete", {"id": eid})[0] == 200
    assert live.post("/api/delete", {"id": eid})[0] == 404
    assert live.post("/api/delete", {"id": "1"})[0] == 400
    st, g = live.post("/api/goal", {"area": "wealth", "kind": "spend", "target": "3000"})
    assert st == 200 and g["direction"] == "at_most"
    live.post("/api/log", {"text": "spend 3500 food"})
    goals = live.req("GET", "/api/dashboard")[1]["goals"]
    assert goals[0]["on_track"] is False and goals[0]["actual"] == 3500
    assert live.post("/api/goal", {"area": "skill", "kind": "x", "target": "oops"})[0] == 400
    assert live.post("/api/goal/delete", {"id": g["id"]})[0] == 200
    assert live.req("GET", "/api/dashboard")[1]["goals"] == []


def test_import_reports_duplicates(live):
    csv_text = "date,sleep_hours,steps\n2026-12-10,7,9000\n2026-12-11,6,4000\n"
    st, r = live.post("/api/import",
                      {"kind": "fitness", "filename": "../x.csv", "content": csv_text})
    assert st == 200 and r["inserted"] == 4 and r["duplicates"] == 0
    r = live.post("/api/import", {"kind": "fitness", "content": csv_text})[1]
    assert r["inserted"] == 0 and r["duplicates"] == 4
    exp = "date,amount,category\n2026-12-10,99,food\nbad,1,x\n"
    st, r = live.post("/api/import", {"kind": "expenses", "content": exp})
    assert r["inserted"] == 1 and r["n_errors"] == 1
    assert live.post("/api/import", {"kind": "expenses", "content": "nope\n1"})[0] == 400
    assert live.post("/api/import", {"kind": "zip", "content": "x"})[0] == 400


def test_host_header_rejected(live):
    for path in ("/", "/api/dashboard"):
        assert live.req("GET", path, headers={"Host": "evil.example:80"})[0] == 403
    assert live.req("GET", "/api/dashboard", headers={"Host": f"localhost:{live.port}"})[0] == 200
    assert live.post("/api/log", {"text": "sleep 7h"}, headers={"Host": "evil.example"})[0] == 403


def test_post_must_be_json_same_origin_and_small(live):
    assert live.req("POST", "/api/log", raw="text=sleep+7h",
                    headers={"Content-Type": "application/x-www-form-urlencoded"})[0] == 415
    assert live.req("POST", "/api/log", raw="sleep",
                    headers={"Content-Type": "text/plain"})[0] == 415
    assert live.req("POST", "/api/log", raw="{nope")[0] == 400
    assert live.req("POST", "/api/log", raw="[1]")[0] == 400
    evil = {"Origin": "https://evil.example"}
    assert live.post("/api/log", {"text": "sleep 7h"}, headers=evil)[0] == 403
    ok = {"Origin": f"http://127.0.0.1:{live.port}"}
    assert live.post("/api/log", {"text": "sleep 7h"}, headers=ok)[0] == 200
    big = json.dumps({"kind": "fitness", "content": "x" * (MAX_BODY + 10)})
    try:
        st = live.req("POST", "/api/import", raw=big)[0]
    except (ConnectionError, http.client.HTTPException):
        st = 413  # server closed the socket after refusing the body
    assert st == 413
    assert live.req("GET", "/api/log")[0] == 404  # no GET on mutating endpoints


def test_hostile_note_is_returned_as_data(live):
    note = "<script>alert(1)</script>"
    live.post("/api/log", {"text": "python 5m", "note": note})
    d = live.req("GET", "/api/dashboard")[1]
    assert d["entries"][0]["note"] == note  # raw JSON; the page renders it via textContent
    html = live.req("GET", "/")[1]
    assert "innerHTML" not in html


def test_chat_with_fake_llm_and_memory_only_history(tmp_path):
    llm = FakeLLM([{"content": "Looks steady."}, {"content": "Second."}])
    app, lv = make(tmp_path, llm)
    try:
        lv.post("/api/log", {"text": "sleep 6h"})
        st, r = lv.post("/api/chat", {"message": "how am I?"})
        assert st == 200 and r["ok"] and r["text"] == "Looks steady."
        r = lv.post("/api/chat", {"message": "and now?"})[1]
        assert r["text"] == "Second."
        roles = [m["role"] for m in llm.calls[1]["messages"]]
        assert roles == ["system", "user", "assistant", "user"]  # history carried in memory
        assert lv.post("/api/chat", {"message": ""})[0] == 400
        assert lv.post("/api/chat", {"action": "reset"})[1]["ok"]
        assert app.history == []
        assert not any("history" in p.name for p in tmp_path.iterdir())
    finally:
        lv.srv.shutdown()
        lv.srv.server_close()


def test_chat_llm_error_shows_error_and_digest(tmp_path):
    class Boom:
        def chat(self, messages, tools=None):
            raise LLMError("the model ran out of tokens before finishing")

    app, lv = make(tmp_path, Boom())
    try:
        lv.post("/api/log", {"text": "python 20m"})
        st, r = lv.post("/api/chat", {"action": "checkin"})
        assert st == 200 and r["ok"] is False
        assert "ran out of tokens" in r["error"] and "skill/python" in r["digest"]
    finally:
        lv.srv.shutdown()
        lv.srv.server_close()


# ---- v0.2: chat-first UI, approvals, model picker, reminders, memory ------------------------
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from conftest import tool_call  # noqa: E402
from smtp_stub import StubSMTP  # noqa: E402
from trine.mcp import McpManager  # noqa: E402

FAKE_MCP = str(Path(__file__).with_name("fake_mcp_server.py"))


def stop(lv):
    lv.srv.shutdown()
    lv.srv.server_close()


def llm_with(*calls):
    return FakeLLM([{"content": "", "tool_calls": list(calls)}, {"content": "All done."}])


def test_page_is_minimal_white_and_self_contained(live):
    html = live.req("GET", "/")[1]
    assert "innerHTML" not in html and "fonts.googleapis" not in html
    for neon in ("#6FFF00", "#010828", "Anton", "backdrop-filter", "box-shadow"):
        assert neon not in html
    assert "--bg:#fff" in html and 'id="msgs"' in html and 'id="logform"' in html


def test_csp_has_no_external_hosts(live):
    c = http.client.HTTPConnection("127.0.0.1", live.port, timeout=5)
    c.request("GET", "/")
    csp = c.getresponse().getheader("Content-Security-Policy")
    assert "http" not in csp and "connect-src 'self'" in csp


def test_log_by_chat_needs_confirmation_then_writes_once(tmp_path):
    llm = llm_with(tool_call("log_entry", {"area": "health", "kind": "sleep", "value": "6h"}))
    app, lv = make(tmp_path, llm)
    try:
        st, r = lv.post("/api/chat", {"message": "I slept 6 hours"})
        assert st == 200 and r["done"] is False and r["pending"]["kind"] == "log_entry"
        assert r["pending"]["summary"] == "Log health/sleep 6 h on 2026-12-12"
        assert lv.req("GET", "/api/dashboard")[1]["total_entries"] == 0  # nothing written yet
        assert lv.post("/api/approve", {"turn": "bogus", "id": 1, "approve": True})[0] == 409
        assert lv.post("/api/approve", {"turn": r["turn"], "id": 99, "approve": True})[0] == 409
        st, r2 = lv.post("/api/approve", {"turn": r["turn"], "id": r["pending"]["id"],
                                          "approve": True})
        assert st == 200 and r2["done"] and r2["text"] == "All done."
        assert lv.req("GET", "/api/dashboard")[1]["total_entries"] == 1
        assert lv.post("/api/approve", {"turn": r["turn"], "id": r["pending"]["id"],
                                        "approve": True})[0] == 409  # single use
        audit = lv.req("GET", "/api/dashboard")[1]["audit"]
        assert audit[0]["kind"] == "log_entry" and audit[0]["outcome"] == "approved"
    finally:
        stop(lv)


def test_log_by_chat_discard_writes_nothing(tmp_path):
    llm = llm_with(tool_call("log_entry", {"area": "health", "kind": "sleep", "value": "6h"}))
    app, lv = make(tmp_path, llm)
    try:
        r = lv.post("/api/chat", {"message": "I slept 6 hours"})[1]
        r2 = lv.post("/api/approve", {"turn": r["turn"], "id": r["pending"]["id"],
                                      "approve": False})[1]
        assert r2["done"] and lv.req("GET", "/api/dashboard")[1]["total_entries"] == 0
        tool_msgs = [m for m in llm.calls[1]["messages"] if m["role"] == "tool"]
        assert "declined" in tool_msgs[0]["content"]
    finally:
        stop(lv)


def test_unanswered_confirmation_times_out_as_no(tmp_path):
    llm = llm_with(tool_call("log_entry", {"area": "health", "kind": "sleep", "value": "6h"}))
    app, lv = make(tmp_path, llm)
    app.approval_timeout = 0.3
    try:
        r = lv.post("/api/chat", {"message": "x"})[1]
        assert r["done"] is False
        import time
        time.sleep(0.8)
        assert lv.req("GET", "/api/dashboard")[1]["total_entries"] == 0
        assert lv.post("/api/approve", {"turn": r["turn"], "id": r["pending"]["id"],
                                        "approve": True})[0] == 409
        assert lv.post("/api/chat", {"message": "next"})[0] in (200, 409)  # lock was released
    finally:
        stop(lv)


def test_second_chat_while_waiting_is_refused(tmp_path):
    llm = llm_with(tool_call("log_entry", {"area": "health", "kind": "sleep", "value": "6h"}))
    app, lv = make(tmp_path, llm)
    try:
        lv.post("/api/chat", {"message": "x"})
        assert lv.post("/api/chat", {"message": "y"})[0] == 409
        lv.post("/api/chat", {"action": "reset"})  # cancels the pending confirmation
    finally:
        stop(lv)


def test_mcp_tool_deny_then_allow_through_the_ui(tmp_path):
    log = tmp_path / "calls.jsonl"
    mcp = McpManager({"fake": {"command": sys.executable, "args": [FAKE_MCP],
                               "env": {"FAKE_MCP_LOG": str(log)}}}, [])
    tc = tool_call("fake__echo", {"text": "hello"})
    llm = FakeLLM([{"content": "", "tool_calls": [tc]}, {"content": "denied ok"},
                   {"content": "", "tool_calls": [tc]}, {"content": "ran it"}])
    app = App(Config(), llm, TODAY, tmp_path / "t.db", mcp=mcp)
    lv = Live(app)
    try:
        d = lv.req("GET", "/api/dashboard")[1]
        assert d["mcp"][0]["running"] is False  # nothing started by loading the page
        r = lv.post("/api/chat", {"message": "use the tool"})[1]
        q = r["pending"]
        assert q["kind"] == "mcp" and q["server"] == "fake" and q["args"] == {"text": "hello"}
        r2 = lv.post("/api/approve", {"turn": r["turn"], "id": q["id"], "approve": False})[1]
        assert r2["done"] and not log.exists()
        r = lv.post("/api/chat", {"message": "again"})[1]
        r2 = lv.post("/api/approve", {"turn": r["turn"], "id": r["pending"]["id"],
                                      "approve": True})[1]
        assert r2["text"] == "ran it" and json.loads(log.read_text())["name"] == "echo"
        d = lv.req("GET", "/api/dashboard")[1]
        assert d["mcp"][0]["running"] and len(d["mcp"][0]["tools"]) == 3
        assert [a["outcome"] for a in d["audit"] if a["kind"] == "mcp"] == ["approved", "declined"]
    finally:
        stop(lv)
        mcp.close()


def test_model_picker_switches_without_leaking_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-super-secret")
    app, lv = make(tmp_path)
    try:
        d = lv.req("GET", "/api/dashboard")[1]
        names = [p["name"] for p in d["providers"]]
        assert "groq" in names and "ollama" in names and d["current"]["provider"] == "default"
        assert "gsk-super-secret" not in json.dumps(d) and "sk-secret-key" not in json.dumps(d)
        assert lv.post("/api/model", {"provider": "groq", "model": "llama-x"})[0] == 200
        d = lv.req("GET", "/api/dashboard")[1]
        assert d["current"] == {"provider": "groq", "model": "llama-x", "local": False}
        assert d["hosted_warning"] is True
        assert lv.post("/api/model", {"provider": "nope", "model": "m"})[0] == 400
        assert lv.post("/api/model", {"provider": "groq", "model": "x\ny"})[0] == 400
        assert lv.post("/api/model", {"provider": "ollama", "model": "gemma3:4b"})[0] == 200
        assert lv.req("GET", "/api/dashboard")[1]["hosted_warning"] is False
        assert lv.req("GET", "/api/models?provider=nope")[0] == 400
    finally:
        stop(lv)


def test_models_endpoint_lists_ollama_tags(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            tags = {"models": [{"name": "gemma3:4b"}, {"name": "qwen3.5:4b"}]}
            data = json.dumps(tags).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    fake = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{fake.server_address[1]}/v1"
    cfg = Config(providers={"ollama": {"base_url": url}})
    app = App(cfg, None, TODAY, tmp_path / "t.db")
    lv = Live(app)
    try:
        r = lv.req("GET", "/api/models?provider=ollama")[1]
        assert r["models"] == ["gemma3:4b", "qwen3.5:4b"] and r["error"] == ""
    finally:
        stop(lv)
        fake.shutdown()
        fake.server_close()


def test_reminders_memory_and_today_card(live):
    from trine.config import Config as _C  # noqa: F401
    d = live.req("GET", "/api/dashboard")[1]
    assert d["today_card"]["logged"] == [] and d["reminders"] == {"due": [], "upcoming": []}
    live.post("/api/log", {"text": "sleep 5h"})
    assert "health/sleep 5" in live.req("GET", "/api/dashboard")[1]["today_card"]["logged"][0]
    # state set up directly, then driven through the endpoints
    import sqlite3
    con = sqlite3.connect(live_db(live))
    con.execute("INSERT INTO reminders(text,due_at,state,created_at) VALUES('call mom',"
                "'2026-12-12 08:00','fired','x'),('later','2026-12-20 08:00','pending','x')")
    con.execute("INSERT INTO memory(text,created_at) VALUES('doctor is Dr. Rao','2026-12-01')")
    con.commit()
    con.close()
    d = live.req("GET", "/api/dashboard")[1]
    assert [r["text"] for r in d["reminders"]["due"]] == ["call mom"]
    assert d["memory"][0]["text"] == "doctor is Dr. Rao"
    due = d["reminders"]["due"][0]["id"]
    assert live.post("/api/reminder/snooze", {"id": due, "minutes": 30})[0] == 200
    d = live.req("GET", "/api/dashboard")[1]
    assert d["reminders"]["due"] == [] and d["reminders"]["upcoming"][0]["due_at"] == \
        "2026-12-12 09:30"
    assert live.post("/api/reminder/done", {"id": due})[0] == 200
    assert live.post("/api/reminder/delete", {"id": 9999})[0] == 404
    assert live.post("/api/reminder/snooze", {"id": "1"})[0] == 400
    assert live.post("/api/memory/delete", {"id": d["memory"][0]["id"]})[0] == 200
    assert live.post("/api/memory/delete", {"id": 5555})[0] == 404


def live_db(lv):
    return str(lv.app.database)


def test_email_through_the_ui_needs_send_press(tmp_path):
    stub = StubSMTP()
    mail = {"to": "rao@clinic.example", "subject": "Tuesday", "body": "See you at 5pm."}
    llm = llm_with(tool_call("draft_email", mail))
    cfg = Config(smtp={"host": "127.0.0.1", "port": stub.port, "security": "none",
                       "from": "me@example.org"})
    app = App(cfg, llm, TODAY, tmp_path / "t.db")
    lv = Live(app)
    try:
        assert lv.req("GET", "/api/dashboard")[1]["email"]["enabled"] is True
        r = lv.post("/api/chat", {"message": "email rao@clinic.example about Tuesday"})[1]
        assert r["pending"]["kind"] == "email" and r["pending"]["args"] == mail
        assert stub.messages == []  # a draft alone sends nothing
        r2 = lv.post("/api/approve", {"turn": r["turn"], "id": r["pending"]["id"],
                                      "approve": True})[1]
        assert r2["done"] and len(stub.messages) == 1
        d = lv.req("GET", "/api/dashboard")[1]
        assert d["email"]["sent"][0]["status"] == "sent"
        assert "hunter2" not in json.dumps(d)
    finally:
        stop(lv)
        stub.stop()
