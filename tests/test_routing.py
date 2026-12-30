"""Which model gets a task, and what the coordinator and the user get back."""

import asyncio
import json

import pytest
from conftest import FakeBackend, call, say

from bench.jobs import JOBS, read_json
from bench.live import grade
from bench.tasks import BenchTask
from penny_router.backend import CallFailed
from penny_router.catalog import Usage, find
from penny_router.chat import MAX_STEPS, Chat, system_prompt
from penny_router.checks import parse_check, same_form
from penny_router.engine import WORKER_SYSTEM, Task
from penny_router.files import Files
from penny_router.history import Row
from penny_router.lanes import Lanes

run = asyncio.run


def only(engine, *aliases):
    engine.lanes = Lanes({find(a).id for a in aliases})
    return engine


def teach(engine, alias, outcome, n, step="first"):
    for _ in range(n):
        engine.learner.record(Row("find", find(alias).id, "twice", outcome, 0.001, 1, 0, step))


def checked(engine, **kw):
    check = parse_check({"type": "json"}, engine.files, False)
    return Task(**{"id": "a", "prompt": "p", "kind": "find", "check": check, **kw})


def aliases(r):
    return [m.alias for m in r.tried]


def test_repairs_end_even_if_two_models_of_a_tier_keep_standing_in_for_each_other(make):
    box = {}

    def answer(m, r):
        box["engine"].lanes._resting[m.pool] = asyncio.get_running_loop().time() + 0.03
        return say("not json")

    engine = box["engine"] = only(make(FakeBackend(answer)), "sonnet", "sonnet-5", "opus")
    for alias in ("sonnet", "sonnet-5"):
        teach(engine, alias, "passed", 30, "repair")
    r = run(engine.work(checked(engine, tier="standard"), "learn"))
    assert not r.ok
    assert len(r.tried) == 3  # one answer, one repair by the stand-in, one stronger model
    assert aliases(r)[-1] == "opus"


@pytest.mark.parametrize("error", ["fatal", "model"])
def test_a_cheaper_start_that_cannot_run_goes_on_with_the_tier_asked_for(make, error):
    def answer(m, r):
        return CallFailed("no", error) if m.tier == "light" else say("{}")

    engine = make(FakeBackend(answer))
    teach(engine, "haiku", "passed", 12)
    r = run(engine.work(checked(engine, tier="standard", twice=True), "learn"))
    assert (r.ok, aliases(r)) == (True, ["sonnet"])


@pytest.mark.parametrize(("tier", "level"), [("standard", 1), ("top", 0), ("strong", 0)])
def test_a_small_budget_never_swaps_in_a_weaker_model(make, tier, level):
    engine = make(FakeBackend(lambda m, r: say("{}")), cap="0.004")
    r = run(engine.work(checked(engine, tier=tier, level=level), "learn"))
    assert "haiku" not in aliases(r)


def test_a_dearer_stand_in_that_does_not_fit_waits_for_the_usual_model_without_spinning(make):
    fake = FakeBackend(lambda m, r: say("{}"))
    engine = only(make(fake, cap="0.004"), "haiku", "haiku-4.5")
    counted = 0
    count = fake.count

    async def counting(model, req):
        nonlocal counted
        counted += 1
        return await count(model, req)

    fake.count = counting

    async def go():
        await engine.lanes.rest(find("haiku"), 0.2)
        return await engine.work(checked(engine), "learn")

    r = run(go())
    assert (r.ok, aliases(r)) == (True, ["haiku"])
    assert counted <= 3


def test_in_mode_all_the_stronger_model_votes_and_pays_its_own_costs(make):
    texts = iter(["7", "8", "8"])
    fake = FakeBackend(lambda m, r: say(next(texts)))
    engine = only(make(fake), "haiku", "opus")
    r = run(engine.work(Task("a", "p", kind="find", twice=True), "all"))
    assert r.ok
    assert fake.sent[-1][0].alias == "opus"
    first = {r.model: r.cost for r in engine.learner.history.rows() if r.step == "first"}
    usage = Usage(100, 50)
    assert first == {find(a).id: float(find(a).cost(usage)) for a in ("haiku", "opus")}


