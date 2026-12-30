"""Command line: penny chat | run | models | probe | history | learned | changes."""

import argparse
import asyncio
import io
import os
import re
import signal
import sqlite3
import sys
import time
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from importlib.metadata import version
from pathlib import Path

from .backend import AnthropicBackend, Backend, CallFailed
from .budget import NO_CAP, BudgetExceeded, Ledger
from .catalog import MODELS, find
from .changes import ALL, AUTO, NO, YES, Change, Changes, clean
from .chat import MAX_FILES, Chat
from .engine import Engine, Result
from .files import Files, ToolError
from .history import History
from .lanes import MODES, Lanes
from .learn import Learner
from .probe import probe

HOME = Path.home() / ".penny-router"
HISTORY = HOME / "history.db"
CHANGES = HOME / "changes.db"

HELP = """/model NAME     switch the coordinator (see: penny models)
/fanout MODE    learn, cheap, auto or all
/solo           turn delegation off or on
/undo [FILE]    take back the latest change, or the latest one to this file
/budget AMOUNT  stop at this spending from now on, or: /budget off
/cost           show what was spent
/clear          forget the conversation: saves tokens when you change the subject
/bad TASK       a worker's answer was wrong: the router learns from it
/quit

Ctrl+C stops an answer, a second one ends penny."""

# Control characters could retitle the window, move the cursor or reorder the text. Unlike `clean`,
# this keeps everything that is normal in an answer, such as tabs and joined emoji.
UNSAFE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def dollars(text: str) -> Decimal:
    try:
        value = Decimal(text.removeprefix("$"))
    except InvalidOperation:
        value = Decimal(0)
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("must be an amount above 0, for example 0.50")
    return value


def api_key() -> str:
    """From the environment, else from .env in this folder, else from the one in the home folder."""
    key = os.environ.get("PENNY_API_KEY", "")
    for env in (Path(".env"), HOME / ".env"):
        if key or not env.is_file():
            continue
        for line in env.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            name, _, value = line.strip().removeprefix("export ").partition("=")
            value = value.split(" #")[0]
            if name.strip() == "PENNY_API_KEY":
                key = value.strip().strip("\"'")
    if not key:
        sys.exit(f"No API key. Set PENNY_API_KEY, or put it in .env here or in {HOME}.")
    return key


def show(text: str) -> None:
    print(UNSAFE.sub("", text), end="", flush=True)


def note(text: str) -> None:
    print(f"  · {UNSAFE.sub('', text)}", file=sys.stderr, flush=True)


def show_result(r: Result) -> None:
    route = " > ".join(m.alias for m in r.tried) or "not started"
    state = {
        "passed": "check passed",
        "unchecked": "not checked",
        "partial": "only partly read",
    }.get(r.outcome, "")
    note(f"{r.id}: {route} ${r.cost:.4f} {state if r.ok else f'FAILED {r.why[:200]}'}")


def spending(ledger: Ledger) -> str:
    cap = ledger.cap
    if not cap.is_finite():
        return f"${ledger.spent:.4f}"
    return f"${ledger.spent:.4f} of ${cap:.{2 if cap == round(cap, 2) else 4}f}"


def cost_report(ledger: Ledger) -> str:
    rows = [f"{'role':<12}{'model':<20}{'calls':>6}{'input':>10}{'output':>9}{'cost':>10}"]
    for (role, model), x in sorted(ledger.lines.items()):
        rows.append(
            f"{role:<12}{model.removeprefix('claude-'):<20}{x.calls:>6}{x.usage.prompt:>10}"
            f"{x.usage.output:>9}{f'${x.cost:.4f}':>10}"
        )
    rows.append(f"spent {spending(ledger)}")
    if any(x.unknown for x in ledger.lines.values()):
        rows.append("interrupted calls are counted at their worst case")
    return "\n".join(rows)


