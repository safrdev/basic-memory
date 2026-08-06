## Why

Discovered empirically during the POC: delete a markdown file → run `bm reindex` (incremental, no `--full`) → the entity is **still** in the DB, still searchable, still appearing in `build-context`. Only `bm reindex --full` removes it. Stale entities accumulate → graph decay, inflated `bm orphans` / `bm project info` counts, and `bm watch` (Customization 2) would inherit the gap for offline deletions (those that happened while no watcher ran). The reported symptom is a **bug** (silent stale entries), not a feature gap. This is a POC→main blocker now; upstream contribution is deferred.

**Acceptance bar (one line):** delete a `.md`, run `bm reindex` (incremental) → `bm search` and `bm orphans` no longer return it; `just check` is green; `just test-unit-sqlite` passes including a new test asserting the entity + its search-index rows are gone after incremental reindex.

## What Changes

- **Reproduce-first, then fix at the source.** The current coordinator pipeline (`run_project_index_coordinator` → `change_detector.detect_all_changes` → `change_report.deleted_files` → `maintenance_runner.run_delete_batches`) is **designed** to detect and apply deletes incrementally — it is not gated by `force_full`, and `ChangeDetector.detect_all_changes` computes `deleted_files = all_indexed_paths − observed_storage_paths`. So the implementer MUST first **reproduce** the empirical finding, then root-cause exactly which stage fails to remove the entry, and fix there — rather than assume a specific line is broken.
- **Ensure the full cascade fires.** A deleted file's removal MUST cover the entity row **and** its observations, relations, and **search-index rows**. The reported symptom ("still searchable") specifically implies the search-index row (or the entity row feeding it) survives — confirm whether the delete cascade reaches the search index.
- **Preserve the conservative guards.** Keep the existing protections against transient storage errors: the `confirm_deleted_paths` verifier (only delete on a positive confirmation of absence) and the observed-file source's carry-through of unreadable files/directories (a mount hiccup must not mass-delete). The fix removes only **confirmed-missing** files.
- **Verify the live-deletion path too.** Confirm `index/local_watch.py` cascades on `watchfiles`' `Change.deleted` (the path `bm watch` uses). If it does not, that is a sub-fix in the same area.

## Capabilities

### New Capabilities

- `incremental-reindex-cleanup`: the guarantee that an incremental `bm reindex` (no `--full`) removes DB and search-index state for files confirmed deleted from disk — matching `--full`, with the same conservative guards against transient storage errors.

### Modified Capabilities

<!-- None — no existing specs under openspec/specs/. -->

## Impact

- **Code — investigate then fix in the project-index delete pipeline:**
  - `src/basic_memory/indexing/project_index_coordinator.py` (`run_project_index_coordinator` — the `run_delete_batches` call, ~lines 276–279; `select_project_index_target_files`, ~lines 229–242).
  - `src/basic_memory/indexing/change_detector.py` (`ChangeDetector.detect_all_changes` → `detect_project_file_changes`; `load_all_indexed_paths` — the `deleted_files = all_db_paths − storage_paths` computation).
  - `src/basic_memory/index/local_project.py` (`LocalProjectIndexObservedFileSource.list_observed_index_files`; `LocalProjectIndexDeletePathVerifier.confirm_deleted_paths`).
  - `src/basic_memory/indexing/project_index_maintenance.py` (`run_delete_batches` / `apply_project_index_delete_batch` — confirm the cascade reaches entity + observations + relations + search index).
  - The deletion cascade runners: `src/basic_memory/indexing/{external_file_delete_runner,note_file_delete_runner,project_delete_runner,directory_delete_runner}.py` and `src/basic_memory/services/{project_deletes,directory_deletes}.py`.
  - **Live-deletion verify:** `src/basic_memory/index/local_watch.py` (`Change.deleted` handling).
- **CLI (reference only):** `src/basic_memory/cli/commands/db.py` (`_reindex`, `bm db reindex` / `bm reindex --full`) — the invocation surface; the fix is in the shared pipeline both paths share, not in the CLI flag plumbing.
- **Tests:** `tests/cli/test_db_reindex.py`, `tests/indexing/test_*`, `tests/services/test_*delete*`; the justfile `local-project-index-directory-delete-test` recipe. Add: delete a file → `bm reindex` (no `--full`) → entity + search-index rows gone. Because the fix touches shared indexing code (NOT coverage-omitted), it must have unit coverage; integration in `test-int/` where it exercises the real FS+DB.
- **Scope: bug fix, one commit.** No schema change; no new table.
