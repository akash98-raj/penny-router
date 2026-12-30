import asyncio
import json
from decimal import Decimal as D

import pytest
from conftest import FakeBackend, call, say

from penny_router.backend import CallFailed, Reply
from penny_router.budget import BudgetExceeded
from penny_router.catalog import Usage, find
from penny_router.changes import Changes
from penny_router.chat import Chat, Inserter
from penny_router.probe import CASES, probe

run = asyncio.run
TASKS = {"tasks": [{"id": f"t{i}", "prompt": "p", "tier": "light"} for i in range(3)]}


def coordinator(*replies):
    """Opus gives these replies in order; workers always answer 'found'."""
    it = iter(replies)
    return FakeBackend(lambda m, r: next(it) if m.alias == "opus" else say("found"))


def test_direct_answer_uses_no_worker(make):
    fake = coordinator(say("4"))
    assert run(Chat(make(fake), find("opus")).ask("2+2")) == "4"
    assert len(fake.sent) == 1


def test_delegates_and_reads_results(make):
    fake = coordinator(call("delegate", TASKS), say("done"))
    chat = Chat(make(fake), find("opus"))
    assert run(chat.ask("go")) == "done"
    result = chat.messages[2]["content"][0]
    assert not result["is_error"]
    assert [r["answer"] for r in json.loads(result["content"])] == ["found"] * 3
    assert [m.alias for m, _ in fake.sent].count("haiku") == 3


def test_every_tool_call_gets_an_answer(make):
    both = Reply(
        [*call("delegate", TASKS, id="a").content, *call("list_files", {}, id="b").content],
        "tool_use",
        Usage(1, 1),
    )
    chat = Chat(make(coordinator(both, say("done"))), find("opus"))
    run(chat.ask("go"))
    assert [r["tool_use_id"] for r in chat.messages[2]["content"]] == ["a", "b"]


@pytest.mark.parametrize(
    "tasks",
    [None, [], [{"id": "a"}], [{"id": "a", "prompt": "p", "tier": "huge"}], ["x"],
     [{"id": "a", "prompt": "p", "tier": "light"}] * 2,
     [{"id": "a", "prompt": "p", "tier": "light", "model": "gpt"}],
     [{"id": "a", "prompt": "p", "tier": "light", "files": "x"}]],
)  # fmt: skip
def test_invalid_delegation_is_reported_back(make, tasks):
    chat = Chat(make(coordinator(call("delegate", {"tasks": tasks}), say("ok"))), find("opus"))
    assert run(chat.ask("go")) == "ok"
    assert chat.messages[2]["content"][0]["is_error"]


def test_cut_off_tool_call_is_not_run(make):
    fake = coordinator(call("delegate", TASKS, stop="max_tokens"), say("ok"))
    run(Chat(make(fake), find("opus")).ask("go"))
    assert {m.alias for m, _ in fake.sent} == {"opus"}


def test_solo_never_delegates(make):
    fake = coordinator(call("delegate", TASKS), say("ok"))
    run(Chat(make(fake), find("opus"), solo=True).ask("go"))
    assert {m.alias for m, _ in fake.sent} == {"opus"}
    assert "delegate" not in [t["name"] for t in fake.sent[0][1].tools]


def test_failed_turn_leaves_history_unchanged(make):
    chat = Chat(make(coordinator(say("hi"), CallFailed("no", "fatal"))), find("opus"))
    run(chat.ask("one"))
    before = list(chat.messages)
    with pytest.raises(CallFailed):
        run(chat.ask("two"))
    assert chat.messages == before


def test_money_is_kept_for_the_final_answer(make):
    """Workers may use up their share, but the coordinator can still finish."""
    many = {"tasks": [{"id": str(i), "prompt": "p", "tier": "strong"} for i in range(30)]}
    it = iter([call("delegate", many), say("done")])

    def answer(m, r):
        if "coordinator" in r.system.split(".")[0] and r.system.startswith("You are the"):
            return next(it)
        return say("x", usage=Usage(0, r.max_tokens, 155))

    engine = make(FakeBackend(answer), cap="1")
    assert run(Chat(engine, find("opus")).ask("go")) == "done"
    assert D("0.5") < engine.ledger.spent <= 1


