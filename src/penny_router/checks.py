"""Automatic checks on a worker's answer. Each returns None, or the reason the answer failed."""

import asyncio
import json
import os
import re
import secrets
import shutil
import signal
import sys
import tempfile
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .files import Files, ToolError

# path:12, then the quoted code. Markdown and a separator may stand in between.
CITE = re.compile(
    r"(\S{1,300}?):(\d{1,7})\b(?:[`*)\]]*\s*[:|\u2013\u2014-]?\s*(`{1,3})(.+?)\3(?!`))?"
)
PROOF = ("twice", "python")  # these say something about the content, the others about the form
FENCE = re.compile(r"^(```|~~~)[ \t]*(\w*)[^\n]*\n(.*?)^\1[ \t]*$", re.DOTALL | re.MULTILINE)
CODE_SECONDS = 10

SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": (
        "How to check the answer automatically. If it fails, the task is retried on a stronger "
        "model. json: valid JSON, where every object has `keys` and a list has `count` items. "
        "one_of: exactly one of `texts`. contains: all of `texts` appear. cites: at least `count` "
        "references written path:line: `code`, all matching the files."
    ),
    "properties": {
        "type": {"type": "string", "enum": ["json", "one_of", "contains", "cites"]},
        "keys": {"type": "array", "items": {"type": "string"}},
        "texts": {"type": "array", "items": {"type": "string"}},
        "count": {"type": "integer"},
    },
    "required": ["type"],
}


def schema(run_code: bool) -> dict[str, Any]:
    if not run_code:
        return SCHEMA
    props = SCHEMA["properties"]
    return {
        **SCHEMA,
        "description": SCHEMA["description"]
        + " python: the answer's code block runs, followed by the assert statements in `tests`.",
        "properties": {
            **props,
            "type": {"type": "string", "enum": [*props["type"]["enum"], "python"]},
            "tests": {"type": "string"},
        },
    }


@dataclass(frozen=True)
class Check:
    kind: str
    rule: str  # told to the worker
    run: Callable[[str], Awaitable[str | None]]


def _strings(spec: dict[str, Any], name: str) -> list[str]:
    value = spec.get(name) or []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ToolError(f"check: {name} must be a list of texts")
    return value


def without_fence(text: str) -> str:
    match = FENCE.fullmatch(text.strip())
    return match[3].rstrip("\n") if match else text


