"""Tests for ignore_utils module."""

from pathspec import PathSpec
from pathspec.patterns.gitignore.spec import GitIgnoreSpecPattern

import tempfile
from pathlib import Path

from basic_memory.ignore_utils import (
    DEFAULT_IGNORE_PATTERNS,
    get_bmignore_path,
    load_gitignore_patterns,
    should_ignore_path,
    filter_files,
)


def test_get_bmignore_path_honors_basic_memory_config_dir(tmp_path, monkeypatch):
    """Regression guard for #742: .bmignore must follow BASIC_MEMORY_CONFIG_DIR."""
    custom_dir = tmp_path / "instance-y" / "state"
    monkeypatch.setenv("BASIC_MEMORY_CONFIG_DIR", str(custom_dir))

    assert get_bmignore_path() == custom_dir / ".bmignore"


def test_get_bmignore_path_defaults_under_home(tmp_path, monkeypatch):
    """Without BASIC_MEMORY_CONFIG_DIR, .bmignore lives under ~/.basic-memory."""
    monkeypatch.delenv("BASIC_MEMORY_CONFIG_DIR", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    assert get_bmignore_path() == tmp_path / ".basic-memory" / ".bmignore"


def test_load_default_patterns_only(monkeypatch):
    """With no project ignore files, only the global .bmignore defaults apply."""
    # Isolate the global layer so the test does not depend on the host's .bmignore.
    monkeypatch.setattr(
        "basic_memory.ignore_utils.load_bmignore_patterns",
        lambda: list(DEFAULT_IGNORE_PATTERNS),
    )
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        patterns = load_gitignore_patterns(temp_path)

        patterns_list = [p.pattern for p in patterns.patterns]
        assert set(patterns_list) == set(DEFAULT_IGNORE_PATTERNS)


def test_load_patterns_with_gitignore(monkeypatch):
    """Project .gitignore patterns are layered on top of the global defaults."""
    monkeypatch.setattr(
        "basic_memory.ignore_utils.load_bmignore_patterns",
        lambda: list(DEFAULT_IGNORE_PATTERNS),
    )
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        gitignore_content = """
# Python
*.pyc
__pycache__/

# Node
node_modules/
*.log

# Custom
secrets/
temp_*
"""
        (temp_path / ".gitignore").write_text(gitignore_content)
        patterns = load_gitignore_patterns(temp_path)

        patterns_list = [p.pattern for p in patterns.patterns]

        assert set(DEFAULT_IGNORE_PATTERNS).issubset(patterns_list)
        assert "*.pyc" in patterns_list
        assert "__pycache__/" in patterns_list
        assert "node_modules/" in patterns_list
        assert "*.log" in patterns_list
        assert "secrets/" in patterns_list
        assert "temp_*" in patterns_list

        # Comments and empty lines are skipped.
        assert "# Python" not in patterns_list
        assert "# Node" not in patterns_list
        assert "# Custom" not in patterns_list


def test_load_patterns_empty_gitignore(monkeypatch):
    """An empty project .gitignore leaves only the global .bmignore defaults."""
    monkeypatch.setattr(
        "basic_memory.ignore_utils.load_bmignore_patterns",
        lambda: list(DEFAULT_IGNORE_PATTERNS),
    )
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        (temp_path / ".gitignore").write_text("")
        patterns = load_gitignore_patterns(temp_path)

        patterns_list = [p.pattern for p in patterns.patterns]
        assert set(patterns_list) == set(DEFAULT_IGNORE_PATTERNS)


def test_load_patterns_unreadable_gitignore(monkeypatch):
    """An unreadable project .gitignore is skipped, leaving the global defaults."""
    monkeypatch.setattr(
        "basic_memory.ignore_utils.load_bmignore_patterns",
        lambda: list(DEFAULT_IGNORE_PATTERNS),
    )
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        gitignore_file = temp_path / ".gitignore"
        gitignore_file.write_text("*.log")
        gitignore_file.chmod(0o000)  # No read permissions

        try:
            patterns = load_gitignore_patterns(temp_path)
            patterns_list = [p.pattern for p in patterns.patterns]

            # chmod(0o000) is best-effort: some platforms (notably Windows)
            # still let the owner read. Probe the actual outcome rather than
            # assuming the permission took effect.
            actually_unreadable = False
            try:
                with gitignore_file.open("r"):
                    pass
            except (PermissionError, OSError):
                actually_unreadable = True

            if actually_unreadable:
                # Unreadable .gitignore is skipped -> only .bmignore defaults.
                assert "*.log" not in patterns_list
                assert set(patterns_list) == set(DEFAULT_IGNORE_PATTERNS)
            else:
                # Platform ignored chmod -> *.log loaded alongside defaults.
                assert "*.log" in patterns_list
        finally:
            gitignore_file.chmod(0o644)


def test_should_ignore_default_patterns():
    """Test ignoring files matching default patterns."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        patterns = DEFAULT_IGNORE_PATTERNS

        test_cases = [
            # Git directory
            (temp_path / ".git" / "config", True),
            # Python artifacts
            (temp_path / "main.pyc", True),
            (temp_path / "__pycache__" / "main.cpython-39.pyc", True),
            (temp_path / "src" / "__pycache__" / "module.pyc", True),
            # Virtual environments
            (temp_path / ".venv" / "lib" / "python.so", True),
            (temp_path / "venv" / "bin" / "python", True),
            (temp_path / "env" / "lib" / "site-packages", True),
            # Node.js
            (temp_path / "node_modules" / "package" / "index.js", True),
            # IDE files
            (temp_path / ".idea" / "workspace.xml", True),
            (temp_path / ".vscode" / "settings.json", True),
            # OS files
            (temp_path / ".DS_Store", True),
            (temp_path / "Thumbs.db", True),
            # Valid files that should NOT be ignored
            (temp_path / "main.py", False),
            (temp_path / "README.md", False),
            (temp_path / "src" / "module.py", False),
            (temp_path / "package.json", False),
        ]

        for file_path, should_be_ignored in test_cases:
            pathspec = PathSpec.from_lines(GitIgnoreSpecPattern, patterns)
            result = should_ignore_path(file_path, temp_path, pathspec)
            assert result == should_be_ignored, (
                f"Failed for {file_path}: expected {should_be_ignored}, got {result}"
            )


def test_should_ignore_glob_patterns():
    """Test glob pattern matching."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        patterns = {"*.log", "temp_*", "test*.txt"}

        test_cases = [
            (temp_path / "debug.log", True),
            (temp_path / "app.log", True),
            (temp_path / "sub" / "error.log", True),
            (temp_path / "temp_file.txt", True),
            (temp_path / "temp_123", True),
            (temp_path / "test_data.txt", True),
            (temp_path / "testfile.txt", True),
            (temp_path / "app.txt", False),
            (temp_path / "file.py", False),
            (temp_path / "data.json", False),
        ]

        for file_path, should_be_ignored in test_cases:
            pathspec = PathSpec.from_lines(GitIgnoreSpecPattern, patterns)
            result = should_ignore_path(file_path, temp_path, pathspec)
            assert result == should_be_ignored, f"Failed for {file_path}"


def test_should_ignore_directory_patterns():
    """Test directory pattern matching (ending with /)."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        patterns = {"build/", "dist/", "logs/"}

        test_cases = [
            (temp_path / "build" / "output.js", True),
            (temp_path / "dist" / "main.css", True),
            (temp_path / "logs" / "app.log", True),
            (temp_path / "src" / "build" / "file.js", True),  # Nested
            (temp_path / "build.py", False),  # File with same name
            (temp_path / "build_script.sh", False),  # Similar name
            (temp_path / "src" / "main.py", False),  # Different directory
        ]

        for file_path, should_be_ignored in test_cases:
            pathspec = PathSpec.from_lines(GitIgnoreSpecPattern, patterns)
            result = should_ignore_path(file_path, temp_path, pathspec)
            assert result == should_be_ignored, f"Failed for {file_path}"


def test_should_ignore_root_relative_patterns():
    """Test patterns starting with / (root relative)."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        patterns = {"/config.txt", "/build/", "/tmp/*.log"}

        test_cases = [
            (temp_path / "config.txt", True),  # Root level
            (temp_path / "build" / "app.js", True),  # Root level directory
            (temp_path / "tmp" / "debug.log", True),  # Root level with glob
            (temp_path / "src" / "config.txt", False),  # Not at root
            (temp_path / "project" / "build" / "file.js", False),  # Not at root
            (temp_path / "data" / "tmp" / "app.log", False),  # Not at root
        ]

        for file_path, should_be_ignored in test_cases:
            pathspec = PathSpec.from_lines(GitIgnoreSpecPattern, patterns)
            result = should_ignore_path(file_path, temp_path, pathspec)
            assert result == should_be_ignored, f"Failed for {file_path}"


def test_should_ignore_invalid_relative_path():
    """Test handling of paths that cannot be made relative to base."""
    patterns = PathSpec.from_lines(GitIgnoreSpecPattern, ["*.pyc"])

    # File outside of base path should not be ignored
    base_path = Path("/tmp/project")
    file_path = Path("/home/user/file.pyc")

    result = should_ignore_path(file_path, base_path, patterns)
    assert result is False


def test_filter_files_with_patterns():
    """Test filtering files with given patterns."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        # Create test files
        files = [
            temp_path / "main.py",
            temp_path / "main.pyc",
            temp_path / "__pycache__" / "module.pyc",
            temp_path / "README.md",
            temp_path / ".git" / "config",
            temp_path / "package.json",
        ]

        # Ensure parent directories exist
        for file_path in files:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text("test content")

        patterns = {"*.pyc", "__pycache__", ".git"}
        pathspec = PathSpec.from_lines(GitIgnoreSpecPattern, patterns)

        filtered_files, ignored_count = filter_files(files, temp_path, pathspec)

        # Should keep valid files
        expected_kept = [
            temp_path / "main.py",
            temp_path / "README.md",
            temp_path / "package.json",
        ]

        assert len(filtered_files) == 3
        assert set(filtered_files) == set(expected_kept)
        assert ignored_count == 3  # main.pyc, module.pyc, config


def test_filter_files_no_patterns():
    """Test filtering with no patterns (should keep all files)."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        files = [
            temp_path / "main.py",
            temp_path / "main.pyc",
            temp_path / "README.md",
        ]

        patterns = set()
        pathspec = PathSpec.from_lines(GitIgnoreSpecPattern, patterns)

        filtered_files, ignored_count = filter_files(files, temp_path, pathspec)

        assert len(filtered_files) == 3
        assert set(filtered_files) == set(files)
        assert ignored_count == 0


def test_filter_files_with_gitignore_loading():
    """Test filtering with automatic .gitignore loading."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)

        # Create .gitignore
        gitignore_content = """
*.log
temp_*
"""
        (temp_path / ".gitignore").write_text(gitignore_content)

        # Create test files
        files = [
            temp_path / "app.py",
            temp_path / "debug.log",
            temp_path / "temp_file.txt",
            temp_path / "README.md",
        ]

        # Ensure files exist
        for file_path in files:
            file_path.write_text("test content")

        filtered_files, ignored_count = filter_files(files, temp_path)  # patterns=None

        # Should ignore .log files and temp_* files, plus default patterns
        expected_kept = [temp_path / "app.py", temp_path / "README.md"]

        assert len(filtered_files) == 2
        assert set(filtered_files) == set(expected_kept)
        assert ignored_count == 2  # debug.log, temp_file.txt


def test_per_project_bmignore_overrides_global(tmp_path, monkeypatch):
    """Project .bmignore un-ignores a path the global file ignores."""
    # Mock the global layer so the test does not depend on the host's .bmignore.
    monkeypatch.setattr("basic_memory.ignore_utils.load_bmignore_patterns", lambda: ["*.draft.md"])
    (tmp_path / ".bmignore").write_text("!keep.draft.md\n")

    patterns = load_gitignore_patterns(tmp_path)

    # Project !-rule un-ignores keep.draft.md; global rule still ignores wip.draft.md.
    assert not should_ignore_path(tmp_path / "keep.draft.md", tmp_path, patterns)
    assert should_ignore_path(tmp_path / "wip.draft.md", tmp_path, patterns)


def test_pathspec_negation(tmp_path):
    """`!`-negation un-ignores a previously matched path (last-match-wins)."""
    patterns = PathSpec.from_lines(GitIgnoreSpecPattern, ["build/", "!build/keep.md"])

    assert should_ignore_path(tmp_path / "build" / "output.js", tmp_path, patterns)
    assert not should_ignore_path(tmp_path / "build" / "keep.md", tmp_path, patterns)


def test_double_star_matches_nested(tmp_path):
    """`docs/**/archive` matches across directory levels."""
    patterns = PathSpec.from_lines(GitIgnoreSpecPattern, ["docs/**/archive"])

    assert should_ignore_path(tmp_path / "docs" / "a" / "b" / "c" / "archive", tmp_path, patterns)
    # `**` also matches zero intervening directories.
    assert should_ignore_path(tmp_path / "docs" / "archive", tmp_path, patterns)
    assert not should_ignore_path(tmp_path / "src" / "archive", tmp_path, patterns)


def test_anchored_nested_path(tmp_path):
    """`/drafts/wip/` matches only under drafts/wip/ (anchored to base)."""
    patterns = PathSpec.from_lines(GitIgnoreSpecPattern, ["/drafts/wip/"])

    assert should_ignore_path(tmp_path / "drafts" / "wip" / "note.md", tmp_path, patterns)
    assert not should_ignore_path(tmp_path / "other" / "wip" / "note.md", tmp_path, patterns)


def test_bmignore_authoritative_over_gitignore(tmp_path, monkeypatch):
    """Project .bmignore !-rule wins over project .gitignore."""
    # Empty global layer so only the project files under test participate.
    monkeypatch.setattr("basic_memory.ignore_utils.load_bmignore_patterns", lambda: [])
    (tmp_path / ".gitignore").write_text("*.log\n")
    (tmp_path / ".bmignore").write_text("!.git.log\n")

    patterns = load_gitignore_patterns(tmp_path)

    # .bmignore un-ignores .git.log; .gitignore still ignores other *.log.
    assert not should_ignore_path(tmp_path / ".git.log", tmp_path, patterns)
    assert should_ignore_path(tmp_path / "app.log", tmp_path, patterns)
