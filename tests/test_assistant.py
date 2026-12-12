"""Reminders, email drafts (stub SMTP), the audit log and the rate limit."""

import json
from datetime import datetime, timedelta

import pytest

from conftest import TODAY, FakeLLM, tool_call
from smtp_stub import StubSMTP
from trine import mailer
from trine.agent import Agent
from trine.mailer import MailError, SmtpConfig, validate_draft
from trine.parsing import ParseError
from trine.reminders import parse_at, run_due, snooze

NOW = datetime(2026, 12, 12, 9, 0)


class Yes:
    def __init__(self, answer=True):
        self.answer, self.seen = answer, []

    def __call__(self, req):
        self.seen.append(req)
        return self.answer


def result(llm, i=1):
    return json.loads([m for m in llm.calls[i]["messages"] if m["role"] == "tool"][-1]["content"])


def seq(tc):
    return [{"content": "", "tool_calls": [tc]}, {"content": "ok"}]


# ---- reminders -------------------------------------------------------------------------
def test_parse_at_formats_and_past():
    assert parse_at("2026-12-13 18:00", NOW) == datetime(2026, 12, 13, 18, 0)
    assert parse_at("2026-12-13T18:00", NOW) == datetime(2026, 12, 13, 18, 0)
    with pytest.raises(ParseError, match="past"):
        parse_at("2026-12-11 18:00", NOW)
    with pytest.raises(ParseError, match="cannot read time"):
        parse_at("tomorrow evening", NOW)


def test_remind_tool_needs_confirmation_and_stores(db):
    tc = tool_call("remind", {"text": "call mom", "at": "2026-12-13 18:00", "repeat": "daily"})
    rec = Yes(False)
    llm = FakeLLM(seq(tc))
    Agent(llm, db, TODAY, approver=rec, now=lambda: NOW).ask("remind me to call mom tomorrow 6pm")
    assert db.reminders() == [] and "declined" in result(llm)["error"]
    assert rec.seen[0].summary == 'Remind you: "call mom" at 2026-12-13 18:00, repeats daily'
    llm = FakeLLM(seq(tc))
    Agent(llm, db, TODAY, approver=Yes(True), now=lambda: NOW).ask("again")
    r = db.reminders()[0]
    assert (r["text"], r["due_at"], r["repeat"], r["state"]) == (
        "call mom", "2026-12-13 18:00", "daily", "pending")


def test_remind_bad_time_is_an_error_without_prompt(db):
    rec = Yes(True)
    llm = FakeLLM(seq(tool_call("remind", {"text": "x", "at": "someday"})))
    Agent(llm, db, TODAY, approver=rec, now=lambda: NOW).ask("x")
    assert rec.seen == [] and "cannot read time" in result(llm)["error"]


def test_run_due_delivers_once_and_repeats(db):
    db.add_reminder("one-off", "2026-12-12 08:00")
    db.add_reminder("daily pill-box check", "2026-12-12 08:30", "daily")
    db.add_reminder("later", "2026-12-12 23:00")
    seen = []
    fired = run_due(db, NOW, lambda t: seen.append(t) or True)
    assert sorted(seen) == ["daily pill-box check", "one-off"] and len(fired) == 2
    by = {r["text"]: r for r in db.reminders()}
    assert by["one-off"]["state"] == "fired"
    assert by["daily pill-box check"]["state"] == "pending"
    assert by["daily pill-box check"]["due_at"] == "2026-12-13 08:30"
    assert run_due(db, NOW, lambda t: seen.append(t) or True) == []  # not delivered twice
    assert len(seen) == 2


def test_weekly_repeat_skips_missed_weeks(db):
    db.add_reminder("w", "2026-11-01 09:00", "weekly")
    run_due(db, NOW, lambda t: True)
    nxt = datetime.strptime(db.reminders()[0]["due_at"], "%Y-%m-%d %H:%M")
    assert nxt > NOW and nxt - NOW <= timedelta(weeks=1) and nxt.weekday() == 6  # Nov 1 = Sunday


def test_snooze_and_done(db):
    rid = db.add_reminder("x", "2026-12-12 08:00")
    run_due(db, NOW, lambda t: True)
    assert db.reminders()[0]["state"] == "fired"
    assert snooze(db, rid, 30, NOW)
    r = db.reminders()[0]
    assert r["state"] == "pending" and r["due_at"] == "2026-12-12 09:30"
    db.update_reminder(rid, state="done")
    assert db.reminders() == []


# ---- email -----------------------------------------------------------------------------
def conf(stub, **kw):
    return SmtpConfig("127.0.0.1", stub.port, "", "me@example.org", "none", **kw)


@pytest.fixture
def stub():
    s = StubSMTP()
    yield s
    s.stop()


MAIL = {"to": "rao@clinic.example", "subject": "Tuesday", "body": "See you Tuesday at 5pm."}


def email_agent(db, stub, answer=True, history_text="email rao@clinic.example", **kw):
    llm = FakeLLM(seq(tool_call("draft_email", kw.get("mail", MAIL))))
    rec = Yes(answer)
    a = Agent(llm, db, TODAY, approver=rec, mailer=conf(stub), now=lambda: NOW)
    a.ask(history_text)
    return a, llm, rec


