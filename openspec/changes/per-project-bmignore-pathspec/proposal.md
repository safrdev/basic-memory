## Why

Basic Memory's `.bmignore` is global-only (lives at `<data dir>/.bmignore`) and matches with Python's `fnmatch` (plain glob), not real gitignore semantics. Concretely: a project-local `.bmignore` is never read (even though the project's own `.gitignore` is), `**` does not work, nested paths like `drafts/wip/` are silently missed, and `!`-negation is unsupported. For our POC we need per-project control over what BM indexes — the inconsistency (`.gitignore` per-project, `.bmignore` global-only) **is** the bug, and `fnmatch` cannot express the rules we need. This unblocks reliable indexing hygiene in the fork now; upstream contribution is deferred.

**Acceptance bar (one line):** a project-local `.bmignore` with `!`-negation and a nested `**` rule both take effect, `just check` is green, and `just test-sqlite` passes including new `test_per_project_bmignore_overrides_global` + `test_pathspec_negation` cases.

## What Changes

- **Read `.bmignore` per-project.** `load_gitignore_patterns(base_path)` also reads `base_path / ".bmignore"` and merges it with the global patterns. **Project overrides global.** Today only the global `<data dir>/.bmignore` is read; the project file is ignored.
- **Replace `fnmatch` with `pathspec`.** `should_ignore_path()` / `filter_files()` switch from the `fnmatch`-over-a-`Set` loop to `pathspec.PathSpec.from_lines("gitwildmatch", ...)`. This is the standard gitignore matcher: it handles `!`-negation, nested paths, `**`, and directory-only (`/`) rules natively — none of which `fnmatch` can do.
- **Reverse the merge order.** Today `.bmignore` is loaded first, then `.gitignore` is unioned in (order is irrelevant under `Set` union because there's no negation). Under `pathspec` order becomes load-bearing — later patterns override earlier ones. New order: load `.gitignore` first (baseline), then `.bmignore` last so it is **authoritative** (can un-ignore via `!pattern`). BM's own config gets the final word over git's.
- **Declare `pathspec` as a dependency.** Add `pathspec` to `[project.dependencies]` in `pyproject.toml` and regenerate `uv.lock`. Verified: `pathspec` is currently **absent entirely** — not in `pyproject.toml`, not transitive in `uv.lock`. The `gitwildmatch` matcher requires it.
- **Zero caller changes.** All 8+ call sites route through `load_gitignore_patterns` / `should_ignore_path` / `filter_files` / `filter_files` and are untouched.

## Capabilities

### New Capabilities

- `ignore-pattern-resolution`: how Basic Memory decides whether a path is ignored — per-project `.bmignore` + global `.bmignore`, merged in authoritative order, matched with real gitwildmatch (gitignore) semantics (negation, `**`, nested paths, directory rules).

### Modified Capabilities

<!-- None — there are no existing specs under openspec/specs/. This is the first capability spec for the fork. -->

## Impact

- **Code — one file:** `src/basic_memory/ignore_utils.py`. The functions `load_gitignore_patterns`, `load_bmignore_patterns`, `should_ignore_path`, and `filter_files` are rewritten; the `DEFAULT_IGNORE_PATTERNS` fallback and `get_bmignore_path` stay. The module-level return type shifts from `Set[str]` of patterns to a compiled `pathspec.PathSpec` (internal — callers never touch the patterns directly, they call the functions).
- **Dependencies:** `pyproject.toml` gains `pathspec`; `uv.lock` regenerated via `uv lock`.
- **Callers (unchanged, listed for the implementer):** `src/basic_memory/index/watch_service.py`, `src/basic_memory/index/local_project.py`, `src/basic_memory/index/local_watch.py`, `src/basic_memory/index/filesystem.py`, `src/basic_memory/api/v2/routers/knowledge_router.py`, `src/basic_memory/cli/commands/cloud/upload.py`, `src/basic_memory/cli/commands/cloud/bisync_commands.py`, `src/basic_memory/importers/project_zip_import.py`. These all call the shared functions; none opens a `.bmignore` or matches a pattern itself.
- **Tests:** `tests/test_ignore_utils.py` (primary — extended for pathspec semantics + the per-project file), plus parity coverage in `test-int` (local-watch ignore parity), `tests/api/v2/test_knowledge_router.py` (`test_index_file_rejects_{gitignored,bmignored}_file`), `tests/cli/test_upload.py`, `tests/importers/test_project_zip_import.py`.
- **No architecture change:** add-a-capability, one commit. Keeps rebases clean and an upstream PR viable (BM already supports per-project `.gitignore`; this closes the obvious gap).
