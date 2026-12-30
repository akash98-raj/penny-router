"""One task over many files, and answers accepted only if two attempts agree."""

import asyncio
import json

import pytest
from conftest import FakeBackend, call, say

from penny_router.catalog import find
from penny_router.chat import Chat, Inserter
from penny_router.checks import same_form
from penny_router.engine import WORKER_SYSTEM, Task
from penny_router.history import Row

run = asyncio.run


def group(**extra):
    task = {
        "id": "g",
        "prompt": "Label it.",
        "tier": "light",
        "kind": "classify",
        "each": "in/*.txt",
    }
    return call("delegate", {"tasks": [{**task, **extra}]})


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "in").mkdir()
    for i in range(3):
        (tmp_path / "in" / f"{i}.txt").write_text(f"text {i}", encoding="utf-8")
    (tmp_path / "in" / "note.md").write_text("no", encoding="utf-8")
    (tmp_path / "other.txt").write_text("no", encoding="utf-8")


def chat_with(make, script, worker):
    steps = iter(script)
    fake = FakeBackend(lambda m, r: worker(m, r) if r.system == WORKER_SYSTEM else next(steps))
    return fake, Chat(make(fake), find("opus"))


def test_each_runs_once_per_matching_file_and_inserts_one_object(make, folder):
    def worker(m, r):
        prompt = r.messages[0]["content"]
        return say('{"n": ' + str(next(i for i in range(3) if f"text {i}" in prompt)) + "}")

    _, chat = chat_with(make, [group(), say("Done:\n{{g}}\nand {{g:in/1.txt}}")], worker)
    text = run(chat.ask("go"))
    body = text.split("```json\n")[1].split("```")[0]
    assert json.loads(body) == {f"in/{i}.txt": {"n": i} for i in range(3)}
    assert text.endswith('and {"n": 1}')
    (report,) = json.loads(chat.messages[2]["content"][0]["content"])
    assert report["answers"] == json.loads(body)


def test_a_failed_file_is_reported_and_left_out(make, folder):
    def worker(m, r):
        return say("", "refusal") if "text 1" in r.messages[0]["content"] else say("ok")

    _, chat = chat_with(make, [group(), say("{{g}}")], worker)
    text = run(chat.ask("go"))
    assert "in/0.txt" in text
    assert "in/1.txt" not in text
    report = json.loads(chat.messages[2]["content"][0]["content"])
    assert [r["id"] for r in report if not r.get("ok", True)] == ["g:in/1.txt"]


def test_a_single_file_can_be_redone_in_place(make, folder):
    again = {"id": "g:in/1.txt", "prompt": "Again.", "tier": "light", "kind": "classify",
             "files": ["in/1.txt"], "redo": "g:in/1.txt"}  # fmt: skip
    script = [group(), call("delegate", {"tasks": [again]}), say("{{g}}")]
    _, chat = chat_with(make, script, lambda m, r: say(m.alias))
    body = run(chat.ask("go")).split("```json\n")[1].split("```")[0]
    assert json.loads(body) == {"in/0.txt": "haiku", "in/1.txt": "sonnet", "in/2.txt": "haiku"}


@pytest.mark.parametrize("each", ["none/*.txt", 3, "../*"])
def test_a_pattern_without_files_is_an_error(make, folder, each):
    fake, chat = chat_with(make, [group(each=each), say("ok")], lambda m, r: say("x"))
    run(chat.ask("go"))
    assert chat.messages[2]["content"][0]["is_error"]
    assert len(fake.sent) == 2


def answers(**by_model):
    """Each model gives its listed answers in turn."""
    left = {k: iter(v) for k, v in by_model.items()}
    return FakeBackend(lambda m, r: say(next(left[m.alias])))