def ask(change: Change, stopped: Callable[[], bool] = lambda: False) -> str:
    """Show a change and wait for the user's decision. Runs in a thread, so after Ctrl+C it is
    still here: `stopped` tells it to give up."""
    added, removed = change.counts()
    what = "new file" if change.before is None else "change"
    print(f"\n\n{what}: {clean(change.path)} (+{added} -{removed})\n{change.diff()}")
    if not sys.stdin.isatty():
        note("declined, as nobody can be asked here: use --yes to allow changes")
        return NO
    while True:
        try:
            answer = input("apply? [y]es, [n]o, [a]ll from now on> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = "no"
            time.sleep(0.2)
        if not answer:  # on Windows, Ctrl+C also ends the input, a moment before it is noticed
            time.sleep(0.2)
        if stopped():
            return NO
        for word in (YES, NO, ALL):
            if answer and word.startswith(answer):
                return word


def announce(change: Change) -> str:
    """With --yes: only say what is changed."""
    added, removed = change.counts()
    note(f"changing {change.path} (+{added} -{removed})")
    return AUTO


async def build(args: argparse.Namespace) -> Engine:
    backend: Backend = AnthropicBackend(api_key())
    per_lane = args.per_lane
    if getattr(args, "batch", False):
        from .batch import BatchBackend

        backend, per_lane = BatchBackend(backend, log=note), MAX_FILES  # all in one batch
    # The folder keeps copies of changed files, perhaps the API key: nobody else should read it.
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix":
        HOME.chmod(0o700)
    lanes = Lanes(await backend.available(), per_lane)
    return Engine(
        backend,
        Ledger(args.budget),
        lanes,
        Files(Path(args.root)),
        Learner(History(HISTORY)),
        log=note,
    )


class Leave(Exception):
    """Ctrl+C was pressed twice."""


async def turn(chat: Chat, text: str) -> int:
    """Answer one message and return an exit code. Ctrl+C ends only the answer."""
    job = asyncio.create_task(chat.ask(text))
    loop = asyncio.get_running_loop()
    pressed = 0

    def stop(*_: object) -> None:
        nonlocal pressed
        pressed += 1
        if chat.changes:  # at once: a thread may be about to write
            chat.changes.interrupted.set()
        loop.call_soon_threadsafe(job.cancel)
        if pressed == 1:  # not printed here, as this may interrupt another print
            loop.call_soon_threadsafe(note, "stopping; if a question is open, press Enter")

    before = signal.signal(signal.SIGINT, stop)
    try:
        await job
        print(flush=True)  # before the cost table, which goes to stderr
        return 0
    except (BudgetExceeded, CallFailed, ToolError, sqlite3.Error) as e:
        print(f"\nStopped: {UNSAFE.sub('', str(e))}")
        return 1
    except asyncio.CancelledError:
        if not pressed:
            raise
        print("\nStopped.")
        if pressed > 1:
            raise Leave from None
        return 130
    finally:
        signal.signal(signal.SIGINT, before)


def read_line() -> str | None:
    """The user's next message, None at the end. Nothing else runs meanwhile, so this needs no
    thread, which Ctrl+C could not end."""
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        return input("\nyou> ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    finally:
        signal.signal(signal.SIGINT, before)


async def command(chat: Chat, line: str) -> None:
    name, _, value = line.partition(" ")
    value = value.strip()
    ledger = chat.engine.ledger
    if name == "/model":
        chat.model = find(value)
        print(f"coordinator: {chat.model.alias}")
    elif name == "/fanout" and value in MODES:
        chat.mode = value
        print(f"fan-out: {value}")
    elif name == "/solo":
        chat.solo = not chat.solo
        print(f"delegation {'off' if chat.solo else 'on'}")
    elif name == "/budget":
        await ledger.set_cap(NO_CAP if value == "off" else dollars(value))
        print(f"spent {spending(ledger)}")
    elif name == "/undo":
        if chat.changes:
            print(chat.changes.undo(value or None))
        else:
            print("files are read only in this session")
    elif name == "/bad":
        result = chat.done.get(value)
        if not result or not result.row:
            print(f"no answered task called {value!r}; tasks so far: {', '.join(chat.done) or '-'}")
        else:
            chat.engine.learner.judge(result.row, False)
            print(f"noted: {result.model} was wrong on {value}")
    elif name == "/clear":
        chat.clear()
        print("conversation forgotten; files and spending stay as they are")
    elif name == "/cost":
        print(cost_report(ledger))
    elif name == "/help":
        print(HELP)
    else:
        print(f"cannot do {line!r}\n{HELP}")


async def talk(args: argparse.Namespace) -> int:
    model = find(args.model)  # a typing mistake should show before the key is looked up
    if args.command == "run" and not args.prompt.strip():
        sys.exit("the question is empty")
    engine = await build(args)
    changes: Changes | None = None

    def approve(change: Change) -> str:
        if args.yes:
            return announce(change)
        return ask(change, lambda: changes is not None and changes.interrupted.is_set())

    if not args.read_only:
        changes = Changes(engine.files, engine.learner, approve, CHANGES)
    chat = Chat(
        engine,
        model,
        args.fanout,
        args.solo,
        args.run_code,
        args.effort,
        changes,
        show,
        show_result,
    )
    one = args.command == "run"
    try:
        return await turn(chat, args.prompt) if one else await converse(chat)
    except Leave:
        return 130
    finally:  # also after Ctrl+C
        print(cost_report(engine.ledger), file=sys.stderr if one else sys.stdout)


async def converse(chat: Chat) -> int:
    print(f"{chat.model.alias} coordinates, fan-out {chat.mode}. /help shows the commands")
    while (line := read_line()) not in (None, "/quit", "/exit"):
        if line.startswith("/"):
            try:
                await command(chat, line)
            except (KeyError, argparse.ArgumentTypeError, ToolError, sqlite3.Error) as e:
                print(e.args[0])
        elif line:
            await turn(chat, line)
            note(spending(chat.engine.ledger))
    return 0


def list_models() -> int:
    print(f"{'alias':<12}{'tier':<10}{'rate-limit lane':<17}{'in $/M':>8}{'out $/M':>9}")
    for m in MODELS:
        extra = f"  retires {m.retires}" if m.retires else ""
        if m.long_prompt:
            extra += f"  x{m.long_factor} above {m.long_prompt:,} prompt tokens"
        print(f"{m.alias:<12}{m.tier:<10}{m.pool:<17}{m.price_in:>8}{m.price_out:>9}{extra}")
    return 0


def show_history() -> int:
    if not HISTORY.is_file():
        print("no history yet")
        return 0
    print("approved, rejected = judged by you or the coordinator; cost and seconds are per attempt")
    print(f"{'kind':<11}{'model':<12}{'check':<10}{'passed':>7}{'approved':>9}{'failed':>7}{'rejected':>9}"
          f"{'unchecked':>10}{'cost':>10}{'secs':>6}")  # fmt: skip
    names = {m.id: m.alias for m in MODELS}
    for r in History(HISTORY).records():
        name = names.get(r.model, r.model)
        print(
            f"{r.kind:<11}{name:<12}{r.checked_by:<10}{r.passed:>7}{r.approved:>9}{r.failed:>7}"
            f"{r.rejected:>9}{r.unchecked:>10}{f'${r.cost:.5f}':>10}{r.seconds:>6.1f}"
        )
    return 0


def show_learned() -> int:
    if not HISTORY.is_file():
        print("nothing learned yet")
        return 0
    learner = Learner(History(HISTORY))
    seen = learner.summary()
    if not seen:
        print("nothing learned yet: only answers proven right or wrong count")
        return 0
    print(
        "Proven answers only: tests that ran, two attempts that agreed, or a judgment.\n"
        "The newest count most."
    )
    for kind, asked in sorted({(s[0], s[1]) for s in seen}):
        cost, best = learner.ranked(MODELS, kind, asked)[0]
        print(f"\n{kind}, coordinator asks for {asked or '?'}: best start so far {best.alias} "
              f"(expected ${cost:.4f} per task with retries)")  # fmt: skip
        for _, _, alias, tries, rate, price in (s for s in seen if s[:2] == (kind, asked)):
            print(f"  {alias:<11}{tries:>4} first tries, {rate:>4.0%} passed, ${price:.4f} each")
    return 0


def show_changes(args: argparse.Namespace) -> int:
    changes = Changes(Files(Path(args.root)), Learner(History()), ask, CHANGES)
    entries = changes.entries()
    for e in entries:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.at))
        print(f"{when}  {e.state:<9}{f'+{e.added} -{e.removed}':>12}  {e.path}")
    if not entries:
        print("no changes to files in this folder yet")
    return 0


