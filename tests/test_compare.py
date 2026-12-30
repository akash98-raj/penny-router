"""Two attempts must agree on the exact values, not on the wording of remarks."""

import asyncio
import json

import pytest
from conftest import FakeBackend, call, say

from penny_router.catalog import find
from penny_router.chat import Chat, parse_tasks
from penny_router.checks import same_form
from penny_router.engine import Task
from penny_router.files import Files, ToolError

run = asyncio.run


def test_only_the_named_keys_count():
    a = '{"fee": 60, "end": "2027-01-31", "cap": null, "remark": "paid monthly"}'
    b = '{"remark": "per month", "cap": "none", "end": "2027-01-31", "fee": "60"}'
    keys = ("fee", "end", "cap")
    assert same_form(a) != same_form(b)
    assert same_form(a, keys) == same_form(b, keys)
    assert same_form(f"[{a}]", keys) == same_form(f"[{b}]", keys)
    assert same_form(a, keys) != same_form(b.replace('"60"', '"61"'), keys)
    assert same_form('{"end": "2027-01-31"}', keys) != same_form(a, keys)  # one is missing


def test_different_remarks_do_not_send_a_task_to_a_dearer_model(make):
    """Seen live: ten contracts went to Sonnet and Opus although both readings were right."""
    n = iter(range(99))
    fake = FakeBackend(lambda m, r: say(json.dumps({"fee": 60, "remark": f"wording {next(n)}"})))
    engine = make(fake, "50")
    r = run(engine.work(Task("t", "read", "light", twice=True, compare=("fee",)), "cheap"))
    assert r.ok and [m.alias for m in r.tried] == ["haiku"] and len(fake.sent) == 2


def test_compare_is_demanded_before_anything_is_spent(tmp_path):
    task = {"id": "t", "prompt": "p", "tier": "light", "kind": "extract", "twice": True,
            "check": {"type": "json", "keys": ["fee", "remark"]}}  # fmt: skip
    files = Files(tmp_path)
    with pytest.raises(ToolError, match="compare"):
        parse_tasks({"tasks": [task]}, files, False, {})
    (t,) = parse_tasks({"tasks": [task | {"compare": ["fee"]}]}, files, False, {})
    assert t.compare == ("fee",)
    assert not parse_tasks({"tasks": [task | {"twice": False}]}, files, False, {})[0].compare


def test_the_coordinator_hears_about_it_and_can_try_again(make):
    task = {"id": "t", "prompt": "p", "tier": "light", "kind": "extract", "twice": True,
            "check": {"type": "json", "keys": ["fee"]}}  # fmt: skip
    steps = iter([call("delegate", {"tasks": [task]}), say("ok")])
    fake = FakeBackend(lambda m, r: next(steps))
    chat = Chat(make(fake, "50"), find("opus"))
    run(chat.ask("go"))
    assert "needs `compare`" in str(chat.messages) and len(fake.sent) == 2
