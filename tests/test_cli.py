import json

import pytest

from conftest import FakeLLM
from trine.cli import main
from trine.llm import LLMError


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("TRINE_HOME", str(tmp_path))
    for v in ("TRINE_BASE_URL", "TRINE_MODEL", "TRINE_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    return tmp_path


def run(*argv, client=None):
    return main(["--today", "2026-12-12", *argv], client=client)


def test_log_and_show(capsys):
    assert run("log", "health", "sleep", "7.5h") == 0
    assert run("log", "wealth", "spend", "450", "food", "--date", "yesterday") == 0
    assert run("log", "skill", "python", "1h30m") == 0
    capsys.readouterr()
    run("show")
    out = capsys.readouterr().out
    assert "health/sleep 7.5 h" in out and "wealth/spend/food 450" in out
    assert "skill/python 90 min" in out and "2026-12-11" in out


def test_first_run_disclaimer_once(capsys):
    run("log", "skill", "python", "10m")
    first = capsys.readouterr().err
    run("log", "skill", "python", "10m")
    second = capsys.readouterr().err
    assert "not medical or financial advice" in first and "not medical" not in second


def test_bad_input_exit_2(capsys):
    assert run("log", "health", "sleep", "lots") == 2
    assert run("log", "health", "sleep", "7h", "food") == 2
    assert "error:" in capsys.readouterr().err


def test_goal_flow(capsys):
    assert run("goal", "add", "skill", "python", "5h", "--period", "week") == 0
    assert run("goal", "add", "wealth", "spend", "3000", "--period", "month") == 0
    run("log", "skill", "python", "2h")
    capsys.readouterr()
    run("goal", "list")
    out = capsys.readouterr().out
    assert "120 min this week (goal at least 300 min) - off track" in out
    assert "at most" in out
    assert run("goal", "rm", "1") == 0 and run("goal", "rm", "1") == 1


def test_import_cli(tmp_path, capsys):
    f = tmp_path / "e.csv"
    f.write_text("date,amount,category\n2026-12-01,100,food\n")
    assert run("import", "expenses", str(f)) == 0
    assert "imported 1 rows" in capsys.readouterr().out


def test_offline_commands(capsys):
    run("log", "skill", "python", "30m")
    capsys.readouterr()
    assert run("checkin", "--offline") == 0
    assert "skill/python" in capsys.readouterr().out
    assert run("status") == 0 and run("patterns") == 0


def test_checkin_with_fake_llm(capsys):
    run("log", "skill", "python", "30m")
    capsys.readouterr()
    llm = FakeLLM([{"content": "Nice start. Next step: 10 more minutes tomorrow."}])
    assert run("checkin", client=llm) == 0
    assert "Nice start" in capsys.readouterr().out


def test_llm_down_falls_back_to_digest(capsys):
    class Down:
        def chat(self, m, t=None):
            raise LLMError("cannot reach http://x")

    run("log", "skill", "python", "30m")
    capsys.readouterr()
    assert run("review", client=Down()) == 3
    cap = capsys.readouterr()
    assert "LLM unavailable" in cap.err and "skill/python" in cap.out


def test_chat_one_shot(capsys):
    assert run("chat", "hello", client=FakeLLM([{"content": "hi there"}])) == 0
    assert "hi there" in capsys.readouterr().out


def test_config_masks_key(capsys, monkeypatch, home):
    monkeypatch.setenv("TRINE_API_KEY", "sk-supersecret123")
    monkeypatch.setenv("TRINE_MODEL", "qwen2.5:7b")
    run("config")
    out = capsys.readouterr().out
    assert "supersecret" not in out and "qwen2.5:7b" in out and "sk***" in out


def test_config_file_and_env_precedence(monkeypatch, home):
    from trine.config import load_config

    (home / "config.json").write_text(json.dumps({"model": "from-file", "timeout": 5}))
    assert load_config().model == "from-file" and load_config().timeout == 5.0
    monkeypatch.setenv("TRINE_MODEL", "from-env")
    assert load_config().model == "from-env"


def test_no_secret_in_db_or_errors(home, capsys, monkeypatch):
    monkeypatch.setenv("TRINE_API_KEY", "sk-topsecretvalue")
    run("log", "skill", "python", "10m")
    assert b"topsecretvalue" not in (home / "trine.db").read_bytes()
