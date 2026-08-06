"""Resolve which paths Basic Memory ignores.

Patterns are read from three sources and combined in authoritative
(last-wins) gitignore order:

  1. project ``.gitignore``   (baseline)
  2. global  ``.bmignore``    (<data dir>/.bmignore)
  3. project ``.bmignore``    (authoritative -- can un-ignore via ``!``)

Matching uses :mod:`pathspec`'s ``GitIgnoreSpecPattern`` (git's actual
gitignore semantics): ``!``-negation, ``**``, leading-``/`` anchoring and
trailing-``/`` directory-only rules all behave correctly. Pattern order is
load-bearing (later lines override earlier ones), so patterns are kept as an
ordered list rather than a de-duplicated set.
"""

from pathlib import Path
from typing import Any

from pathspec import PathSpec
from pathspec.patterns.gitignore.spec import GitIgnoreSpecPattern

from basic_memory.config import resolve_data_dir


# Marker shared by the API ignored-path rejection detail and MCP-side error handling.
# The index-file endpoint embeds it in its 400 detail and edit_note's disk recovery
# matches on it, so "exists but ignored" stays distinguishable from generic rejections
# without duplicating message text across layers.
IGNORED_PATH_REJECTION_DETAIL = (
    "matches Basic Memory ignore rules (.bmignore or project .gitignore)"
)


# Common directories and patterns to ignore by default
# These are used as fallback if .bmignore doesn't exist
DEFAULT_IGNORE_PATTERNS = (
    # Hidden files (files starting with dot)
    ".*",
    # Basic Memory internal files
    "*.db",
    "*.db-shm",
    "*.db-wal",
    "config.json",
    # Version control
    ".git",
    ".svn",
    # Python
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "*.pyd",
    ".pytest_cache",
    ".coverage",
    "*.egg-info",
    ".tox",
    ".mypy_cache",
    ".ruff_cache",
    # Virtual environments
    ".venv",
    "venv",
    "env",
    ".env",
    # Node.js
    "node_modules",
    # Build artifacts
    "build",
    "dist",
    ".cache",
    # IDE
    ".idea",
    ".vscode",
    # OS files
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    # Obsidian
    ".obsidian",
    # Temporary files
    "*.tmp",
    "*.swp",
    "*.swo",
    "*~",
)


def get_bmignore_path() -> Path:
    """Get path to .bmignore file.

    Returns:
        Path to <basic-memory data dir>/.bmignore, honoring
        ``BASIC_MEMORY_CONFIG_DIR`` so isolated instances each keep their
        own ignore file.
    """
    return resolve_data_dir() / ".bmignore"


def create_default_bmignore() -> None:
    """Create default .bmignore file if it doesn't exist.

    This ensures users have a file they can customize for all Basic Memory operations.
    """
    bmignore_path = get_bmignore_path()

    if bmignore_path.exists():
        return

    bmignore_path.parent.mkdir(parents=True, exist_ok=True)
    bmignore_path.write_text("""# Basic Memory Ignore Patterns
# This file is used by 'bm cloud upload', 'bm cloud bisync', and file indexing
# Patterns use standard gitignore-style syntax

# Hidden files (files starting with dot)
.*

# Basic Memory internal files (includes test databases)
*.db
*.db-shm
*.db-wal
config.json

# Version control
.git
.svn

# Python
__pycache__
*.pyc
*.pyo
*.pyd
.pytest_cache
.coverage
*.egg-info
.tox
.mypy_cache
.ruff_cache

# Virtual environments
.venv
venv
env
.env

# Node.js
node_modules

# Build artifacts
build
dist
.cache

# IDE
.idea
.vscode

# OS files
.DS_Store
Thumbs.db
desktop.ini

# Obsidian
.obsidian

# Temporary files
*.tmp
*.swp
*.swo
*~
""")


def _read_pattern_lines(path: Path) -> list[str]:
    """Read non-empty, non-comment pattern lines from *path* in source order.

    Order is preserved (not de-duplicated): gitignore negation is
    last-match-wins, so source order is load-bearing. Returns ``[]`` when the
    file is absent or unreadable so callers can layer it transparently.
    """
    if not path.exists():
        return []
    try:
        lines: list[str] = []
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    lines.append(line)
        return lines
    except OSError:  # pragma: no cover - unreadable ignore file degrades to defaults
        return []


def compile_ignore_patterns(patterns: list[str]) -> PathSpec[Any]:
    """Compile ordered pattern lines into a gitignore :class:`PathSpec` (pathspec's
    ``GitIgnoreSpecPattern`` -- git's actual gitignore semantics).
    *patterns* MUST already be in precedence order (later entries win). The
    list is passed through verbatim -- it is neither sorted nor de-duplicated,
    since that would destroy the last-match-wins ordering that ``!``-negation
    and authoritative layering depend on.
    """
    return PathSpec.from_lines(GitIgnoreSpecPattern, patterns)


