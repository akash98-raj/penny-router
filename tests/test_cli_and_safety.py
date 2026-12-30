"""Checks, protected files and the command line."""

import asyncio
import subprocess
import sys
import time

import pytest
from conftest import FakeBackend, call, say

from penny_router import cli
from penny_router import files as files_module
from penny_router.catalog import MODELS, find
from penny_router.checks import Check, parse_check
from penny_router.engine import Task
from penny_router.files import Files, ToolError
from penny_router.history import PASSED, History, Row

run = asyncio.run


@pytest.fixture
def files(tmp_path):
    (tmp_path / "a.py").write_text("import os\nx = 1\n}\n\n", encoding="utf-8")
    (tmp_path / "my docs").mkdir()
    (tmp_path / "my docs" / "n.md").write_text("hello there\n", encoding="utf-8")
    (tmp_path / "Makefile").write_text("all: build\n", encoding="utf-8")
    return Files(tmp_path)


def passes(files, spec, text):
    return run(parse_check(spec, files, True).run(text)) is None


@pytest.mark.parametrize(
    "text",
    ["**a.py:2**: `WRONG`", "a.py:2 - `WRONG`", "a.py:2:  `WRONG`", "a.py:2\n`WRONG`",
     "`a.py:2` `WRONG`", "a.py:2: x = 999", "a.py:2", "a.py:2: ` `", "a.py:2: `x`",
     "a.py:0: `x = 1`",
     "a.py:" + "9" * 5000, "a.py:2: `x = 9`", "a.py:2: `x = 1` and b.py:1: `y`"],
)  # fmt: skip
def test_quotes_that_do_not_match_fail(files, text):
    assert not passes(files, {"type": "cites"}, text)


@pytest.mark.parametrize(
    "text",
    ["a.py:2: `x = 1`", "**a.py:2**: `x = 1`", "`a.py:2` - `x = 1`", "- ./a.py:2 | `x = 1` |",
     "(a.py:2: ``x = 1``)", "a.py:3: `}`", "see my docs/n.md:1: `hello`",
     "Makefile:1: `all: build`",
     "a.py:2: `x = 1`, http://example.com:8080/ 127.0.0.1:8000 redis.io:6379 at 10.30:15"],
)  # fmt: skip
def test_right_quotes_pass_in_any_dress(files, text):
    assert passes(files, {"type": "cites"}, text)


def test_repeating_one_citation_does_not_reach_the_count(files):
    assert not passes(files, {"type": "cites", "count": 2}, "a.py:2: `x = 1` a.py:2: `x = 1`")


@pytest.mark.parametrize(
    ("spec", "text", "ok"),
    [
        ({"type": "json"}, '{"a": NaN}', False),
        ({"type": "json"}, "3", False),
        ({"type": "json", "keys": ["a"]}, "[]", False),
        ({"type": "json", "keys": ["a"]}, 'Here it is:\n```json\n{"a": 1}\n```', True),
        ({"type": "one_of", "texts": ["bug"]}, "**bug**.", True),
        ({"type": "one_of", "texts": ["bug"]}, "```\nbug\n```", True),
        ({"type": "one_of", "texts": ["bug"]}, "not a bug", False),
        ({"type": "contains", "texts": ["port 80"]}, "port 8080", False),
        ({"type": "contains", "texts": ["C++"]}, "uses c++.", True),
    ],
)
def test_other_checks(files, spec, text, ok):
    assert passes(files, spec, text) == ok


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("```Python\ndef f(): return 1\n```", True),
        ("```python title=x\ndef f(): return 1\n```", True),
        ("~~~python3\ndef f(): return 1\n~~~", True),
        ("```bash\npip list\n```\n```python\ndef f(): return 1\n```", True),
        ("```python\nprint('\u2192')\ndef f(): return 1\n```", True),
        ("```python\ndef f(): return 1\nif __name__ == '__main__': raise SystemExit(1)\n```", True),
        ("```python\nfrom dataclasses import dataclass\n@dataclass\nclass A:\n    x: int\n"
         "def f(): return A(1).x\n```", True),
        ("```python\ndef f(): return 1\nimport os\nos._exit(3)\n```", False),
        ("```python\ndef f(): return 1\n```\n```python\nf()\n```", False),
        ("no code", False),
    ],
)  # fmt: skip
def test_python_answers(files, text, ok):
    assert passes(files, {"type": "python", "tests": "assert f() == 1"}, text) == ok


CHILD = (
    "import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', 'import time; time.sleep(6)'])"
)


def test_a_child_process_does_not_hold_up_the_check(files, monkeypatch):
    monkeypatch.setattr("penny_router.checks.CODE_SECONDS", 1)
    spec = {"type": "python", "tests": "assert True"}
    t0 = time.monotonic()
    assert passes(files, spec, f"```python\n{CHILD}\n```")
    assert not passes(files, spec, f"```python\n{CHILD}\nwhile True: pass\n```")
    assert time.monotonic() - t0 < 5


