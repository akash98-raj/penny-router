import asyncio
import time

import pytest
from conftest import FakeBackend, call, say

from penny_router.backend import CallFailed
from penny_router.catalog import MODELS, Usage, find
from penny_router.chat import Chat
from penny_router.checks import parse_check
from penny_router.engine import Task
from penny_router.files import Files, ToolError
from penny_router.history import History
from penny_router.learn import Learner

run = asyncio.run


@pytest.fixture
def files(tmp_path):
    (tmp_path / "a.py").write_text("import os\nx = 1\n", encoding="utf-8")
    return Files(tmp_path)


PYTHON = {"type": "python", "tests": "assert f(2) == 4"}


@pytest.mark.parametrize(
    ("spec", "text", "ok"),
    [
        ({"type": "json"}, '```json\n{"a": 1}\n```', True),
        ({"type": "json"}, 'Here: {"a": 1}', False),
        ({"type": "json", "keys": ["a"]}, '{"b": 1}', False),
        ({"type": "json", "keys": ["a"], "count": 2}, '[{"a": 1}, {"a": 2}]', True),
        ({"type": "json", "keys": ["a"], "count": 2}, '[{"a": 1}, {"b": 2}]', False),
        ({"type": "json", "keys": ["a"], "count": 2}, '[{"a": 1}, 3]', False),
        ({"type": "json", "count": 3}, "[1, 2]", False),
        ({"type": "one_of", "texts": ["bug", "other"]}, " Bug\n", True),
        ({"type": "one_of", "texts": ["bug", "other"]}, "It is a bug", False),
        ({"type": "contains", "texts": ["X", "y"]}, "x and Y", True),
        ({"type": "contains", "texts": ["x", "z"]}, "x and y", False),
        ({"type": "cites"}, "see a.py:2: `x = 1`", True),
        ({"type": "cites"}, "see a.py:1: `x = 1`", False),
        ({"type": "cites"}, "see a.py:9", False),
        ({"type": "cites"}, "see b.py:1", False),
        ({"type": "cites"}, "see ../../secret.py:1", False),
        ({"type": "cites", "count": 2}, "see a.py:1", False),
        (PYTHON, "```python\ndef f(x):\n    return x * 2\n```", True),
        (PYTHON, "```python\ndef f(x):\n    return x\n```", False),
        (PYTHON, "```python\nimport sys\nsys.exit(0)\n```", False),
        (PYTHON, "def f(x): return x * 2", False),
    ],
)
def test_checks(files, spec, text, ok):
    problem = run(parse_check(spec, files, run_code=True).run(text))
    assert (problem is None) == ok, problem


@pytest.mark.parametrize(
    "spec",
    ["json", {}, {"type": "magic"}, {"type": "one_of"}, {"type": "contains", "texts": "x"},
     {"type": "json", "count": -1}, {"type": "json", "count": True}, {"type": "json", "keys": [1]},
     {"type": "python"}, {"type": "python", "tests": "pass"}],
)  # fmt: skip
def test_unusable_checks_are_refused(files, spec):
    with pytest.raises(ToolError):
        parse_check(spec, files, run_code=True)


def test_code_only_runs_when_allowed(files):
    with pytest.raises(ToolError):
        parse_check(PYTHON, files, run_code=False)


def test_code_does_not_see_the_api_key(files, monkeypatch):
    monkeypatch.setenv("PENNY_API_KEY", "secret")
    spec = {"type": "python", "tests": "import os\nassert 'PENNY_API_KEY' not in os.environ"}
    assert run(parse_check(spec, files, True).run("```python\npass\n```")) is None


def test_endless_code_is_stopped(files, monkeypatch):
    monkeypatch.setattr("penny_router.checks.CODE_SECONDS", 0.5)
    t0 = time.monotonic()
    problem = run(parse_check(PYTHON, files, True).run("```python\nwhile True: pass\n```"))
    assert "did not finish" in problem
    assert time.monotonic() - t0 < 5


def checked(engine, tier="light", **kw):
    spec = {"type": "one_of", "texts": ["yes"]}
    return Task("a", "p", tier, kind="classify", check=parse_check(spec, engine.files, False), **kw)


def by_tier(**answers):
    return FakeBackend(lambda m, r: say(answers.get(m.tier, "no")))


