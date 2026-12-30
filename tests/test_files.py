import os

import pytest

from penny_router import files as module
from penny_router.files import TOOLS, Files, ToolError


@pytest.fixture
def files(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("one\nTwo\nthree\n", encoding="utf-8")
    (root / ".env").write_text("KEY=two", encoding="utf-8")
    (root / ".envrc").write_text("two", encoding="utf-8")
    (root / "client_secret.json").write_text("two", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("two", encoding="utf-8")
    (root / "bin.dat").write_bytes(b"\0two")
    (tmp_path / "outside.txt").write_text("two", encoding="utf-8")
    return Files(root)


def test_read_range(files):
    assert files.read_file("src/a.py", 2, 1) == "src/a.py: lines 2-2 of 3\n2\tTwo"


def test_search_and_list_skip_secrets(files):
    assert files.search("two") == "src/a.py:2: Two"
    assert files.list_files() == "bin.dat\nsrc/a.py"


@pytest.mark.parametrize(
    "path",
    [
        "../outside.txt",
        ".env",
        ".ENV",
        ".envrc",
        ".git/config",
        "client_secret.json",
        "bin.dat",
        "nope",
        ".",
    ],
)
def test_blocked_paths(files, path):
    with pytest.raises(ToolError):
        files.read_file(path)


def test_absolute_path_outside_is_blocked(files, tmp_path):
    with pytest.raises(ToolError, match="outside"):
        files.read_file(str(tmp_path / "outside.txt"))


def test_link_leading_outside_is_blocked(files, tmp_path):
    try:
        os.symlink(tmp_path / "outside.txt", files.root / "link.txt")
    except OSError:
        pytest.skip("no permission to create links")
    with pytest.raises(ToolError, match="outside"):
        files.read_file("link.txt")
    assert "link" not in files.search("two")


@pytest.mark.parametrize(
    ("name", "args"),
    [("rm", {}), ("read_file", {}), ("read_file", {"path": 3}), ("search", {"text": ""}),
     ("read_file", {"path": "src/a.py", "start": "x"})],
)  # fmt: skip
def test_bad_calls_become_tool_errors(files, name, args):
    with pytest.raises(ToolError):
        files.run(name, args)


@pytest.mark.parametrize(
    ("glob", "path", "found"),
    [
        ("*.py", ".", "src/a.py\nsrc/deep/b.py"),
        ("**/*.py", ".", "src/a.py\nsrc/deep/b.py"),
        ("src/*.py", ".", "src/a.py"),
        ("src\\*.py", ".", "src/a.py"),
        ("deep/*.py", "src", "src/deep/b.py"),
        ("src/deep/*.py", "src", "src/deep/b.py"),
        ("src/*.py", "src/deep/b.py", "src/deep/b.py"),
    ],
)
def test_globs_with_folders(files, glob, path, found):
    (files.root / "src" / "deep").mkdir()
    (files.root / "src" / "deep" / "b.py").write_text("two", encoding="utf-8")
    assert files.list_files(path, glob) == found
    hits = files.search("two", path, glob).splitlines()
    assert [h.split(":")[0] for h in hits] == found.splitlines()


@pytest.mark.parametrize("tool", ["list_files", "search"])
def test_an_invalid_glob_is_refused_and_the_tools_explain_folders(files, tool):
    args = {"glob": "src/[z-a].py", **({"text": "two"} if tool == "search" else {})}
    with pytest.raises(ToolError, match="not a valid pattern"):
        files.run(tool, args)
    assert "src/**/*.py" in next(t["description"] for t in TOOLS if t["name"] == tool)


def test_a_long_file_is_cut_between_lines(files, monkeypatch):
    monkeypatch.setattr(module, "MAX_CHARS", 13)
    assert files.read_file("src/a.py") == (
        "src/a.py: lines 1-2 of 3\n1\tone\n2\tTwo\n[cut: text too long, continue with start=3]"
    )
    assert files.read_file("src/a.py", 3) == "src/a.py: lines 3-3 of 3\n3\tthree"


def test_a_line_too_long_by_itself_is_shown_in_part(files, monkeypatch):
    monkeypatch.setattr(module, "MAX_CHARS", 4)
    assert files.read_file("src/a.py", 2) == (
        "src/a.py: lines 2-2 of 3\n2\tTw\n[cut: line 2 is too long, this is its start, "
        "continue with start=3]"
    )
    assert files.read_file("src/a.py", 3).endswith(
        "3\tth\n[cut: line 3 is too long, this is its start]"
    )