def test_a_crashing_check_fails_the_answer_not_the_turn(make):
    async def boom(text):
        raise RuntimeError("bug")

    engine = make(FakeBackend(lambda m, r: say("x")))
    r = run(engine.work(Task("a", "p", check=Check("x", "rule", boom)), "auto"))
    assert not r.ok
    assert "bug" in r.why


@pytest.mark.parametrize(
    "name",
    [".env", "prod.env", "env.local", "server.pem", "key.pem.bak", "tls.key", "a.pfx", "a.p12",
     "app.jks", "id_rsa", "id_ecdsa", "id_ed25519.old", "my-credentials.json", "client_secret.json",
     "passwords.txt", "token.json", "service-account.json", "terraform.tfstate", "kubeconfig",
     ".netrc", ".npmrc", ".pypirc", ".pgpass", ".htpasswd", ".kube/config", ".ssh/x", ".aws/x",
     ".docker/config.json", ".git/config", "node_modules/x.js"],
)  # fmt: skip
def test_secrets_and_generated_files_stay_closed(tmp_path, name):
    p = tmp_path / name
    p.parent.mkdir(exist_ok=True)
    p.write_text("TOPSECRET", encoding="utf-8")
    f = Files(tmp_path)
    with pytest.raises(ToolError, match="blocked"):
        f.read_file(name)
    assert f.search("TOPSECRET") == "no matches"
    assert f.list_files() == "no files"


@pytest.mark.parametrize("path", [r"\\host\share\x", "//host/share/x"])
def test_network_paths_are_refused_before_they_are_opened(tmp_path, monkeypatch, path):
    f = Files(tmp_path)
    monkeypatch.setattr(files_module.Path, "resolve", lambda *a, **k: pytest.fail("opened"))
    with pytest.raises(ToolError, match="network"):
        f.read_file(path)


@pytest.mark.skipif(sys.platform != "win32", reason="junctions exist on Windows only")
def test_a_junction_cannot_lead_outside(tmp_path):
    outside, root = tmp_path / "outside", tmp_path / "root"
    outside.mkdir()
    root.mkdir()
    (outside / "x.txt").write_text("PRIVATE", encoding="utf-8")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "j"), str(outside)], check=True,
                   capture_output=True)  # fmt: skip
    f = Files(root)
    with pytest.raises(ToolError, match="outside"):
        f.read_file("j/x.txt")
    assert f.search("PRIVATE") == "no matches"


def test_search_respects_folder_glob_and_limits(tmp_path, monkeypatch):
    for name in ("a/x.py", "a/x.txt", "b/x.py"):
        p = tmp_path / name
        p.parent.mkdir(exist_ok=True)
        p.write_text("needle\n" * 3, encoding="utf-8")
    f = Files(tmp_path)
    assert f.search("needle", "a", "*.py").count("a/x.py") == 3
    assert "x.txt" not in f.search("needle", "a", "*.py")
    assert "b/x.py" not in f.search("needle", "a", "*.py")
    monkeypatch.setattr(files_module, "MAX_HITS", 2)
    assert "too many" in f.search("needle")
    monkeypatch.setattr(files_module, "SEARCH_SECONDS", -1)
    assert "too long" in f.search("needle")
    monkeypatch.setattr(files_module, "MAX_FILE", 5)
    with pytest.raises(ToolError, match="larger"):
        f.read_file("a/x.py")


@pytest.mark.parametrize(
    ("content", "key"),
    [
        (b"PENNY_API_KEY=abc", "abc"),
        (b"export PENNY_API_KEY='abc'\r\n", "abc"),
        (b"PENNY_API_KEY=abc # mine", "abc"),
        ("# caf\u00e9\nPENNY_API_KEY=abc".encode("cp1252"), "abc"),
        (b"ANTHROPIC_API_KEY=abc", None),
        ("PENNY_API_KEY=abc".encode("utf-16"), None),
    ],
)
def test_key_file(tmp_path, monkeypatch, content, key):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PENNY_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "other")
    (tmp_path / ".env").write_bytes(content)
    if key:
        assert cli.api_key() == key
    else:
        with pytest.raises(SystemExit):
            cli.api_key()


class Streams(FakeBackend):
    async def available(self):
        return {m.id for m in MODELS}

    async def send(self, model, req, on_text=None):
        reply = await super().send(model, req)
        if on_text:
            on_text(reply.text)
        return reply