@pytest.mark.parametrize(
    ("replies", "ok", "text", "route"),
    [
        ({"haiku": ['{"a": 1, "b": "X"}', '```json\n{"b": "x", "a": 1.0}\n```']}, True, None,
         ["haiku"]),
        ({"haiku": ["7", "8"], "sonnet": ["8"]}, True, "8", ["haiku", "sonnet"]),
        ({"haiku": ["7", "8"], "sonnet": ["9"], "opus": ["9"]}, True, "9",
         ["haiku", "sonnet", "opus"]),
        ({"haiku": ["7", "8"], "sonnet": ["9"], "opus": ["10", "8"]}, True, "8",
         ["haiku", "sonnet", "opus", "opus"]),
        ({"haiku": ["7", "8"], "sonnet": ["9"], "opus": ["10", "11"]}, False, "11",
         ["haiku", "sonnet", "opus", "opus"]),
    ],
)  # fmt: skip
@pytest.mark.parametrize("mode", ["auto", "learn"])
def test_twice(make, replies, ok, text, route, mode):
    fake = answers(**replies)
    engine = make(fake)
    r = run(engine.work(Task("a", "p", twice=True), mode))
    assert (r.ok, [m.alias for m in r.tried]) == (ok, route)
    assert text is None or r.text == text
    assert r.cost == engine.ledger.spent
    assert all("rejected" not in q.messages[0]["content"] for _, q in fake.sent)
    rows = engine.learner.history.rows()
    assert [x.outcome for x in rows] == ["failed"] * (len(route) - 1) + [
        "passed" if ok else "failed"
    ]
    assert sum(x.cost for x in rows) == pytest.approx(float(r.cost))


def test_same_form():
    assert same_form(" **Bug**. ") == same_form("bug")
    assert same_form("[1, 2]") != same_form("[2, 1]")
    assert same_form('{"a": "1"}') != same_form('{"a": 1}')
    assert same_form("10") != same_form("1")


@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
def test_code_inserted_into_a_code_block_is_not_fenced_twice(size):
    """Seen live: the coordinator wrote its own fence around {{id}}."""
    ins = Inserter({"f": "```python\nx = 1\n```", "t": "plain"})
    text = "A\n```python\n{{f}}\n```\nB\n{{f}}\nC `{{t}}`\n```\n{{t}}\n```\n{{f}}"
    out = "".join(ins.feed(text[i : i + size]) for i in range(0, len(text), size)) + ins.flush()
    fenced = "```python\nx = 1\n```"
    assert out == f"A\n{fenced}\nB\n{fenced}\nC `plain`\n```\nplain\n```\n{fenced}"


@pytest.mark.parametrize(("third", "ok"), [("8", True), ("9", False)])
def test_a_pinned_model_settles_its_own_dispute_with_a_third_attempt(make, third, ok):
    task = Task("a", "p", model=find("sonnet"), twice=True)
    r = run(make(answers(sonnet=["7", "8", third])).work(task, "learn"))
    assert (r.ok, [m.alias for m in r.tried]) == (ok, ["sonnet", "sonnet"])


def test_twice_reaches_the_workers(make, folder):
    fake, chat = chat_with(make, [group(twice=True), say("ok")], lambda m, r: say("same"))
    run(chat.ask("go"))
    assert sum(r.system == WORKER_SYSTEM for _, r in fake.sent) == 6


def test_too_many_files_are_refused_before_anything_is_spent(make, tmp_path):
    (tmp_path / "in").mkdir()
    for i in range(301):
        (tmp_path / "in" / f"{i}.txt").write_text("x", encoding="utf-8")
    fake, chat = chat_with(make, [group(), say("ok")], lambda m, r: say("x"))
    run(chat.ask("go"))
    assert "at most 300" in chat.messages[2]["content"][0]["content"]
    assert len(fake.sent) == 2


@pytest.mark.parametrize("solo", [False, True])
def test_the_coordinator_is_told_the_track_record_once(make, solo):
    fake = FakeBackend(lambda m, r: say("ok"))
    engine = make(fake)
    row = Row("find", find("haiku").id, "twice", "passed", 0.001, 1, 0, "first")
    for _ in range(8):
        engine.learner.record(row)
    chat = Chat(engine, find("opus"), solo=solo)
    run(chat.ask("one"))
    run(chat.ask("two"))
    told = ["Track record" in str(m["content"]) for m in chat.messages if m["role"] == "user"]
    assert told == [not solo, False]
