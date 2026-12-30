import asyncio
import sqlite3

import pytest
from conftest import FakeBackend, say

from penny_router.catalog import MODELS, find
from penny_router.checks import Check, parse_check
from penny_router.engine import Task
from penny_router.history import FAILED, PASSED, REJECTED, UNCHECKED, History, Row
from penny_router.learn import FIRST, REPAIR, TAKEOVER, Learner, Step

run = asyncio.run
HAIKU, SONNET, OPUS = find("haiku"), find("sonnet"), find("opus")


def feed(learner, model, outcome, n=1, step=FIRST, cost=0.001, checked_by="python", kind="find"):
    return [
        learner.record(Row(kind, model.id, checked_by, outcome, cost, 1.0, 0, step, "light"))
        for _ in range(n)
    ]


def best(learner, kind="find"):
    return learner.first(MODELS, kind, "light", True)


def rate(learner, model=HAIKU, step=FIRST):
    return learner.estimate(model, step, "find", "light")[0]


def test_starts_with_the_cheapest_model_and_never_with_the_top_tier():
    learner = Learner(History(), seed=1)
    assert best(learner) == HAIKU
    ranked = learner.ranked(MODELS, "find", "light")
    assert {m.tier for _, m in ranked} == {"light", "standard", "strong"}


def test_failures_move_the_start_up_and_successes_bring_it_back():
    learner = Learner(History())
    feed(learner, HAIKU, FAILED, 60, cost=0.004)
    feed(learner, SONNET, PASSED, 60, cost=0.004)
    assert best(learner) == SONNET
    feed(learner, HAIKU, PASSED, 300)  # the model or the work changed
    assert best(learner) == HAIKU


def test_what_is_learned_for_one_kind_hardly_moves_a_well_known_other_kind():
    learner = Learner(History())
    feed(learner, HAIKU, PASSED, 50, kind="extract")
    feed(learner, HAIKU, FAILED, 50, kind="reason")
    assert learner.estimate(HAIKU, FIRST, "extract", "light")[0] > 0.9
    assert learner.estimate(HAIKU, FIRST, "reason", "light")[0] < 0.1


def test_a_written_off_model_still_gets_another_chance():
    learner = Learner(History(), seed=3)
    feed(learner, HAIKU, FAILED, 40, cost=0.004)
    feed(learner, SONNET, PASSED, 40, cost=0.004)
    assert best(learner) == SONNET
    feed(learner, SONNET, PASSED, 1500, cost=0.004)  # only others work, the old failures fade
    assert best(learner) == HAIKU


def test_a_few_failures_are_not_enough_to_skip_the_cheapest_model():
    learner = Learner(History(), seed=1)
    feed(learner, SONNET, PASSED, 20, step=TAKEOVER, cost=0.004)
    feed(learner, HAIKU, FAILED, 2, cost=0.001)
    assert best(learner) == HAIKU
    feed(learner, HAIKU, FAILED, 40, cost=0.001)
    assert best(learner) == SONNET


def test_it_never_pays_for_experiments():
    """Seen live: trying older models "to learn" made hard tasks dearer than the fixed rule."""
    learner = Learner(History(), seed=1)
    assert all(best(learner) == HAIKU for _ in range(500))
    assert [m.alias for _, m in learner.ranked(MODELS, "find", "light")].count("sonnet-5.5") == 0


@pytest.mark.parametrize(("outcome", "by"), [(UNCHECKED, "none"), (PASSED, "probe")])
def test_only_checked_work_teaches(outcome, by):
    learner = Learner(History())
    before = rate(learner)
    feed(learner, HAIKU, outcome, 20, checked_by=by)
    assert rate(learner) == before


def test_rejecting_a_passed_answer_counts_as_a_failure_once():
    one, other = Learner(History()), Learner(History())
    rows = feed(one, HAIKU, PASSED, 3)
    feed(one, HAIKU, PASSED, 5)
    one.judge(rows[1], False)
    one.judge(rows[1], False)
    for outcome in (PASSED, FAILED, *[PASSED] * 6):
        feed(other, HAIKU, outcome)
    assert rate(one) == pytest.approx(rate(other))


def test_a_new_session_continues_where_the_last_one_stopped(tmp_path):
    learner = Learner(History(tmp_path / "h.db"))
    rows = feed(learner, HAIKU, PASSED, 5) + feed(learner, HAIKU, FAILED, 3)
    learner.judge(rows[0], False)
    learner.history.close()
    again = Learner(History(tmp_path / "h.db"))
    assert rate(again) == pytest.approx(rate(learner))
    assert rate(again) != rate(Learner(History()))
    again.judge(rows[1], False)
    assert [r.outcome for r in again.history.rows()][:2] == [REJECTED, REJECTED]
    again.history.close()