def load_bmignore_patterns() -> list[str]:
    """Load pattern lines from the global ``.bmignore`` in source order.

    The global file lives at ``<data dir>/.bmignore`` and is created with
    :data:`DEFAULT_IGNORE_PATTERNS` on first run. Order is preserved because
    gitignore negation is order-sensitive.

    Returns:
        Ordered pattern lines, or the default patterns if the file is empty.
    """
    bmignore_path = get_bmignore_path()

    # Create default file if it doesn't exist
    if not bmignore_path.exists():
        create_default_bmignore()

    lines = _read_pattern_lines(bmignore_path)
    if not lines:  # pragma: no cover - empty .bmignore degrades to defaults
        return list(DEFAULT_IGNORE_PATTERNS)  # pragma: no cover

    return lines


def load_gitignore_patterns(base_path: Path, use_gitignore: bool = True) -> PathSpec[Any]:
    """Load and compile ignore patterns for *base_path*.

    Patterns are layered in authoritative (last-wins) gitignore order so
    that Basic Memory's own config gets the final word over git's:

      1. ``base_path/.gitignore``   (baseline, unless ``use_gitignore`` is False)
      2. global ``.bmignore``       (<data dir>/.bmignore)
      3. ``base_path/.bmignore``    (authoritative -- can un-ignore via ``!``)

    A project-local ``.bmignore`` is honored here even though only the global
    one was read before, mirroring how ``.gitignore`` already works per project.

    Args:
        base_path: The project directory to resolve ``.gitignore`` and project
            ``.bmignore`` relative to.
        use_gitignore: If False, skip the ``.gitignore`` layer (still reads both
            ``.bmignore`` layers). Default True.

    Returns:
        A compiled :class:`PathSpec` ready for :func:`should_ignore_path`.
    """
    patterns: list[str] = []

    # Layer 1 (baseline): project .gitignore -- git rules are the starting point.
    if use_gitignore:
        patterns.extend(_read_pattern_lines(base_path / ".gitignore"))

    # Layer 2: global .bmignore holds the baseline BM defaults.
    patterns.extend(load_bmignore_patterns())

    # Layer 3 (authoritative): project .bmignore last so it wins on conflict
    # and can `!`-un-ignore anything the earlier layers ignored.
    patterns.extend(_read_pattern_lines(base_path / ".bmignore"))

    return compile_ignore_patterns(patterns)


def should_ignore_path(file_path: Path, base_path: Path, ignore_patterns: PathSpec[Any]) -> bool:
    """Return True if *file_path* is ignored by *ignore_patterns*.

    The path is matched relative to *base_path* using POSIX separators, which
    is what the gitignore matcher expects. It handles ``!``-negation, ``**``,
    leading-``/`` anchoring and trailing-``/`` directory-only rules natively.
    A path outside *base_path* is never ignored.

    Args:
        file_path: The file path to check.
        base_path: The base directory for relative path calculation.
        ignore_patterns: A compiled :class:`PathSpec` (from
            :func:`load_gitignore_patterns`).

    Returns:
        True if the path should be ignored, False otherwise.
    """
    try:
        relative_path = file_path.relative_to(base_path)
    except ValueError:
        # Path is not under base_path; leave it alone rather than guess.
        return False

    # The gitignore matcher expects forward-slash relative paths.
    return ignore_patterns.match_file(relative_path.as_posix())


def filter_files(
    files: list[Path], base_path: Path, ignore_patterns: PathSpec[Any] | None = None
) -> tuple[list[Path], int]:
    """Filter a list of files based on ignore patterns.

    Uses gitignore semantics: negation, nested paths, and
    directory-only rules all work. When *ignore_patterns* is None the patterns
    are loaded once (via :func:`load_gitignore_patterns`) and reused across
    every file, so a single scan/watch does not recompile per file.

    Args:
        files: List of file paths to filter.
        base_path: The base directory for relative path calculation.
        ignore_patterns: Optional compiled :class:`PathSpec`. If None, loaded
            from ``.gitignore``/``.bmignore`` in *base_path*.

    Returns:
        Tuple of (kept files, ignored count).
    """
    if ignore_patterns is None:
        ignore_patterns = load_gitignore_patterns(base_path)

    kept_files: list[Path] = []
    ignored_count = 0

    for file_path in files:
        if should_ignore_path(file_path, base_path, ignore_patterns):
            ignored_count += 1
        else:
            kept_files.append(file_path)

    return kept_files, ignored_count