@pytest.mark.parametrize("cap", ["0.05", "0.1", "0.15", "0.3", "0.6"])
@pytest.mark.parametrize("workers", [True, False])
def test_reading_too_much_still_ends_in_an_answer(make, cap, workers):
    """The coordinator keeps asking for more until told to finish; all results are long."""

    def answer(m, r):
        size = len(json.dumps(r.messages)) // 3
        if m.alias != "opus":
            return say("x" * 30_000, usage=Usage(0, 2_000, size))
        if r.final:
            return say("best effort", usage=Usage(0, 500, size))
        step = call("delegate", TASKS) if workers else call("read_file", {"path": "big.txt"})
        return Reply(step.content, "tool_use", Usage(0, min(2_500, r.max_tokens), size))

    engine = make(FakeBackend(answer, tokens=0), cap=cap)
    (engine.files.root / "big.txt").write_text("word " * 20_000, encoding="utf-8")
    assert run(Chat(engine, find("opus")).ask("go")) == "best effort"
    assert engine.ledger.spent <= D(cap)


def test_notices_are_shown_once(make):
    shown = []
    chat = Chat(make(coordinator(say("[1, 2]", "max_tokens"))), find("opus"), on_text=shown.append)
    assert run(chat.ask("go")) == "[1, 2]\n[cut off: the output limit]"
    assert "".join(shown).strip() == "[cut off: the output limit]"  # the fake does not stream


def test_shared_instructions_reach_every_worker(make):
    fake = coordinator(call("delegate", {**TASKS, "shared": "Be brief."}), say("ok"))
    run(Chat(make(fake), find("opus")).ask("go"))
    prompts = [r.messages[0]["content"] for m, r in fake.sent if m.alias == "haiku"]
    assert prompts == ["Be brief.\n\np"] * 3


def test_worker_answers_are_inserted(make):
    fake = coordinator(call("delegate", TASKS), say("A:\n{{t0}}\n{{ t1 }}\n{{nope}}"))
    assert run(Chat(make(fake), find("opus")).ask("go")) == "A:\nfound\nfound\n{{nope}}"


@pytest.mark.parametrize("size", [1, 2, 3, 5, 100])
def test_insertion_works_however_the_text_is_split(size):
    text = "a {b} {{id}}{{id}} {{x}} f({{'k': 1}}) {{" + "long" * 40 + " {"
    ins = Inserter({"id": "ANSWER"})
    out = "".join(ins.feed(text[i : i + size]) for i in range(0, len(text), size)) + ins.flush()
    assert out == text.replace("{{id}}", "ANSWER")


def test_unfinished_marker_at_the_end_is_kept(make):
    assert run(Chat(make(coordinator(say("if (x) {"))), find("opus")).ask("go")) == "if (x) {"


def test_workers_still_run_on_a_small_budget(make):
    many = {"tasks": [{"id": str(i), "prompt": "p", "tier": "light"} for i in range(16)]}
    fake = coordinator(call("delegate", many), say("done"))
    fake.tokens = 2_000
    engine = make(fake, cap="0.15")
    chat = Chat(engine, find("opus"))
    assert run(chat.ask("go")) == "done"
    assert sum(r.ok for r in chat.done.values()) == 16


def test_no_budget_means_no_call(make):
    fake = FakeBackend()
    with pytest.raises(BudgetExceeded):
        run(Chat(make(fake, cap="0.001"), find("opus")).ask("go"))
    assert not fake.sent


def test_probe_checks_answers(make):
    good = {
        "extract": '```json\n{"order": "A-7731", "total": 30.0, "items": 5}\n```',
        "classify": '["billing", "bug", "other", "bug"]',
        "reason": "3",
    }
    by_prompt = {c.prompt: good[c.name] for c in CASES}
    fake = FakeBackend(
        lambda m, r: say(by_prompt[r.messages[0]["content"]] if m.alias == "opus" else "no idea")
    )
    out = run(probe(make(fake), [find("opus"), find("haiku")]))
    assert [o.grade for o in out] == ["exact"] * 3 + ["wrong"] * 3


