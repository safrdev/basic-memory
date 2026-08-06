# Tasks — per-project `.bmignore` + `pathspec`

_Implementation steps for Customization 1. Each task names the exact file/symbol and is independently verifiable. Convention reference: see `design.md` → "Upstream conventions — contributing & testing"._

## 1. Dependency

- [ ] 1.1 Add `pathspec` to `[project.dependencies]` in `pyproject.toml` (it is absent entirely today — not declared, not transitive).
- [ ] 1.2 Run `uv lock` to regenerate `uv.lock`, then `uv sync`; confirm `import pathspec` succeeds in the package env.

## 2. Rewrite `src/basic_memory/ignore_utils.py`

- [ ] 2.1 Add `import pathspec`; remove the `import fnmatch` usage from the matching path.
- [ ] 2.2 Introduce a compile helper that builds `pathspec.PathSpec.from_lines("gitwildmatch", patterns)` from a pattern list. Keep `DEFAULT_IGNORE_PATTERNS` as the fallback seed and `get_bmignore_path()` / `create_default_bmignore()` unchanged.
- [ ] 2.3 Rewrite `load_gitignore_patterns(base_path, use_gitignore=True)` to return a compiled `PathSpec` in last-wins order: project `.gitignore` (baseline) → global `.bmignore` → project `base_path / ".bmignore"` (authoritative). Also read `base_path / ".bmignore"`.
- [ ] 2.4 Keep `load_bmignore_patterns()` returning global `.bmignore` patterns (used as the global layer); adapt its return to feed the compile helper.
- [ ] 2.5 Rewrite `should_ignore_path(file_path, base_path, ignore_patterns)` to delegate to `PathSpec.match_file(relative_posix)`; drop the hand-rolled leading-`/` and trailing-`/` special cases and the `fnmatch` loop.
- [ ] 2.6 Rewrite `filter_files(...)` so its `ignore_patterns` parameter is `PathSpec | None` (load via `load_gitignore_patterns` when `None`); confirm no caller passes a hand-built `Set[str]` (the call-site scan says they pass `None` or the loader's result).
- [ ] 2.7 Update docstrings to state the new semantics (per-project `.bmignore`, gitwildmatch, `.bmignore` authoritative over `.gitignore`).

## 3. Unit tests — `tests/test_ignore_utils.py` (primary; module is NOT coverage-omitted)

- [ ] 3.1 `test_per_project_bmignore_overrides_global` — project `.bmignore` un-ignores a path the global file ignores.
- [ ] 3.2 `test_pathspec_negation` — `!`-negation un-ignores a previously matched path.
- [ ] 3.3 `test_double_star_matches_nested` — `docs/**/archive` matches `docs/a/b/c/archive`.
- [ ] 3.4 `test_anchored_nested_path` — `/drafts/wip/` matches only under `drafts/wip/`.
- [ ] 3.5 `test_bmignore_authoritative_over_gitignore` — `.bmignore` `!`-rule wins over `.gitignore`.
- [ ] 3.6 Keep existing `should_ignore_path` / `filter_files` cases green; update any that encoded the old `fnmatch` quirks.

## 4. Parity / integration tests (real FS + DB; SQLite)

- [ ] 4.1 Confirm `test-int` local-watch ignore-parity tests still pass (per-project `.bmignore` now takes effect there too).
- [ ] 4.2 `tests/api/v2/test_knowledge_router.py` — `test_index_file_rejects_gitignored_file` and `test_index_file_rejects_bmignored_file` green.
- [ ] 4.3 `tests/cli/test_upload.py` ignore cases green.
- [ ] 4.4 `tests/importers/test_project_zip_import.py` ignore cases green.

## 5. Gate & commit

- [ ] 5.1 Run `just fast-check` (ruff `--fix` + format + `ty`); fix any typecheck mismatch on `filter_files` callers.
- [ ] 5.2 Run `just test-unit-sqlite` — green, including the new cases from §3.
- [ ] 5.3 Run `just test-sqlite` — green (catches the §4 parity/integration suite).
- [ ] 5.4 Commit as one atomic commit, signed: `git commit -s -m "feat: per-project .bmignore with pathspec gitwildmatch matching"`.