def value_of(text: str) -> Any:
    """The answer as data if it is JSON, otherwise as plain text."""
    blocks = FENCE.findall(text)
    inner = (blocks[0][2] if len(blocks) == 1 else text).strip()
    try:
        return json.loads(inner, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return inner


def same_form(text: str, keys: tuple[str, ...] = ()) -> str:
    """Equal for two answers that say the same: key order, 3 or 3.0, case and spacing aside.

    Quotes, emphasis and a full stop are ignored around a plain text answer only. Inside JSON they
    belong to the value. With `keys`, only these fields of a JSON object, or of each object in a
    list, are compared, and "60" is 60 there: remarks are never worded the same twice.
    """

    def plain(x: Any) -> Any:
        if isinstance(x, dict):
            return {k: plain(v) for k, v in x.items()}
        if isinstance(x, list):
            return [plain(v) for v in x]
        if isinstance(x, str):
            return " ".join(x.split()).casefold()
        return float(x) if type(x) is int and abs(x) < 2**53 else x

    def exact(x: Any) -> Any:
        if not isinstance(x, dict):
            return x
        out = {k: x.get(k) for k in keys}
        for k, v in out.items():
            if isinstance(v, str):
                with suppress(ValueError):
                    out[k] = float(v)
                if v in ("", "none", "null"):
                    out[k] = None
        return out

    value = plain(value_of(text))
    if keys:
        value = [exact(x) for x in value] if isinstance(value, list) else exact(value)
    if isinstance(value, str):
        marks = "`*\"' "
        value = re.sub(r"(?<=[\w`*\"'])\.$", "", value.strip(marks)).strip(marks)
        with suppress(ValueError):  # "**42**" is the number too
            value = float(value)
    return json.dumps(value, sort_keys=True)


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def check_json(text: str, keys: list[str], count: int | None) -> str | None:
    blocks = FENCE.findall(text)
    if len(blocks) == 1:
        text = blocks[0][2]
    try:
        data = json.loads(text, parse_constant=_no_constant)
    except (ValueError, RecursionError) as e:
        return f"not valid JSON: {e}"
    if not isinstance(data, dict | list):
        return "expected a JSON object or list"
    if count is not None and (not isinstance(data, list) or len(data) != count):
        return f"expected a list of {count} items"
    if keys and data == [] and count is None:
        return "the list is empty"
    for item in data if isinstance(data, list) else [data]:
        missing = [k for k in keys if not isinstance(item, dict) or k not in item]
        if missing:
            return f"missing keys: {', '.join(missing)}"
    return None


def _has(text: str, wanted: str) -> bool:
    """Whether `wanted` appears, not merely as part of a longer word or number."""
    before = r"(?<!\w)" if wanted[:1].isalnum() else ""
    after = r"(?!\w)" if wanted[-1:].isalnum() else ""
    return re.search(before + re.escape(wanted) + after, text, re.IGNORECASE) is not None


def _cited_file(before: str, name: str, files: Files) -> tuple[str, list[str]] | str:
    """The cited path with its lines, or why it cannot be read. Paths may contain spaces."""
    words = [*before.rpartition("\n")[2].split(" ")[-6:-1], name]
    problem = ""
    for n in range(len(words)):
        path = " ".join(words[-n - 1 :]).lstrip("`*(<\"'").removeprefix("./")
        try:
            return path, files.lines(path)
        except (ToolError, OSError, ValueError) as e:
            problem = problem or str(e)
    return problem


def check_cites(text: str, files: Files, count: int) -> str | None:
    """References with a quote must match the file. Those without are not counted."""
    good = set()
    for m in CITE.finditer(text):
        name, number, _, code = m.groups()
        found = _cited_file(text[: m.start()], name, files)
        if isinstance(found, str):
            if code:
                return f"{name}:{number}: {found}"
            continue  # a URL, a time or a port, for example
        path, rows = found
        if not 1 <= int(number) <= len(rows):
            return f"{path}:{number} does not exist, the file has {len(rows)} lines"
        if code:
            row, code = rows[int(number) - 1].strip(), code.strip()
            if code != row and (len(code) < 3 or code not in row):
                return f"{path}:{number} does not contain `{code}`"
            good.add((path, int(number)))
    if len(good) < count:
        return f"{len(good)} references with matching code, expected at least {count}"
    return None


async def _stop(process: asyncio.subprocess.Process) -> None:
    """End the process and what it started."""
    if sys.platform == "win32":
        if process.returncode is None:
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/F", "/T", "/PID", str(process.pid),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )  # fmt: skip
            await killer.wait()
    else:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


async def check_python(text: str, tests: str) -> str | None:
    """Run the answer in a separate process. This limits accidents; it is not a sandbox."""
    fenced = [(lang.lower(), code) for _, lang, code in FENCE.findall(text)]
    blocks = [c for lang, c in fenced if lang in ("python", "python3", "py")]
    blocks = blocks or [c for lang, c in fenced if not lang]
    if len(blocks) != 1:
        return f"expected one Python code block, found {len(blocks)}"
    done = secrets.token_hex(8)  # proves the tests were reached, even if the code exits early
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP")}
    folder = Path(tempfile.mkdtemp())
    out, err = folder / "out", folder / "err"  # files, as a pipe stays open while a child lives
    try:
        (folder / "answer.py").write_text(blocks[0], encoding="utf-8")
        (folder / "run.py").write_text(
            f"import sys\nsys.path.insert(0, {str(folder)!r})\nimport answer\n"
            f"exec(compile({tests!r}, 'tests', 'exec'), vars(answer))\nprint('\\n{done}')\n",
            encoding="utf-8",
        )
        with out.open("wb") as o, err.open("wb") as e:
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-X", "utf8", str(folder / "run.py"), cwd=folder, env=env,
                stdin=asyncio.subprocess.DEVNULL, stdout=o, stderr=e,
                start_new_session=sys.platform != "win32",
            )  # fmt: skip
            try:
                await asyncio.wait_for(process.wait(), CODE_SECONDS)
            except TimeoutError:
                return f"the code did not finish within {CODE_SECONDS} seconds"
            finally:
                await _stop(process)
        if process.returncode == 0 and _tail(out).split()[-1:] == [done]:
            return None
        lines = [x.strip() for x in _tail(err).strip().splitlines()[-3:]]
        return "tests failed: " + (" | ".join(lines) or "stopped before the tests")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _tail(path: Path) -> str:
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - 4_000))
        return f.read().decode(errors="replace")


def parse_check(spec: Any, files: Files, run_code: bool) -> Check:
    if not isinstance(spec, dict):
        raise ToolError("check must be an object")
    kind = spec.get("type")
    count = spec.get("count")
    if count is not None and (type(count) is not int or count < 0):
        raise ToolError("check: count must be a whole number")
    texts = _strings(spec, "texts")

    if kind == "json":
        keys = _strings(spec, "keys")
        rule = "Return only JSON"
        rule += f", a list of {count} items" if count is not None else ""
        rule += f", with the keys {', '.join(keys)}" if keys else ""

        async def run(text: str) -> str | None:
            return check_json(text, keys, count)

    elif kind == "one_of" and texts:
        rule = f"Return only one of: {', '.join(texts)}"

        async def run(text: str) -> str | None:
            blocks = FENCE.findall(text)
            label = blocks[0][2] if len(blocks) == 1 else text
            label = label.strip(" \t\r\n`*_\"'.").casefold()
            ok = label in {t.strip(" `*_\"'.").casefold() for t in texts}
            return None if ok else rule

    elif kind == "contains" and texts:
        rule = f"The answer must contain: {', '.join(texts)}"

        async def run(text: str) -> str | None:
            missing = [t for t in texts if not _has(text, t)]
            return f"missing: {', '.join(missing)}" if missing else None

    elif kind == "cites":
        least = 1 if count is None else count
        rule = (
            f"Give at least {least} references, each written as path:line: `exact code from that "
            "line`, with the path as shown in the file tools"
        )

        async def run(text: str) -> str | None:
            return check_cites(text, files, least)

    elif kind == "python" and run_code:
        tests = spec.get("tests")
        if not isinstance(tests, str) or "assert" not in tests:
            raise ToolError("check: python needs `tests` with assert statements")
        rule = "Return exactly one Python code block, using only the standard library"

        async def run(text: str) -> str | None:
            return await check_python(text, tests)

    else:
        raise ToolError(f"check: cannot use type {kind!r} with these fields")
    return Check(kind, rule, run)
