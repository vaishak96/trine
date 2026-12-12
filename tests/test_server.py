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