@pytest.mark.parametrize(
    ("answers", "route", "ok"),
    [
        ({"light": "yes"}, ["haiku"], True),
        ({"standard": "yes"}, ["haiku", "sonnet"], True),
        ({"strong": "yes"}, ["haiku", "sonnet", "opus"], True),
        ({"top": "yes"}, ["haiku", "sonnet", "opus"], False),  # never moves into the top tier
    ],
)
def test_failed_checks_move_up(make, answers, route, ok):
    fake = by_tier(**answers)
    engine = make(fake)
    r = run(engine.work(checked(engine), "auto"))
    assert ([m.alias for m in r.tried], r.ok) == (route, ok)
    assert r.cost == engine.ledger.spent
    assert sum(x.passed + x.failed for x in engine.learner.history.records()) == len(route)
    if len(route) > 1:
        assert "rejected: Return only one of: yes" in fake.sent[1][1].messages[0]["content"]


def test_all_mode_moves_up_from_the_model_that_failed(make):
    engine = make(by_tier(strong="yes"))
    engine.lanes._turn = [m.alias for m in MODELS].index("sonnet-4.6")
    r = run(engine.work(checked(engine), "all"))
    assert [m.alias for m in r.tried] == ["sonnet-4.6", "opus"]


def test_pinned_model_does_not_move_up(make):
    engine = make(by_tier())
    r = run(engine.work(checked(engine, model=find("haiku-4.5")), "auto"))
    assert ([m.alias for m in r.tried], r.outcome) == (["haiku-4.5"], "failed")


def test_unusable_answer_moves_up_without_a_check(make):
    fake = FakeBackend(lambda m, r: say("", "refusal") if m.tier == "light" else say("fine"))
    r = run(make(fake).work(Task("a", "p"), "auto"))
    assert (r.ok, r.outcome, r.model) == (True, "unchecked", "sonnet")


def test_first_answer_survives_when_money_runs_out(make):
    fake = FakeBackend(lambda m, r: say("no", usage=Usage(0, 5_000, 100)))
    engine = make(fake, cap="0.012")
    r = run(engine.work(checked(engine), "auto"))
    assert (r.ok, r.text, r.outcome) == (False, "no", "failed")
    assert "then: budget" in r.why
    assert r.cost == engine.ledger.spent


def test_outages_do_not_count_against_a_model(make):
    fake = FakeBackend(lambda m, r: CallFailed("busy", "busy", wait=0.001))
    engine = make(fake)
    assert not run(engine.work(checked(engine, model=find("haiku")), "auto")).ok
    assert engine.learner.history.records() == []


def test_redo_rejects_the_old_answer_and_starts_higher(make):
    first = {"tasks": [{"id": "a", "prompt": "p", "tier": "light", "kind": "find"}]}
    again = {"tasks": [{"id": "b", "prompt": "p", "tier": "light", "kind": "find", "redo": "a"}]}
    wrong = {"tasks": [{"id": "c", "prompt": "p", "tier": "light", "kind": "find", "redo": "z"}]}
    script = iter([call("delegate", first), call("delegate", again), call("delegate", wrong),
                   say("{{b}}")])  # fmt: skip
    engine = make(FakeBackend(lambda m, r: next(script) if m.alias == "opus" else say(m.alias)))
    chat = Chat(engine, find("opus"))
    assert run(chat.ask("go")) == "sonnet"
    assert chat.messages[6]["content"][0]["is_error"]
    got = {(r.model, r.rejected, r.unchecked) for r in engine.learner.history.records()}
    assert got == {("claude-haiku-5-5", 1, 0), ("claude-sonnet-5-6", 0, 1)}


def test_history_is_kept_and_holds_no_text(tmp_path, make):
    path = tmp_path / "deep" / "h.db"
    engine = make(by_tier(light="yes"))
    engine.learner = Learner(History(path))
    task = checked(engine)
    task.prompt = "VERY-PRIVATE"
    run(engine.work(task, "auto"))
    engine.learner.history.close()
    assert b"VERY-PRIVATE" not in path.read_bytes()
    again = History(path)
    assert [(r.kind, r.passed) for r in again.records()] == [("classify", 1)]
    again.close()
