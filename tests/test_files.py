import os

import pytest

from penny_router.files import Files, ToolError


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
