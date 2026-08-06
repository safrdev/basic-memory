# Tasks — per-project `.bmignore` + `pathspec`

_Implementation steps for Customization 1. Each task names the exact file/symbol and is independently verifiable. Convention reference: see `design.md` → "Upstream conventions — contributing & testing"._

## 1. Dependency

- [x] 1.1 Add `pathspec` to `[project.dependencies]` in `pyproject.toml` (it is absent entirely today — not declared, not transitive).
- [x] 1.2 Run `uv lock` to regenerate `uv.lock`, then `uv sync`; confirm `import pathspec` succeeds in the package env.

## 2. Rewrite `src/basic_memory/ignore_utils.py`

- [x] 2.1 Add `import pathspec`; remove the `import fnmatch` usage from the matching path.
- [x] 2.2 Introduce a compile helper that builds `pathspec.PathSpec.from_lines("gitwildmatch", patterns)` from a pattern list. Keep `DEFAULT_IGNORE_PATTERNS` as the fallback seed and `get_bmignore_path()` / `create_default_bmignore()` unchanged.
- [x] 2.3 Rewrite `load_gitignore_patterns(base_path, use_gitignore=True)` to return a compiled `PathSpec` in last-wins order: project `.gitignore` (baseline) → global `.bmignore` → project `base_path / ".bmignore"` (authoritative). Also read `base_path / ".bmignore"`.
- [x] 2.4 Keep `load_bmignore_patterns()` returning global `.bmignore` patterns (used as the global layer); adapt its return to feed the compile helper.
- [x] 2.5 Rewrite `should_ignore_path(file_path, base_path, ignore_patterns)` to delegate to `PathSpec.match_file(relative_posix)`; drop the hand-rolled leading-`/` and trailing-`/` special cases and the `fnmatch` loop.
- [x] 2.6 Rewrite `filter_files(...)` so its `ignore_patterns` parameter is `PathSpec | None` (load via `load_gitignore_patterns` when `None`); confirm no caller passes a hand-built `Set[str]` (the call-site scan says they pass `None` or the loader's result).
- [x] 2.7 Update docstrings to state the new semantics (per-project `.bmignore`, gitwildmatch, `.bmignore` authoritative over `.gitignore`).

## 3. Unit tests — `tests/cli/test_ignore_utils.py` (primary; module is NOT coverage-omitted)

- [x] 3.1 `test_per_project_bmignore_overrides_global` — project `.bmignore` un-ignores a path the global file ignores.
- [x] 3.2 `test_pathspec_negation` — `!`-negation un-ignores a previously matched path.
- [x] 3.3 `test_double_star_matches_nested` — `docs/**/archive` matches `docs/a/b/c/archive`.
- [x] 3.4 `test_anchored_nested_path` — `/drafts/wip/` matches only under `drafts/wip/`.
- [x] 3.5 `test_bmignore_authoritative_over_gitignore` — `.bmignore` `!`-rule wins over `.gitignore`.
- [x] 3.6 Keep existing `should_ignore_path` / `filter_files` cases green; update any that encoded the old `fnmatch` quirks. (Also fixed the latent `patterns_list` F821 in `test_load_patterns_unreadable_gitignore`.)

## 4. Parity / integration tests (real FS + DB; SQLite)

- [x] 4.1 Local-watch ignore-parity tests green — these live in `tests/index/` (`test_local_watch_ignore_parity.py`, `test_local_project_scan_parity.py`), not `test-int/`; per-project `.bmignore` now takes effect there too.
- [x] 4.2 `tests/api/v2/test_knowledge_router.py` — `test_index_file_rejects_gitignored_file` and `test_index_file_rejects_bmignored_file` green.
- [x] 4.3 `tests/cli/test_upload.py` ignore cases green.
- [x] 4.4 `tests/importers/test_project_zip_import.py` ignore cases green. (Required updating `load_archive_root_ignore_patterns` to return a `PathSpec` with `.gitignore`→`.bmignore` ordering — the proposal's "zero caller changes" did not hold for the in-archive pattern builder.)

## 5. Gate & commit

- [x] 5.1 Run `just fast-check` (ruff `--fix` + format + `ty`); fix any typecheck mismatch on `filter_files` callers. (Ran ruff + `ty` directly via `uv run` — the host `just` shim is broken: `ModuleNotFoundError: dateutil`. Green.)
- [x] 5.2 Run `just test-unit-sqlite` — green, including the new cases from §3. (4528 passed / 32 skipped; 2 pre-existing date/time flakes unrelated to this change — see notes.)
- [x] 5.3 Run `just test-sqlite` — green (catches the §4 parity/integration suite).
- [x] 5.4 Commit as one atomic commit, signed: `git commit -s -m "feat: per-project .bmignore with pathspec gitwildmatch matching"`. (Committed `fea70071` on branch `per-project-bmignore-pathspec` — `feat(core): per-project .bmignore with pathspec gitwildmatch matching`, DCO-signed, 11 files.)

- **Type aliases widened:** `LocalProjectIndexIgnorePatterns` (`local_project.py`) and `LocalFilesystemIgnorePatterns` (`filesystem.py`) changed from `set[str]` to `PathSpec[Any]`, and `watch_service.py`'s `_ignore_patterns_cache` / `_get_ignore_patterns` use the latter alias, so the typed call chain is consistent end to end. Tests that built raw sets (`tests/index/test_local_project_index.py`, `test_local_project_scan_parity.py`, `test_local_watch_orchestration.py`) were converted via a small `_ignore(*patterns)` helper.
- **pathspec 1.1.1 deprecates the `'gitwildmatch'` matcher name** (emits `DeprecationWarning`, non-fatal — no `error::DeprecationWarning` in `filterwarnings`). Kept `'gitwildmatch'` per the spec's SHALL; the matcher name is centralized in the public `compile_ignore_patterns` helper, so switching to `'gitignore'` later is a one-line change. Follow-up decision, not a blocker.
- **Pre-existing flakes (not caused by this change):** `tests/mcp/test_tool_search.py::test_search_with_date_filter` and `tests/mcp/test_tool_recent_activity.py::test_recent_activity_format_relative_time_and_truncate_helpers` — both date/time-domain; the latter fails on a local-vs-UTC timezone boundary in the test itself (`datetime.now()` treated as UTC). Neither touches ignore resolution.
