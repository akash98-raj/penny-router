"""Tools for reading files, confined to one folder."""

import os
import re
import time
from collections.abc import Iterator
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".ssh", ".aws", ".gnupg",
             ".kube", ".docker", ".azure", ".gcloud"}  # fmt: skip
# Blocks the usual places for secrets. It cannot recognise a secret in any other file.
SECRET = (
    ".env*", "*.env", "*.env.*", "env.local", "*.pem*", "*.key", "*.pfx", "*.p12", "*.jks",
    "*.keystore", "*.kdbx", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*credentials*",
    "*secret*", "password*.*", "token.json", "tokens.json", "service-account*", "*.tfstate*",
    "kubeconfig*", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass", ".htpasswd",
    ".dockerconfigjson", ".git-credentials",
)  # fmt: skip
# On Windows these names lead to another file than they seem to.
TRICKY = re.compile(
    r"[:*?\"<>|\x00-\x1f]|[. ]$|^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.IGNORECASE
)
SEARCH_SECONDS = 20
MAX_FILE = 2_000_000
MAX_LINES = 1_500
MAX_CHARS = 120_000
MAX_HITS = 200

_PATH = {"type": "string", "description": "Path relative to the project folder"}
TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_files",
        "description": "List files under a folder, optionally filtered by a glob such as *.py "
        "or src/**/*.py.",
        "input_schema": {
            "type": "object",
            "properties": {"path": _PATH, "glob": {"type": "string"}},
        },
    },
    {
        "name": "read_file",
        "description": f"Read a text file, up to {MAX_LINES} lines from `start` (1-based).",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _PATH,
                "start": {"type": "integer"},
                "lines": {"type": "integer"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "search",
        "description": "Find a literal text (ignoring case) in files, optionally only in those "
        "matching a glob such as *.py or src/**/*.py. Returns path:line: text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "path": _PATH,
                "glob": {"type": "string"},
            },
            "required": ["text"],
        },
    },
]


class ToolError(Exception):
    """Shown to the model so it can correct itself."""


def _pattern(glob: str) -> re.Pattern[str]:
    """The whole path from the root must match; only ** crosses folders."""
    parts = glob.replace("\\", "/").removeprefix("./").split("/")
    out = ""
    for i, part in enumerate(parts):
        end = "" if i == len(parts) - 1 else "/"
        if part == "**":
            out += "(?:[^/]+/)*" if end else ".*"
            continue
        for piece in re.findall(r"\[!?\]?[^\]/]*\]|.", part):
            if len(piece) > 1:
                out += "[" + piece[1:-1].replace("\\", "").replace("!", "^", 1) + "]"
            else:
                out += {"*": "[^/]*", "?": "[^/]"}.get(piece, re.escape(piece))
        out += end
    try:
        return re.compile(out)
    except re.error as e:
        raise ToolError(f"not a valid pattern: {glob}") from e


