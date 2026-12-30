"""The interactive chat and its commands, and Ctrl+C."""

import os
import signal
import sqlite3
import sys
import time

import pytest
from conftest import FakeBackend, call, say

from penny_router import cli
from penny_router.catalog import MODELS
from penny_router.changes import NO, YES, Change


class Streams(FakeBackend):
    async def available(self):
        return {m.id for m in MODELS}

    async def send(self, model, req, on_text=None):
        reply = await super().send(model, req)
        if on_text:
            on_text(reply.text)
        return reply


@pytest.fixture
def chat(tmp_path, monkeypatch, capsys):
    """Types lines into `penny chat`. Exceptions are raised. Returns (exit code, output)."""
    for name, value in (("HOME", ""), ("HISTORY", "h.db"), ("CHANGES", "c.db")):
        monkeypatch.setattr(cli, name, tmp_path / "home" / value)
    monkeypatch.setenv("PENNY_API_KEY", "k")
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)

    def go(*lines, args=(), answer=lambda m, r: say("hello")):
        typed = iter(lines)

        def read(prompt=""):
            line = next(typed, EOFError())
            if isinstance(line, BaseException):
                raise line
            return line

        monkeypatch.setattr("builtins.input", read)
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
        monkeypatch.setattr(cli, "AnthropicBackend", lambda key: Streams(answer))
        monkeypatch.setattr(sys, "argv", ["penny", "chat", *args])
        with pytest.raises(SystemExit) as e:
            cli.main()
        return e.value.code, "".join(capsys.readouterr())

    return go


def write_then(path, content="hi\n"):
    steps = iter([call("write_file", {"path": path, "content": content}), say("done")])
    return lambda m, r: next(steps)


def test_commands(chat):
    code, out = chat(
        "/help", "/model sonnet", "/model gpt", "/fanout all", "/fanout x", "/solo", "/solo",
        "/budget 0.5", "/budget x", "/budget off", "/bad nothing", "/cost", "/clear", "",
        "hi", "/quit",
        "never read",
    )  # fmt: skip
    assert not code
    for text in (
        "/undo [FILE]", "coordinator: sonnet", "unknown model 'gpt'", "fan-out: all",
        "cannot do '/fanout x'", "delegation off", "delegation on", "of $0.50", "above 0",
        "no answered task called 'nothing'", "hello", "forgotten",
    ):  # fmt: skip
        assert text in out
    assert "sonnet-5-6" in out  # in the cost report that ends the session


def test_undo_the_latest_change_or_one_file(chat, tmp_path):
    steps = iter(
        [call("write_file", {"path": p, "content": "hi\n"}) for p in ("a.txt", "b.txt", "c.txt")]
        + [say("done")]
    )
    _, out = chat("go", "y", "yes", "a", "/undo a.txt", "/undo", answer=lambda m, r: next(steps))
    assert "deleted a.txt" in out and "deleted c.txt" in out
    assert [p.name for p in (tmp_path / "project").iterdir()] == ["b.txt"]
    assert "read only" in chat("/undo", args=["--read-only"])[1]


def test_ctrl_c_at_the_prompt_still_shows_the_cost(chat):
    code, out = chat("hi", KeyboardInterrupt())
    assert not code
    assert "spent $" in out


def test_ctrl_c_stops_the_answer_but_not_the_chat(chat):
    calls = []

    def answer(m, r):
        calls.append(r)
        if len(calls) == 1:
            signal.raise_signal(signal.SIGINT)
            return call("list_files", {})
        return say("second answer")

    before = signal.getsignal(signal.SIGINT)
    code, out = chat("one", "two", answer=answer)
    assert not code
    assert "Stopped." in out and "second answer" in out
    assert "one" not in str(calls[-1].messages)  # the unfinished turn was taken back
    assert signal.getsignal(signal.SIGINT) == before


def test_ctrl_c_at_a_question_writes_nothing(chat, tmp_path, monkeypatch):
    lines = iter(["go"])

    def read(prompt=""):
        if "apply?" in prompt:
            # As from a terminal: the main thread gets it, not the one that waits for an answer.
            if sys.platform == "win32":
                signal.raise_signal(signal.SIGINT)
            else:
                os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.3)  # nobody types faster than that
            return "yes"
        return next(lines, "/quit")

    # The first `chat` call installs its own input, so replace it when the question appears.
    monkeypatch.setattr(cli, "input", read, raising=False)
    code, out = chat(answer=write_then("new.txt"))
    assert not code
    assert "Stopped." in out
    assert not (tmp_path / "project" / "new.txt").exists()


def test_a_second_ctrl_c_ends_the_program(chat):
    def answer(m, r):
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGINT)
        return call("list_files", {})

    code, out = chat("one", "two", answer=answer)
    assert code == 130
    assert "spent $" in out


def test_answers_cannot_control_the_terminal(chat):
    text = "a\x1b]0;title\x07b\x9b2J\u202ec\ttab \N{WOMAN}\u200d\N{PERSONAL COMPUTER}\n"
    out = chat("hi", answer=lambda m, r: say(text))[1]
    assert "a]0;titleb2Jc\ttab \N{WOMAN}\u200d\N{PERSONAL COMPUTER}\n" in out


def test_a_database_error_does_not_end_the_chat(chat, monkeypatch):
    def broken(*_, **__):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(cli.Changes, "undo", broken)
    monkeypatch.setattr(cli.Changes, "write", broken)
    code, out = chat("/undo", "go", "/help", answer=write_then("a.txt"))
    assert not code
    assert "Stopped: database is locked" in out and "/fanout MODE" in out


@pytest.mark.parametrize(
    ("typed", "stopped", "want"),
    [(["", "maybe", "Y"], False, YES), ([""], True, NO), (["y"], True, NO), ([], False, NO)],
)
def test_the_question(monkeypatch, typed, stopped, want):
    answers = iter(typed)

    def read(prompt):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError from None

    monkeypatch.setattr("builtins.input", read)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    assert cli.ask(Change("a", None, b"x\n"), lambda: stopped) == want


def test_batch_mode_wraps_only_when_asked(chat, monkeypatch):
    from penny_router import batch

    used = []
    monkeypatch.setattr(batch, "BatchBackend", lambda inner, **_: used.append(inner) or inner)
    chat("hi")
    assert not used
    chat("hi", args=["--batch"])
    assert len(used) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows protects the home folder itself")
def test_the_folder_with_copies_is_private(chat, tmp_path):
    chat("hi")
    assert (tmp_path / "home").stat().st_mode & 0o777 == 0o700
