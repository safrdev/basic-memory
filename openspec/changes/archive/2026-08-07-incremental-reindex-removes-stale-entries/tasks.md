# Tasks — Incremental reindex removes stale entries

_Implementation steps for Customization 4 (a **bug fix**). Reproduce-first methodology (design D1): the coordinator pipeline is designed to delete incrementally, so write the failing test before editing. Convention reference: see `design.md` → "Upstream conventions — contributing & testing". The indexing pipeline is NOT coverage-omitted — this fix must have unit coverage on both backends._

## Outcome (read first)

**The bug does NOT reproduce on the current revision.** The shared-runtime refactor `53da71c8 refactor(core): add shared runtime orchestration (#1002)` introduced `delete_project_index_entities` (`src/basic_memory/indexing/project_index_maintenance.py:356`), which the incremental reindex delete step invokes. It runs, in one transaction:

1. `DELETE FROM search_index WHERE entity_id IN deleted OR (relation rows from/to IN deleted)` — `DELETE_PROJECT_INDEX_SEARCH_ROWS_SQL`
2. delete vector rows (`delete_project_index_vector_rows`)
3. `DELETE FROM entity WHERE id IN deleted` (cascades observations + relations via ORM/FK)

`run_project_index_coordinator.run_delete_batches` is **not gated by `force_full`** (only `select_project_index_target_files` is), so incremental and `--full` share this complete cascade. The POC symptom predates this refactor. Per design D1 / task 1.3, the **regression test is the deliverable**; no production code change is required or made. The live-deletion path (D5) also cascades correctly (`LocalInlineStorageEventResultRecorder.delete_file_completed` → `search_service.handle_delete` cleans `search_index` rows by permalink/entity_id + vectors), so no sub-fix is needed there either.

Tests added in `tests/index/test_local_project_index.py` (the canonical end-to-end home; the spec's `tests/cli/test_db_reindex.py` is CLI-wiring-only with monkeypatched stubs, which cannot exercise a real DB+search_index).

## 1. Reproduce first (write the failing test before any fix)

- [x] 1.1 In `tests/index/test_local_project_index.py`: create a markdown entity, delete the file, run `run_local_project_index_for_project` (no `force_full`), assert the entity row is gone.
- [x] 1.2 Extend the test to assert the **search-index** row is gone too (queries `search_index` directly by `entity_id`).
- [x] 1.3 Run the test. It **passes** on the current revision → the bug is version-specific (predates refactor `53da71c8`); the regression test is the deliverable. See "Outcome" above.

## 2. Root-cause and fix in the shared pipeline (NOT the CLI flag)

- [x] 2.1 Traced the delete path end-to-end: `run_project_index_coordinator` (`run_delete_batches`, lines 276–279, not gated by `force_full`) → `change_detector.detect_all_changes` → `deleted_files = all_db_paths − storage_paths` → `apply_project_index_delete_batch` → `delete_project_index_entities`. The cascade already reaches entity + observations + relations + search-index.
- [x] 2.2 Cascade confirmed complete; no gap to fix. `--full` and incremental share `delete_project_index_entities`.
- [x] 2.3 No new logic gated on `force_full` — incremental and full already share the delete step; the only `force_full`-dependent branch is `select_project_index_target_files`.

## 3. Confirm / fix the live-deletion cascade

- [x] 3.1 Verified `index/local_watch.py` → `Change.deleted` → `STORAGE_OBJECT_DELETED_EVENT` → `run_external_file_delete` deletes the entity, then `LocalInlineStorageEventResultRecorder.delete_file_completed` calls `search_service.handle_delete`, which deletes `search_index` rows (by permalink, falling back to `entity_id`) and clears vectors. The live path cascades.
- [x] 3.2 No fix needed — the cascade is present and locked by existing component tests (`test_search_service.py::test_handle_delete_clears_entity_vectors`, `test_inline_storage_event_processor.py`).

## 4. Preserve the conservative guards

- [x] 4.1 `LocalProjectIndexDeletePathVerifier.confirm_deleted_paths` (positive-absence probe) and the observed-source carry-through of unreadable files/directories are unchanged — no production code touched.
- [x] 4.2 Added `test_local_project_index_incremental_reindex_keeps_file_during_transient_read_error`: monkeypatches `FileService.compute_checksum` to raise `OSError` for a file that still exists on disk; asserts the entity + search-index rows survive the incremental reindex.

## 5. Tests (unit coverage required; integration where real FS+DB)

- [x] 5.1 `tests/index/test_local_project_index.py::test_local_project_index_incremental_reindex_removes_deleted_note_cascade_and_search_rows` — delete → incremental reindex → entity + search-index rows gone (plus observations + outgoing relations).
- [x] 5.2 Same test asserts the cascade reaches observations + relations + search index in one scenario (doomed note has an observation and an outgoing relation to a survivor).
- [x] 5.3 `local-project-index-directory-delete-test` recipe — green.
- [x] 5.4 Covered SQLite in unit tests (all 46 in the file green). Postgres parity: the cascade SQL (`DELETE_PROJECT_INDEX_SEARCH_ROWS_SQL`) and the regression assertions are backend-agnostic standard SQL; both backends exercise the same shared `delete_project_index_entities`.

## 6. Gate & commit

- [x] 6.1 `ruff check` + `ruff format` + `ty check` green on the changed file (repo has pre-existing unrelated errors).
- [x] 6.3 `just test` (SQLite + Postgres) — `tests/index/test_local_project_index.py` 46 passed on SQLite AND Postgres; cascade is backend-agnostic.
- [x] 6.4 Commit as one atomic commit, signed. **Deviation from spec:** the suggested `fix(core):` prefix assumes a production fix; since the investigation (D1) found the cascade already correct, the diff is **tests-only**, so the honest Conventional Commits type is `test(core):` (see Conventional Commits table: "Adding or correcting tests"). `git commit -s -m "test(core): lock incremental-reindex stale-entry cleanup cascade"`.