@pytest.fixture
def penny(tmp_path, monkeypatch, capsys):
    """Runs the command line with a fake backend. Returns (exit code, output, requests)."""
    monkeypatch.setattr(cli, "HOME", tmp_path / "home")
    monkeypatch.setattr(cli, "HISTORY", tmp_path / "home" / "h.db")
    monkeypatch.setattr(cli, "CHANGES", tmp_path / "home" / "c.db")
    monkeypatch.setenv("PENNY_API_KEY", "k")
    monkeypatch.chdir(tmp_path)

    def go(*args, answer=lambda m, r: say("hello")):
        fake = Streams(answer)
        monkeypatch.setattr(cli, "AnthropicBackend", lambda key: fake)
        monkeypatch.setattr(sys, "argv", ["penny", *args])
        with pytest.raises(SystemExit) as e:
            cli.main()
        return e.value.code, "".join(capsys.readouterr()), fake.sent

    return go


def test_run_answers_and_reports_the_cost(penny):
    code, out, sent = penny("run", "hi", "--budget", "0.5")
    assert not code
    assert "hello" in out
    assert "of $0.50" in out
    assert len(sent) == 1


@pytest.mark.parametrize("flag", [True, False])
def test_code_checks_are_offered_only_with_the_flag(penny, flag):
    _, _, sent = penny("run", "hi", *(["--run-code"] if flag else []))
    delegate = next(t for t in sent[0][1].tools if t["name"] == "delegate")
    check = delegate["input_schema"]["properties"]["tasks"]["items"]["properties"]["check"]
    assert ("python" in check["properties"]["type"]["enum"]) == flag


def test_too_small_a_budget_is_an_error(penny):
    code, _, sent = penny("run", "hi", "--budget", "0.0001")
    assert code
    assert not sent


def test_wrong_folder_is_an_error(penny):
    assert "no folder" in str(penny("run", "hi", "--root", "nope")[0])


def test_history_with_a_retired_model_and_a_broken_history(penny):
    h = History(cli.HISTORY)
    h.add(Row("find", "claude-gone-1", "json", PASSED, 0.1, 1))
    h.close()
    code, out, _ = penny("history")
    assert not code
    assert "claude-gone-1" in out
    assert not penny("learned")[0]
    cli.HISTORY.write_bytes(b"not a database, but long enough to be read as one" * 50)
    assert "Cannot use the files in" in str(penny("history")[0])


def test_probe_repeats_and_records(penny):
    _, _, sent = penny("probe", "haiku", "--repeat", "2")
    assert len(sent) == 6
    assert all(r.failed == 2 and r.passed == 0 for r in History(cli.HISTORY).records())
    assert {m for m, _ in sent} == {find("haiku")}


@pytest.mark.parametrize("effort", ["low", "high"])
def test_effort_reaches_the_coordinator(penny, effort):
    _, _, sent = penny("run", "hi", "--effort", effort)
    assert sent[0][1].effort == effort


def writing(path="new.txt"):
    steps = iter([call("write_file", {"path": path, "content": "hi\n"}), say("done")])
    return lambda m, r: next(steps)


def test_files_change_only_with_permission(penny, tmp_path):
    code, out, _ = penny("run", "go", answer=writing())  # nobody there to ask
    assert (code, (tmp_path / "new.txt").exists()) == (0, False)
    assert "--yes" in out
    assert "changing new.txt (+1 -0)" in penny("run", "go", "--yes", answer=writing())[1]
    assert (tmp_path / "new.txt").read_text(encoding="utf-8") == "hi\n"
    out = penny("changes")[1]
    assert "applied" in out and "declined" in out
    _, _, sent = penny("run", "go", "--read-only")
    assert not {"write_file", "edit_file"} & {t["name"] for t in sent[0][1].tools}


def test_there_is_no_spending_limit_unless_asked_for(penny):
    assert " of $" not in penny("run", "go")[1]
    assert "of $0.5" in penny("run", "go", "--budget", "0.50")[1]


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("run", "hi", "--model", "gpt"), "unknown model"),
        (("run", " "), "empty"),
        (("run", "hi", "--budget", "0,50"), "for example"),
        (("--version",), "penny-router 0"),
    ],
)
def test_mistakes_are_explained_before_the_key_is_needed(penny, monkeypatch, args, says):
    monkeypatch.setattr(cli, "api_key", lambda: pytest.fail("looked for the key"))
    code, out, _ = penny(*args)
    assert says in f"{code} {out}"


def test_the_key_can_be_in_the_home_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("PENNY_API_KEY", raising=False)
    monkeypatch.setattr(cli, "HOME", tmp_path / "home")
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / ".env").write_text("PENNY_API_KEY=abc", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert cli.api_key() == "abc"


def test_the_sdk_is_loaded_only_when_needed():
    code = "import sys, penny_router.cli; sys.exit('anthropic' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_a_long_answer_without_spaces_does_not_stall_the_citation_check(files):
    def seconds(size):
        began = time.perf_counter()
        assert not passes(files, {"type": "cites"}, "a" * size)
        return time.perf_counter() - began

    # Four times the text may take about four times as long, not sixteen times.
    assert min(seconds(20_000) for _ in range(3)) < 9 * min(seconds(5_000) for _ in range(3))