@pytest.mark.parametrize("mode", ["learn", "auto"])
def test_a_missing_tier_is_skipped_and_the_last_one_may_vote(make, mode):
    def answer(m, r):
        return say("{}" if m.alias == "opus" else "bad")

    engine = only(make(FakeBackend(answer)), "haiku", "opus")
    assert aliases(run(engine.work(checked(engine), mode)))[-1] == "opus"

    texts = {"haiku": iter("12"), "sonnet": iter("788")}
    engine = only(make(FakeBackend(lambda m, r: say(next(texts[m.alias])))), "haiku", "sonnet")
    # Haiku 1 and 2, Sonnet 7: no agreement, and nobody is above Sonnet. Its vote is 8.
    r = run(engine.work(Task("a", "p", kind="find", twice=True), mode))
    assert (r.ok, aliases(r)) == (False, ["haiku", "sonnet", "sonnet"])


def test_an_answer_cut_short_by_the_budget_teaches_nothing(make):
    def answer(m, r):
        return say("{", "max_tokens", Usage(100, r.max_tokens))

    engine = make(FakeBackend(answer), cap="0.0012")
    teach(engine, "haiku", "passed", 10)
    before = engine.learner.record_text()
    r = run(engine.work(checked(engine), "learn"))
    assert not r.ok
    assert "budget" in r.why
    assert engine.learner.record_text() == before


def test_a_prompt_too_long_for_the_stand_in_waits_for_the_usual_model(make):
    engine = only(make(FakeBackend(lambda m, r: say("{}"), tokens=250_000)), "haiku", "haiku-4.5")

    async def go():
        await engine.lanes.rest(find("haiku"), 0.1)
        return await engine.work(checked(engine), "learn")

    assert aliases(run(go())) == ["haiku"]


# The conversation


def talk(make, script, worker, model="opus", **kw):
    steps = iter(script)
    fake = FakeBackend(lambda m, r: worker(m, r) if r.system == WORKER_SYSTEM else next(steps))
    return fake, Chat(make(fake), find(model), **kw)


def one(**kw):
    task = {"id": "g", "prompt": "p", "tier": "light", "kind": "find", **kw}
    return call("delegate", {"tasks": [task]})