class Files:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _allowed(self, path: Path) -> bool:
        parts = [p.lower() for p in path.relative_to(self.root).parts]
        return not (
            SKIP_DIRS.intersection(parts) or any(fnmatch(p, s) for p in parts for s in SECRET)
        )

    def _inside(self, path: str) -> Path:
        if path.startswith(("\\\\", "//")):  # looking at it would already contact that computer
            raise ToolError("network paths are not allowed")
        p = (self.root / path).resolve()  # follows links, so they cannot lead outside
        if not p.is_relative_to(self.root):
            raise ToolError(f"{path} is outside the project folder")
        if not self._allowed(p):
            raise ToolError(f"{path} is blocked because it may hold secrets or generated files")
        return p

    def target(self, path: str) -> Path:
        """Where a file may be written. It need not exist yet."""
        p = self._inside(path)
        if any(TRICKY.search(x) for x in re.split(r"[\\/]", path) if x not in ("", ".", "..")):
            raise ToolError(f"{path} is not a usable file name")
        if p == self.root or p.is_dir():
            raise ToolError(f"{path} is a folder")
        if p.exists():
            self._text(p)  # refuses what is not text
        return p

    def _resolve(self, path: str) -> Path:
        p = self._inside(path)
        if not p.exists():
            raise ToolError(f"{path} does not exist")
        return p

    def _walk(self, start: Path, glob: str) -> Iterator[Path]:
        if start.is_file():
            yield start
            return
        # Without a slash the glob is about the name alone, at any depth.
        wanted = _pattern(glob) if "/" in glob or "\\" in glob else None
        for folder, dirs, names in os.walk(start):
            dirs[:] = sorted(d for d in dirs if d.lower() not in SKIP_DIRS)
            for name in sorted(names):
                p = Path(folder, name)
                if wanted is None:
                    if not fnmatch(name, glob):
                        continue
                elif not (
                    wanted.fullmatch(self._name(p))
                    or wanted.fullmatch(p.relative_to(start).as_posix())
                ):
                    continue
                real = p.resolve()
                if real.is_relative_to(self.root) and self._allowed(p) and self._allowed(real):
                    yield p

    def _text(self, p: Path) -> str:
        if not p.is_file():
            raise ToolError(f"{p.name} is not a file")
        if p.stat().st_size > MAX_FILE:
            raise ToolError(f"{p.name} is larger than {MAX_FILE // 1_000_000} MB")
        data = p.read_bytes()
        if b"\0" in data[:8_000]:
            raise ToolError(f"{p.name} is not a text file")
        return data.decode("utf-8-sig", errors="replace")

    def lines(self, path: str) -> list[str]:
        return self._text(self._resolve(path)).splitlines()

    def match(self, pattern: str) -> list[str]:
        """Paths of the readable files that match a pattern such as logs/*.txt or src/**/*.py."""
        wanted = _pattern(pattern)
        names = [self._name(p) for p in self._walk(self.root, "*")]
        return [n for n in names if wanted.fullmatch(n)]

    def _name(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def list_files(self, path: str = ".", glob: str = "*") -> str:
        names = [self._name(p) for p in self._walk(self._resolve(path), glob)]
        more = f"\n... and {len(names) - 500} more" if len(names) > 500 else ""
        return "\n".join(names[:500]) + more or "no files"

    def read_file(self, path: str, start: int = 1, lines: int = MAX_LINES) -> str:
        rows = self.lines(path)
        first = max(start, 1)
        last = min(first - 1 + max(1, min(lines, MAX_LINES)), len(rows))
        shown: list[str] = []
        size = -1  # no line break before the first line
        for i in range(first, last + 1):
            row = f"{i}\t{rows[i - 1]}"
            size += len(row) + 1
            if size > MAX_CHARS:  # only whole lines, so that reading on misses nothing
                if shown:
                    last = i - 1
                    shown.append(f"[cut: text too long, continue with start={i}]")
                else:
                    last = i
                    more = f", continue with start={i + 1}" if i < len(rows) else ""
                    shown = [
                        row[:MAX_CHARS],
                        f"[cut: line {i} is too long, this is its start{more}]",
                    ]
                break
            shown.append(row)
        body = "\n".join(shown)
        return f"{path}: lines {first}-{last} of {len(rows)}\n{body}"

    def search(self, text: str, path: str = ".", glob: str = "*") -> str:
        if not text:
            raise ToolError("text must not be empty")
        hits: list[str] = []
        end = time.monotonic() + SEARCH_SECONDS
        for p in self._walk(self._resolve(path), glob):
            if time.monotonic() > end:
                hits.append("[stopped: took too long, search a smaller folder]")
                break
            try:
                rows = self._text(p).splitlines()
            except (ToolError, OSError):
                continue
            for i, row in enumerate(rows, 1):
                if text.lower() in row.lower():
                    hits.append(f"{self._name(p)}:{i}: {row.strip()[:200]}")
                    if len(hits) >= MAX_HITS:
                        return "\n".join([*hits, "[stopped: too many matches]"])
        return "\n".join(hits) or "no matches"

    def run(self, name: str, args: dict[str, Any]) -> str:
        tool = {"list_files": self.list_files, "read_file": self.read_file, "search": self.search}
        if name not in tool:
            raise ToolError(f"unknown tool {name}")
        try:
            return tool[name](**args)
        except (TypeError, ValueError, AttributeError) as e:
            raise ToolError(f"bad arguments for {name}: {e}") from e
        except OSError as e:
            raise ToolError(f"could not read: {e.strerror}") from e