@pytest.mark.parametrize(
    ("case", "text", "grade"),
    [
        (2, "3", "exact"),
        (2, "Rates give 1/3 per hour.\n\nTime = 3.", "loose"),
        (2, "3 pumps, so 4", "wrong"),
        (1, 'Labels: ["billing", "bug", "other", "bug"]', "loose"),
        (0, '{"order": "A-7731", "total": 29.5, "items": 5}', "wrong"),
        (0, "", "wrong"),
    ],
)
def test_grading(case, text, grade):
    assert CASES[case].grade(text) == grade


def test_a_small_budget_still_lets_cheap_workers_run(make):
    """Seen live: $0.128 left, all of it held for the final answer, no worker could start."""
    tasks = [{"id": str(i), "prompt": "p", "tier": "light", "kind": "find"} for i in range(5)]
    first = call("delegate", {"tasks": tasks})
    first.usage = Usage(0, 2_600, 8_000)
    script = iter([first, say("done")])
    engine = make(FakeBackend(lambda m, r: next(script) if m.alias == "opus" else say("x")), "0.22")
    chat = Chat(engine, find("opus"))
    assert run(chat.ask("go")) == "done"
    assert all(r.ok for r in chat.done.values())
    assert engine.ledger.spent <= engine.ledger.cap


@pytest.mark.parametrize("cap", ["0.06", "0.10", "0.15", "0.20", "0.30"])
def test_the_last_reply_is_announced_as_the_last(make, cap):
    """Seen live: the final reply was "I'll check ..." because nothing said it was final."""

    last = []  # as sent: the note is removed from the conversation afterwards

    def answer(m, r):
        if r.final:
            last.extend(r.messages[-1]["content"])
            return say("answer")
        step = call("search", {"text": "x"})
        step.usage = Usage(0, 300, 5_000)
        return step

    fake = FakeBackend(answer, tokens=5_000)
    chat = Chat(make(fake, cap), find("opus"), solo=True)
    assert run(chat.ask("go")) == "answer"
    assert fake.sent[-1][1].final
    notes = [b for b in last if "one more reply" in b.get("text", "")]
    assert len(notes) == 1


@pytest.mark.parametrize("why", ["steps", "money"])
def test_the_last_reply_can_still_save_files(make, tmp_path, why):
    """Seen live: all the work was done, but there was no reply left to save it."""

    def answer(m, r):
        if not r.final:
            reply = call("list_files", {})
            reply.usage = Usage(30_000, 100) if why == "money" else reply.usage
            return reply
        assert r.may_write
        reply = call("write_file", {"path": "out.txt", "content": "RESULT"})
        more = call("read_file", {"path": "out.txt"}).content
        more[0]["id"] = "other"
        reply.content = [{"type": "text", "text": "All done."}, *reply.content, *more]
        return reply

    fake = FakeBackend(answer)
    engine = make(fake, "0.75" if why == "money" else "50")
    changes = Changes(engine.files, engine.learner, lambda _: "auto")
    chat = Chat(engine, find("opus"), changes=changes)
    text = run(chat.ask("go"))
    assert (tmp_path / "out.txt").read_text("utf-8") == "RESULT"
    assert text.startswith("All done.") and "saved out.txt" in text and "not run" not in text
    assert chat.messages[-1] == {"role": "assistant", "content": [{"type": "text", "text": text}]}
    if why == "money":
        assert len(fake.sent) < 20
    else:
        run(chat.ask("next"))  # the conversation goes on


def test_the_user_hears_that_the_budget_cut_the_input(make, tmp_path):
    (tmp_path / "big.txt").write_text(("word " * 20 + "\n") * 1_000, "utf-8")
    fake = FakeBackend(
        lambda m, r: say("ok") if r.final else call("read_file", {"path": "big.txt"})
    )
    engine, said = make(fake, "0.25"), []
    engine.log = said.append
    run(Chat(engine, find("opus")).ask("go"))
    assert any("1 of 1 results were cut" in x for x in said)