@pytest.fixture
def folders(tmp_path):
    for name in ("a/1.txt", "a/2.txt", "b/1.txt", "old/a/1.txt"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(name, encoding="utf-8")


def inserted(text):
    return json.loads(text.split("```json\n")[1].split("```")[0])


def test_a_reused_id_replaces_what_it_stood_for(make, folders):
    script = [one(each="a/*.txt"), say("{{g}}"), one(each="b/*.txt"), say("{{g}}"),
              one(), say("{{g}}")]  # fmt: skip
    _, chat = talk(make, script, lambda m, r: say("x"))
    assert set(inserted(run(chat.ask("1")))) == {"a/1.txt", "a/2.txt"}
    assert set(inserted(run(chat.ask("2")))) == {"b/1.txt"}
    assert run(chat.ask("3")) == "x"


@pytest.mark.parametrize("id", ["fix", "g", "g:a/1.txt"])
def test_a_redone_answer_replaces_the_rejected_one_in_its_group(make, folders, id):
    script = [one(each="a/*.txt"), one(id=id, redo="g:a/1.txt"), say("{{g}}")]
    _, chat = talk(make, script, lambda m, r: say(m.alias))
    assert inserted(run(chat.ask("go"))) == {"a/1.txt": "sonnet", "a/2.txt": "haiku"}


def test_long_paths_can_be_inserted(make, tmp_path):
    name = "/".join(["a_long_folder_name_for_a_component"] * 3) + "/x.txt"
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_text("x", encoding="utf-8")
    script = [one(each="**/*.txt"), say(f"{{{{g:{name}}}}}")]
    _, chat = talk(make, script, lambda m, r: say("answer"))
    assert run(chat.ask("go")) == "answer"


def test_a_model_working_alone_is_not_told_to_delegate(make):
    for solo in (True, False):
        fake, chat = talk(make, [say("ok")], None, solo=solo)
        run(chat.ask("go"))
        assert ("delegate" in fake.sent[0][1].system) is not solo


@pytest.mark.parametrize(
    ("model", "light", "standard"),
    [
        ("opus", "about 40 times cheaper than you", "about 2 times cheaper than you"),
        ("sonnet", "about 20 times cheaper than you", "about your own price"),
        ("haiku", "about your own price", "dearer than you"),
    ],
)
def test_the_coordinator_is_told_prices_from_its_own_point_of_view(model, light, standard):
    text = system_prompt(find(model), solo=False, writes=False)
    assert f"a light worker is {light}, a standard one \\\n{standard}".replace("\\\n", "") in text
    assert "@" not in text


def test_the_last_step_must_be_an_answer(make, folders):
    script = [call("read_file", {"path": "a/1.txt"})] * (MAX_STEPS - 1) + [say("done")]
    fake, chat = talk(make, script, None)
    assert run(chat.ask("go")) == "done"
    assert [r.final for _, r in fake.sent] == [False] * (MAX_STEPS - 1) + [True]


def test_the_track_record_is_told_again_if_the_turn_failed(make):
    _, chat = talk(make, [CallFailed("no", "fatal"), say("ok")], None)
    teach(chat.engine, "haiku", "passed", 8)
    with pytest.raises(CallFailed):
        run(chat.ask("one"))
    run(chat.ask("two"))
    assert "Track record" in chat.messages[0]["content"]


# Comparing answers and matching files


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("......#..#", ".......#..#", False),
        ('{"row": ".#."}', '{"row": "#."}', False),
        ('{"p": "__init__"}', '{"p": "init"}', False),
        ("__init__", "init", False),
        ("**P1**.", "p1", True),
        ('"p1"', "P1.", True),
        ("**42**", "42.0", True),
    ],
)
def test_only_decoration_around_a_plain_answer_is_ignored(a, b, same):
    assert (same_form(a) == same_form(b)) is same


@pytest.mark.parametrize(
    ("pattern", "found"),
    [
        ("a/*.txt", ["a/1.txt", "a/2.txt"]),
        ("./b/?.txt", ["b/1.txt"]),
        ("a/[!1].txt", ["a/2.txt"]),
        ("**/1.txt", ["a/1.txt", "b/1.txt", "old/a/1.txt"]),
        ("old/**/*.txt", ["old/a/1.txt"]),
        ("old/**", ["old/a/1.txt"]),
        ("*.txt", []),
    ],
)
def test_patterns_match_the_whole_path(tmp_path, folders, pattern, found):
    assert Files(tmp_path).match(pattern) == found


# The benchmark


def test_the_last_json_object_counts():
    assert read_json('draft {"a": 1, "b": {"c": 2}} final {"a": 3}') == {"a": "3"}
    assert read_json("{no} json") == {}


@pytest.mark.parametrize("seed", ["dev:functions:0", "dev:functions:1"])
def test_the_functions_job_has_three_different_functions(seed):
    assert len(JOBS["functions"](seed).items) == 3


@pytest.mark.parametrize("text", ['"p1"', "```text\np1\n```", "Label: p1", "It is\n**p1**."])
def test_a_right_label_with_text_around_it_is_not_called_wrong(text):
    t = BenchTask("x", "f", "classify", False, "p", {"type": "json"}, lambda s: s == "p1", "p1")
    assert grade(t, text) == "format"