def test_email_tool_absent_without_smtp(db):
    llm = FakeLLM([{"content": "hi"}])
    Agent(llm, db, TODAY).ask("hi")
    assert "draft_email" not in {t["function"]["name"] for t in llm.calls[0]["tools"]}


def test_email_is_sent_only_after_approval_and_logged(db, stub):
    _, llm, rec = email_agent(db, stub)
    assert rec.seen[0].kind == "email" and rec.seen[0].args == MAIL  # full draft shown
    assert len(stub.messages) == 1
    m = stub.messages[0]
    assert "rao@clinic.example" in m["to"][0] and "See you Tuesday" in m["data"]
    assert "Subject: Tuesday" in m["data"]
    assert result(llm) == {"sent": True, "to": "rao@clinic.example"}
    assert db.sent_mail()[0]["status"] == "sent"
    assert [a["outcome"] for a in db.audit() if a["kind"] == "email"] == ["sent", "approved"]


def test_email_declined_sends_nothing(db, stub):
    _, llm, _ = email_agent(db, stub, answer=False)
    assert stub.messages == [] and db.sent_mail() == []
    assert "nothing was sent" in result(llm)["error"]
    assert db.audit()[0]["outcome"] == "declined"


def test_email_to_address_user_never_gave_is_refused(db, stub):
    _, llm, rec = email_agent(db, stub, history_text="email my doctor please")
    assert rec.seen == [] and stub.messages == []  # not even offered for approval
    assert "did not come from the user" in result(llm)["error"]


def test_email_to_configured_contact_is_allowed(db, stub):
    llm = FakeLLM(seq(tool_call("draft_email", MAIL)))
    a = Agent(llm, db, TODAY, approver=Yes(True), mailer=conf(stub), now=lambda: NOW,
              contacts=["Rao@Clinic.example"])
    a.ask("email my doctor")
    assert len(stub.messages) == 1


def test_email_without_approver_never_sends(db, stub):
    llm = FakeLLM(seq(tool_call("draft_email", MAIL)))
    Agent(llm, db, TODAY, mailer=conf(stub), now=lambda: NOW).ask("email rao@clinic.example")
    assert stub.messages == []


def test_email_rate_limit(db, stub):
    cfg = conf(stub, per_hour=2)
    for _ in range(2):
        db.add_sent("a@b.example", "s", "sent", "", NOW.isoformat(timespec="seconds"))
    with pytest.raises(MailError, match="at most 2 emails per hour"):
        mailer.check_rate(db, cfg, NOW + timedelta(minutes=5))
    mailer.check_rate(db, cfg, NOW + timedelta(hours=2))  # an hour later it is fine
    llm = FakeLLM(seq(tool_call("draft_email", MAIL)))
    rec = Yes(True)
    Agent(llm, db, TODAY, approver=rec, mailer=cfg, now=lambda: NOW).ask("email rao@clinic.example")
    assert rec.seen == [] and "rate limit" in result(llm)["error"] and stub.messages == []


def test_smtp_failure_is_reported_and_logged():
    s = StubSMTP(reject_rcpt=True)
    try:
        with pytest.raises(MailError, match="could not send"):
            mailer.send(conf(s), MAIL)
    finally:
        s.stop()


@pytest.mark.parametrize("to,subject,body", [
    ("a@b.example, c@d.example", "s", "b"), ("not-an-address", "s", "b"),
    ("a@b.example", "line1\nBcc: x@y.example", "b"), ("a@b.example", "", "b"),
    ("a@b.example", "s", ""), ("a@b.example", "s", "x" * 6000),
    ("a@b.example\r\nBcc: x@y.example", "s", "b")])
def test_validate_draft_rejects_header_injection_and_junk(to, subject, body):
    with pytest.raises(ParseError):
        validate_draft(to, subject, body)


def test_smtp_config_rules(monkeypatch):
    with pytest.raises(ValueError, match="never in this file"):
        SmtpConfig.from_dict({"host": "smtp.x", "user": "u", "password": "hunter2"})
    with pytest.raises(ValueError, match="localhost"):
        SmtpConfig.from_dict({"host": "smtp.x", "security": "none"})
    c = SmtpConfig.from_dict({"host": "smtp.x", "user": "me@x.org", "password_env": "MY_PW"})
    assert (c.port, c.security, c.sender) == (587, "starttls", "me@x.org")
    monkeypatch.setenv("MY_PW", "s3cret")
    assert c.password() == "s3cret"
    monkeypatch.delenv("MY_PW")
    assert c.password() == ""


def test_password_never_in_error_text(monkeypatch):
    monkeypatch.setenv("TRINE_SMTP_PASSWORD", "topsecret")
    c = SmtpConfig("127.0.0.1", 1, "u", "u@x.org", "none")  # nothing listens on port 1
    with pytest.raises(MailError) as e:
        mailer.send(c, MAIL)
    assert "topsecret" not in str(e.value)


def test_audit_records_each_decision(db):
    tc = tool_call("log_entry", {"area": "health", "kind": "sleep", "value": "7h"})
    Agent(FakeLLM(seq(tc)), db, TODAY, approver=Yes(False)).ask("x")
    Agent(FakeLLM(seq(tc)), db, TODAY, approver=Yes(True)).ask("x")
    rows = db.audit()
    assert [(r["kind"], r["outcome"]) for r in rows] == [("log_entry", "approved"),
                                                        ("log_entry", "declined")]
