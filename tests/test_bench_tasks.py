import itertools
import json
import os
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))

import pytest

from bench.tasks import CODE, generate

ROOT = pathlib.Path(__file__).parents[1]
FAMILIES = 8


@pytest.fixture(scope="module")
def tasks():
    return generate("dev", 10) + generate("test", 10)


def key(task):
    return task.id, task.family, task.kind, task.hard, task.prompt, task.check, task.reference


def test_deterministic_across_processes(tasks):
    assert [key(t) for t in generate("dev", 10)] == [key(t) for t in tasks[: len(tasks) // 2]]
    script = (
        "import sys, json; sys.path.insert(0, sys.argv[1]); from bench.tasks import generate; "
        "print(json.dumps([t.prompt for t in generate('dev', 10)]))"
    )
    out = subprocess.run(
        [sys.executable, "-c", script, str(ROOT)],
        env={**os.environ, "PYTHONHASHSEED": "123"},
        capture_output=True,
        check=True,
    ).stdout
    assert json.loads(out) == [t.prompt for t in tasks[: len(tasks) // 2]]


def test_shape(tasks):
    assert len(tasks) == 2 * 10 * FAMILIES
    assert len({t.id for t in tasks}) == len(tasks)
    assert len({t.prompt for t in tasks}) == len(tasks)  # so dev and test are disjoint too
    kinds = {"find", "extract", "classify", "summarise", "write_code", "write_text", "review"}
    kinds |= {"reason", "other"}
    for t in tasks:
        assert t.kind in kinds
        assert t.hard == (int(t.id.rsplit("-", 1)[1]) % 2 == 1)
        assert len(t.prompt.split()) < 1200


def test_references_pass_truth_and_check(tasks):
    for t in tasks:
        assert t.truth(t.reference), t.id
        assert t.truth(f"  \n{t.reference}\n "), t.id
        check = t.check
        if check["type"] == "json":
            data = json.loads(t.reference)
            assert set(check["keys"]) <= data.keys()
            assert t.truth(f"```json\n{t.reference}\n```")
        elif check["type"] == "one_of":
            assert t.reference in check["texts"]
        else:
            (code,) = CODE.findall(t.reference)
            exec(f"{code}\n{check['tests']}", {})
            assert "assert" in check["tests"]


def wrong_values(value):
    if isinstance(value, int | float):
        return [value + 1, value - 1, str(value)]
    if isinstance(value, str):
        return [value + "0", value[:-1], None]
    changed = [[*value, "amber"], value[:-1] if value else [""]]
    if len(value) > 1:
        changed.append(value[::-1])
    return changed


MUTANTS = {
    "shipping_cost": [("weight_g <= 0", "weight_g < 0"), ("+ 499", "+ 500")],
    "grade": [("score >= ", "score > "), ("if attended:", "if not attended:")],
    "encode_runs": [("while n < ", "while n <= "), ("return ", "return ' ' + ")],
    "merge_spans": [("out[-1][1] <= ", "out[-1][1] < "), ("s[0] != s[1]", "True")],
    "run_account": [("after < -", "after <= -"), ("if after < 0", "if after <= 0")],
    "top_words": [(".lower()", ""), ("(-kv[1], kv[0])", "-kv[1]")],
}


def test_wrong_answers_fail(tasks):
    for t in tasks:
        assert not t.truth(""), t.id
        assert not t.truth("I am not sure."), t.id
        if t.check["type"] == "json":
            data = json.loads(t.reference)
            for name, value in data.items():
                for bad in wrong_values(value):
                    assert not t.truth(json.dumps({**data, name: bad})), (t.id, name, bad)
            assert not t.truth(json.dumps({**data, "extra": 1}))
            assert not t.truth(f"The answer is {t.reference}")
        elif t.check["type"] == "one_of":
            for label in t.check["texts"]:
                assert t.truth(label) == (label == t.reference)


def test_wrong_code_fails(tasks):
    seen = set()
    for t in tasks:
        if t.family != "code_write":
            continue
        name = re.search(r"def (\w+)", t.reference)[1]
        if name in seen:
            continue
        seen.add(name)
        for old, new in MUTANTS[name]:
            assert old in t.reference, (name, old)
            assert not t.truth(t.reference.replace(old, new)), (name, old)
        assert not t.truth("```python\nraise SystemExit(0)\n```")
    assert seen == set(MUTANTS)


CLUES = [
    (r"(\w+) presents earlier than (\w+)\.", lambda p, s, a, b: p[a] < p[b]),
    (r"(\w+) presents in the slot immediately before (\w+)\.", lambda p, s, a, b: p[b] == p[a] + 1),
    (r"(\w+) and (\w+) are not in back-to-back slots\.", lambda p, s, a, b: abs(p[a] - p[b]) != 1),
    (r"(\w+) does not present at (\d\d:00)\.", lambda p, s, a, t: p[a] != s.index(t)),
    (
        r"The number of presentations between (\w+) and (\w+) is exactly (\d)\.",
        lambda p, s, a, b, k: (
            len([x for x in p.values() if min(p[a], p[b]) < x < max(p[a], p[b])]) == int(k)
        ),
    ),
    (
        r"Exactly one of (\w+) and (\w+) presents before (\d\d:00)\.",
        lambda p, s, a, b, t: [p[a] < s.index(t), p[b] < s.index(t)].count(True) == 1,
    ),
    (
        r"If (\w+) presents earlier than (\w+), then (\w+) presents at (\d\d:00)\.",
        lambda p, s, a, b, c, t: p[c] == s.index(t) if p[a] < p[b] else True,
    ),
]


def test_schedules_have_one_solution(tasks):
    """Solves each puzzle from its prompt text alone."""
    for t in tasks:
        if t.family != "schedule_reason":
            continue
        who = re.search(r"people \((.*?)\)", t.prompt)[1].split(", ")
        slots = re.search(r"The slots are (.*?), one person", t.prompt)[1].split(", ")
        clues = []
        for line in re.findall(r"^\d+\. (.*)$", t.prompt, re.MULTILINE):
            ((rule, groups),) = [
                (rule, m.groups()) for pattern, rule in CLUES if (m := re.fullmatch(pattern, line))
            ]
            clues.append((rule, groups))
        solutions = []
        for order in itertools.permutations(who):
            position = {name: n for n, name in enumerate(order)}
            if all(rule(position, slots, *groups) for rule, groups in clues):
                solutions.append({name: slots[n] for name, n in position.items()})
        assert solutions == [json.loads(t.reference)], t.id