async def run_probe(args: argparse.Namespace) -> int:
    engine = await build(args)
    usable = engine.lanes.models
    wanted = [find(n) for n in args.models] if args.models else usable
    missing = [m.alias for m in (wanted if args.models else MODELS) if m not in usable]
    if missing:
        print(f"not offered to this key: {', '.join(missing)}")
    outcomes = await probe(engine, [m for m in wanted if m in usable], args.repeat)
    print("exact = right and in the requested format; loose = right with extra text around it")
    print(f"{'model':<12}{'exact':>6}{'loose':>6}{'wrong':>6}{'error':>6}{'avg s':>7}{'cost':>10}")
    for m in wanted:
        mine = [o for o in outcomes if o.model == m]
        if mine:
            grades = "".join(
                f"{sum(o.grade == g for o in mine):>6}"
                for g in ("exact", "loose", "wrong", "error")
            )
            cost = f"${sum(o.cost for o in mine):.5f}"
            print(
                f"{m.alias:<12}{grades}{sum(o.seconds for o in mine) / len(mine):>7.1f}{cost:>10}"
            )
    for o in outcomes:
        if o.note:
            print(f"{o.model.alias} {o.case} {o.grade}: {' '.join(o.note.split())[-150:]}")
    print(f"spent {spending(engine.ledger)}")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="penny", description=__doc__)
    p.add_argument("--version", action="version", version=f"penny-router {version('penny-router')}")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("models", help="list models, prices and rate-limit lanes")
    sub.add_parser("history", help="how each model did on each kind of task")
    sub.add_parser("learned", help="what the router has learned so far")
    c = sub.add_parser("changes", help="files changed in a folder")
    c.add_argument("--root", default=".", help="the folder")
    for name, text in (
        ("chat", "interactive chat"),
        ("run", "answer one prompt and exit"),
        ("probe", "send the same small tasks to every model and compare"),
    ):
        c = sub.add_parser(name, help=text)
        c.add_argument("--budget", type=dollars, help="stop at this many USD (default: no limit)")
        c.add_argument("--per-lane", type=int, default=10, choices=range(1, 51), metavar="1-50",
                       help="workers at once per rate-limit lane")  # fmt: skip
        c.add_argument("--root", default=".", help="folder the models may read")
        if name == "probe":
            c.add_argument("models", nargs="*", help="aliases (default: all)")
            c.add_argument("--repeat", type=int, default=1, choices=range(1, 21), metavar="1-20")
            continue
        c.add_argument("--model", default="opus", help="coordinator")
        c.add_argument("--fanout", choices=MODES, default="learn")
        c.add_argument("--effort", choices=("low", "medium", "high"), default="medium",
                       help="how much the coordinator thinks")  # fmt: skip
        c.add_argument("--solo", action="store_true", help="never delegate")
        c.add_argument("--batch", action="store_true",
                       help="workers at half price, but it can take an hour or more")  # fmt: skip
        c.add_argument("--read-only", action="store_true", help="never change files")
        c.add_argument("--yes", action="store_true", help="change files without asking")
        c.add_argument("--run-code", action="store_true",
                       help="let checks run model-written Python on this computer")  # fmt: skip
        if name == "run":
            c.add_argument("prompt")
    return p


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    if isinstance(sys.stdin, io.TextIOWrapper) and not sys.stdin.isatty():
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args()
    if not Path(getattr(args, "root", ".")).is_dir():
        sys.exit(f"--root: there is no folder {args.root}")
    try:
        if args.command == "models":
            code = list_models()
        elif args.command == "learned":
            code = show_learned()
        elif args.command == "history":
            code = show_history()
        elif args.command == "changes":
            code = show_changes(args)
        else:
            code = asyncio.run(run_probe(args) if args.command == "probe" else talk(args))
    except KeyboardInterrupt:
        code = 130
    except CallFailed as e:
        code = f"Stopped: {e}"
    except KeyError as e:
        code = e.args[0]
    except sqlite3.Error as e:
        code = f"Cannot use the files in {HOME}: {e}. Move them away to start new ones."
    sys.exit(code)