def test_history_of_the_earlier_version_is_upgraded(tmp_path):
    path = tmp_path / "h.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE attempts (id INTEGER PRIMARY KEY, at REAL, kind TEXT, model TEXT, "
        "checked_by TEXT, outcome TEXT, cost REAL, seconds REAL, level INTEGER)"
    )
    for level in (0, 1):
        db.execute(
            "INSERT INTO attempts VALUES (NULL, 0, 'find', ?, 'json', 'passed', 0.1, 1, ?)",
            (HAIKU.id, level),
        )
    db.commit()
    db.close()
    history = History(path)
    assert [r.step for r in history.rows()] == [FIRST, TAKEOVER]
    Learner(history)
    history.close()


def test_a_model_no_longer_in_the_catalog_does_not_break_anything():
    learner = Learner(History())
    learner.record(Row("find", "claude-gone-1", "json", PASSED, 0.1, 1, 0, FIRST, "light"))
    assert best(learner) == HAIKU
    assert learner.summary() == []


def work(make, answer, learner=None, **kw):
    fake = FakeBackend(answer)
    engine = make(fake)
    engine.learner = learner or Learner(History(), seed=0)
    check = parse_check({"type": "one_of", "texts": ["yes"]}, engine.files, False)
    return fake, engine, run(engine.work(Task("a", "p", kind="find", check=check, **kw), "learn"))


def confident(first=HAIKU):
    learner = Learner(History(), seed=0)
    for m in MODELS:
        feed(learner, m, PASSED if m == first else FAILED, 100)
    return learner


def test_a_failed_model_can_repair_its_own_answer(make):
    learner = confident()
    feed(learner, HAIKU, PASSED, 50, step=REPAIR)

    def answer(m, r):
        return say("yes" if "Your earlier answer:" in r.messages[0]["content"] else "WRONG")

    fake, engine, r = work(make, answer, learner)
    assert ([m.alias for m in r.tried], r.ok) == (["haiku", "haiku"], True)
    assert "WRONG" in fake.sent[1][1].messages[0]["content"]
    assert engine.learner.history.rows()[-1].step == REPAIR


def test_repair_is_tried_once_then_a_stronger_model_takes_over(make):
    learner = confident()
    feed(learner, HAIKU, PASSED, 50, step=REPAIR)
    _, engine, r = work(make, lambda m, r: say("no"), learner)
    assert [m.alias for m in r.tried][:2] == ["haiku", "haiku"]
    assert all(m.tier != "top" for m in r.tried)
    assert not r.ok
    assert len(r.tried) <= 6
    steps = [x.step for x in engine.learner.history.rows()[-len(r.tried) :]]
    assert steps[:3] == [FIRST, REPAIR, TAKEOVER]


def test_a_task_that_repeats_a_rejected_one_starts_at_the_higher_tier(make):
    _, _, r = work(make, lambda m, r: say("yes"), confident(), tier="standard", level=1)
    assert r.tried[0].tier == "standard"


def test_an_experiment_that_does_not_fit_the_budget_falls_back_to_the_cheapest(make):
    engine = make(FakeBackend(lambda m, r: say("yes")), cap="0.008")
    engine.learner = Learner(History(), seed=0)
    feed(engine.learner, HAIKU, FAILED, 100, cost=0.004)
    feed(engine.learner, SONNET, PASSED, 100)
    assert best(engine.learner) == SONNET
    check = parse_check({"type": "one_of", "texts": ["yes"]}, engine.files, False)
    r = run(engine.work(Task("a", "p", kind="find", check=check), "learn"))
    assert (r.ok, r.tried) == (True, [HAIKU])


def test_unchecked_tasks_follow_the_coordinators_tier(make):
    fake = FakeBackend(lambda m, r: say("fine"))
    r = run(make(fake).work(Task("a", "p", "strong"), "learn"))
    assert r.tried == [OPUS]


def test_next_step_after_the_strongest_model_is_to_stop():
    learner = Learner(History())
    assert learner.next(MODELS, OPUS, REPAIR, "find", "light") is None
    assert learner.next(MODELS, SONNET, REPAIR, "find", "light") == Step(OPUS, TAKEOVER)


def test_rejecting_an_answer_that_had_failed_changes_nothing():
    learner = Learner(History())
    (row,) = feed(learner, HAIKU, FAILED)
    learner.judge(row, False)
    assert learner.history.rows()[0].outcome == FAILED


def test_the_learners_choice_is_used_even_if_it_is_not_the_cheapest(make):
    lanes = make().lanes
    dear = max((m for m in MODELS if m.tier == "light"), key=lambda m: m.price_out)
    assert run(lanes.acquire("light", "learn", None, dear)) == dear
    assert run(lanes.acquire("light", "learn")) == HAIKU


