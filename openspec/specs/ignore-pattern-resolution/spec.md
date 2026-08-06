# ignore-pattern-resolution Specification

## Purpose
How Basic Memory decides whether a path is ignored: combine a project-local `.bmignore`, the global `.bmignore`, and the project `.gitignore` in authoritative (last-wins) order, matched with pathspec's `GitIgnoreSpecPattern` (gitignore semantics: `!`-negation, `**`, leading-`/` anchoring, trailing-`/` directory-only rules).

## Requirements
### Requirement: Project-local `.bmignore` is honored

The ignore-pattern resolver SHALL read a project-local `<project>/.bmignore` file in addition to the global `<data dir>/.bmignore`. A path SHALL be ignored if it matches any applicable `.bmignore` rule, regardless of whether that rule lives in the global or the project file. Reading the project file MUST NOT require any change to the 8+ call sites that route through `load_gitignore_patterns` / `should_ignore_path` / `filter_files` / `filter_files`.

#### Scenario: Project-local `.bmignore` ignores a file the global file does not
- **WHEN** the global `.bmignore` is empty and the project contains a `.bmignore` with the line `secrets/`
- **AND** a file `secrets/api-keys.md` is scanned
- **THEN** `should_ignore_path` returns `True` for that file

#### Scenario: No project `.bmignore` falls back to global only
- **WHEN** the project has no `.bmignore` and the global `.bmignore` lists `*.tmp`
- **AND** a file `notes.tmp` is scanned
- **THEN** `should_ignore_path` returns `True` for that file

#### Scenario: Routing callers are unchanged
- **WHEN** `watch_service.py`, `knowledge_router.py`, `upload.py`, `local_watch.py`, and `bisync_commands.py` invoke ignore resolution
- **THEN** they route exclusively through the shared functions in `ignore_utils.py` with no source edits (the typed sites in `local_project.py`, `filesystem.py`, and `project_zip_import.py` carry ignore-pattern aliases / an in-archive builder widened from `set[str]` to `PathSpec`)

### Requirement: Project `.bmignore` overrides global `.bmignore`

Where the global and project `.bmignore` files conflict, the project file SHALL win. The project file MUST be able to un-ignore a path that the global file ignores using `!`-negation.

#### Scenario: Project un-ignores what the global ignores
- **WHEN** the global `.bmignore` contains `*.draft.md` and the project `.bmignore` contains `!keep.draft.md`
- **AND** `keep.draft.md` is scanned
- **THEN** `should_ignore_path` returns `False` (project override wins)

#### Scenario: Global rule still applies when project is silent
- **WHEN** the global `.bmignore` contains `*.draft.md` and the project `.bmignore` does not mention it
- **AND** `wip.draft.md` is scanned
- **THEN** `should_ignore_path` returns `True`

### Requirement: Matching follows gitwildmatch (gitignore) semantics

Pattern matching SHALL be performed via pathspec's `GitIgnoreSpecPattern` (the non-deprecated class providing gitignore semantics; pathspec 1.x deprecates the `"gitwildmatch"` factory name, and `GitIgnoreSpecPattern` is the class `gitwildmatch` wraps). The resolver MUST support, natively and correctly: `!`-negation (last-match-wins ordering), `**` (match across directory levels), leading-`/` path anchoring, and trailing-`/` directory-only rules. The legacy `fnmatch`-over-a-`Set` matching MUST be removed.

#### Scenario: `**` matches across directory levels
- **WHEN** a `.bmignore` contains `docs/**/archive`
- **AND** `docs/a/b/c/archive` is scanned
- **THEN** `should_ignore_path` returns `True`

#### Scenario: Negation un-ignores a previously matched path
- **WHEN** a `.bmignore` contains `build/` followed by `!build/keep.md`
- **AND** `build/keep.md` is scanned
- **THEN** `should_ignore_path` returns `False`

#### Scenario: Nested anchored path is matched
- **WHEN** a `.bmignore` contains `/drafts/wip/`
- **AND** `drafts/wip/note.md` is scanned
- **THEN** `should_ignore_path` returns `True`
- **AND** `other/wip/note.md` is scanned
- **THEN** `should_ignore_path` returns `False` (anchored, does not match elsewhere)

#### Scenario: Directory-only rule does not match a same-named file
- **WHEN** a `.bmignore` contains `tmp/`
- **AND** a directory `tmp/` and a file `tmp` (no extension) both exist
- **THEN** paths under the `tmp/` directory are ignored
- **AND** the bare `tmp` file is not ignored purely on the directory rule

### Requirement: `.bmignore` is authoritative over `.gitignore`

The resolver SHALL load `.gitignore` patterns first (baseline) and `.bmignore` patterns last, so that `.bmignore` is authoritative — a `.bmignore` rule MUST be able to un-ignore a path that `.gitignore` ignored, and a `.gitignore` rule MUST NOT override a later `.bmignore` rule. The effective precedence (last-wins) SHALL be: project `.gitignore` → global `.bmignore` → project `.bmignore`.

#### Scenario: `.bmignore` un-ignores a `.gitignore`-ignored path
- **WHEN** a project `.gitignore` contains `*.log` and the project `.bmignore` contains `!.git.log`
- **AND** `.git.log` is scanned
- **THEN** `should_ignore_path` returns `False` (`.bmignore` wins)

#### Scenario: `.gitignore` rule applies when `.bmignore` is silent
- **WHEN** a project `.gitignore` contains `node_modules/` and no `.bmignore` rule mentions it
- **AND** `node_modules/pkg/index.js` is scanned
- **THEN** `should_ignore_path` returns `True`

### Requirement: `pathspec` is a declared first-party dependency

The package SHALL declare `pathspec` in `[project.dependencies]` of `pyproject.toml`, and `uv.lock` SHALL be regenerated so that `uv sync` resolves it. The `gitwildmatch` matcher MUST be available without relying on a transitive dependency.

#### Scenario: Clean environment resolves the dependency
- **WHEN** `uv sync` is run after the change
- **THEN** `pathspec` is installed and `import pathspec` succeeds in the package environment

### Requirement: Ignore resolution stays a single shared entry point

All ignore-pattern resolution SHALL continue to flow through the shared functions in `src/basic_memory/ignore_utils.py` (`load_gitignore_patterns`, `load_bmignore_patterns`, `should_ignore_path`, `filter_files`). No caller SHALL open a `.bmignore`/`.gitignore` file or perform its own pattern matching. The compiled matcher MAY be cached per scan/watch to avoid recompiling patterns per file.

#### Scenario: One watcher instance does not recompile per file
- **WHEN** `WatchService` scans a project directory
- **THEN** ignore patterns are compiled once for the scan and reused across files, rather than recompiled per file

