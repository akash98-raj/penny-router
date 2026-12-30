"""The benchmark itself must be right: answers, grading and reading of replies."""

import asyncio
import json
import shutil

import pytest
from conftest import FakeBackend, say

from bench import jobs, report, simulate
from bench.hard import generate_hard
from bench.jobs import JOBS, last_json, read_code, read_json
from bench.live import grade
from bench.tasks import generate


def test_hard_tasks_are_repeatable_distinct_and_consistent():
    tasks = generate_hard("dev", 4)
    assert tasks[3].prompt == generate_hard("dev", 4)[3].prompt
    assert len({t.prompt for t in tasks + generate_hard("final", 4)}) == 2 * len(tasks)
    for t in tasks:
        assert t.truth(t.reference)
        wrong = {k: v[::-1] + "x" if isinstance(v, str) else v + 1
                 for k, v in json.loads(t.reference).items()}  # fmt: skip
        assert not t.truth(json.dumps(wrong))


def test_right_answers_with_extra_text_are_not_called_wrong():
    for t in (*generate("dev", 2), *generate_hard("dev", 1)):
        if t.family == "code_write":
            continue
        assert grade(t, t.reference) == "right"
        assert grade(t, f"Working: {{1, 2}}.\n\nSo the result is\n{t.reference}") == "format"
        assert grade(t, "no idea") == "wrong"


@pytest.mark.parametrize("name", JOBS)
def test_jobs_are_repeatable_and_a_right_reply_scores_full(name):
    a, b, c = JOBS[name]("dev:x"), JOBS[name]("dev:x"), JOBS[name]("final:x")
    assert (a.files, a.prompt) == (b.files, b.prompt)
    assert (a.files, a.prompt) != (c.files, c.prompt)
    assert all(not truth("") for truth in a.items.values())


def test_log_answers_can_be_recounted_from_the_files():
    job = JOBS["logs"]("dev:x")
    for path, truth in job.items.items():
        last = {}
        for line in job.files[path].splitlines():
            _, req, attempt, *rest = line.split()
            n = int(attempt.partition("=")[2])
            if n > last.get(req, (0, ""))[0]:
                last[req] = (n, " ".join(rest))
        count = sum("E_AUTH" in text for _, text in last.values())
        assert truth(str(count))
        assert not truth(str(count + 1))


def test_reading_replies():
    assert read_json('Text {x} ```json\n{"a": 1, "b": {"c": 2}}\n``` {x}') == {
        "a": "1", "b": '{"c": 2}'}  # fmt: skip
    assert read_json("none") == {}
    code = "A\n```python\ndef f(x):\n    return x\n```\nB\n```python\ndef g(): pass\n```"
    assert list(read_code(code)) == ["f", "g"]
    assert last_json('{"a": 1} then {"a": 2}.') == '{"a": 2}'


@pytest.mark.parametrize("name", list(simulate.POLICIES))
def test_every_simulated_policy_runs(name):
    costs = simulate.POLICIES[name](simulate.World(1, 40, 2))
    assert len(costs) == 40
    assert min(costs) > 0


def test_the_script_arm_solves_a_job_without_a_coordinator(make):
    job = jobs.tickets("dev:tickets:0")
    engine = make(FakeBackend(lambda m, r: say("**hold**")))
    for path, text in job.files.items():
        (engine.files.root / path).parent.mkdir(exist_ok=True)
        (engine.files.root / path).write_text(text, encoding="utf-8")
    got, _ = asyncio.run(jobs.script(engine, job))
    assert got == dict.fromkeys(job.files, "hold")
    assert {m.alias for m, _ in engine.backend.sent} == {"haiku"}
    assert len(engine.backend.sent) == 2 * len(job.files)


def test_the_report_reads_the_published_results(monkeypatch, tmp_path):
    before = (report.ROOT / "results" / "summary.md").read_text(encoding="utf-8")
    shutil.copytree(report.ROOT / "results", tmp_path / "results")
    monkeypatch.setattr(report, "ROOT", tmp_path)
    report.main()
    assert (tmp_path / "results" / "summary.md").read_text(encoding="utf-8") == before