def test_a_repair_done_by_another_model_is_recorded_as_a_takeover(make):
    learner = confident()
    feed(learner, HAIKU, PASSED, 50, step=REPAIR)

    async def go():
        engine = make(FakeBackend(lambda m, r: say("no")), per_pool=1)
        engine.learner = learner

        async def busy(text):  # the lane is rate limited while the answer is being checked
            await engine.lanes.rest(HAIKU, 60)
            return "wrong" if text == "no" else None

        await engine.work(Task("a", "p", kind="find", check=Check("x", "r", busy)), "learn")

    run(go())
    steps = [(r.model, r.step) for r in learner.history.rows()[-20:] if r.checked_by == "x"]
    assert steps[0] == (HAIKU.id, FIRST)
    assert steps[1] == (find("haiku-4.5").id, TAKEOVER)


def starts(learner, asked, n=400, kind="find", verified=True):
    picked = [learner.first(MODELS, kind, asked, verified).alias for _ in range(n)]
    return {a: picked.count(a) / n for a in set(picked)}


@pytest.mark.parametrize(
    ("asked", "below"), [("light", None), ("standard", "haiku"), ("strong", "sonnet")]
)
def test_the_coordinator_decides_and_only_cheaper_models_are_tried_to_learn(asked, below):
    got = starts(Learner(History(), seed=1), asked)
    usual = {"light": "haiku", "standard": "sonnet", "strong": "opus"}[asked]
    assert got[usual] == (1 if below is None else pytest.approx(0.8, abs=0.08))
    assert set(got) == {usual} | ({below} if below else set())


def test_the_top_tier_is_left_alone():
    assert Learner(History()).first(MODELS, "find", "top", True) is None


def test_a_good_record_moves_the_start_down_and_a_bad_one_does_not():
    good, bad, thin = (Learner(History(), seed=1) for _ in range(3))
    feed(good, HAIKU, PASSED, 12)
    feed(bad, HAIKU, FAILED, 40)
    feed(thin, HAIKU, PASSED, 3)
    assert starts(good, "standard") == {"haiku": 1}
    assert starts(bad, "standard") == {"sonnet": 1}  # known to fail, so no more trials either
    assert starts(thin, "standard")["sonnet"] > 0.7  # three results are not enough


def test_trials_come_back_when_the_record_has_faded():
    learner = Learner(History(), seed=1)
    feed(learner, HAIKU, FAILED, 40)
    feed(learner, SONNET, PASSED, 1500)
    assert starts(learner, "standard").get("haiku", 0) > 0.1


def test_record_text_names_only_what_is_known():
    learner = Learner(History())
    feed(learner, HAIKU, PASSED, 3)
    assert learner.record_text() == ""
    feed(learner, HAIKU, PASSED, 9)
    feed(learner, SONNET, FAILED, 8, kind="reason", cost=0.01)
    assert learner.record_text() == "find: light 100% at $0.0010; reason: standard 0% at $0.0100"


def test_valid_json_is_no_proof_that_a_cheaper_model_gives_right_answers():
    formal, proven = Learner(History(), seed=1), Learner(History(), seed=1)
    feed(formal, HAIKU, PASSED, 40, checked_by="json")
    feed(proven, HAIKU, PASSED, 40, checked_by="twice")
    assert starts(formal, "strong").get("haiku", 0) == 0  # Sonnet may be tried, one tier lower
    assert starts(proven, "standard") == {"haiku": 1}
    assert formal.record_text() == ""


def test_a_task_whose_content_is_not_checked_never_starts_lower_than_asked():
    learner = Learner(History(), seed=1)
    feed(learner, HAIKU, PASSED, 40)
    assert starts(learner, "standard", verified=False) == {"sonnet": 1}


def test_failed_form_checks_still_move_work_up():
    learner = Learner(History(), seed=1)
    feed(learner, HAIKU, FAILED, 40, checked_by="json")
    feed(learner, SONNET, PASSED, 10, checked_by="json", cost=0.004)
    assert starts(learner, "light", verified=False) == {"sonnet": 1}


@pytest.mark.parametrize("checked_by", ["none", "json", "twice"])
@pytest.mark.parametrize("good", [True, False])
def test_a_judgment_counts_whatever_the_check_was_also_after_a_restart(tmp_path, checked_by, good):
    outcome = UNCHECKED if checked_by == "none" else PASSED
    one = Learner(History(tmp_path / "h.db"))
    for id in feed(one, HAIKU, outcome, 20, checked_by=checked_by):
        one.judge(id, good)
        one.judge(id, good)  # saying it twice changes nothing
    two = Learner(History(tmp_path / "h.db"))
    for learner in (one, two):
        proven = learner.estimate(HAIKU, FIRST, "find", "light", "proven")
        assert (proven[0] > 0.9) if good else (proven[0] < 0.25)
        assert round(proven[1]) == 23  # 20 results, a little faded, and the starting guess
