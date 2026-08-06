# Tasks — Incremental reindex removes stale entries

_Implementation steps for Customization 4 (a **bug fix**). Reproduce-first methodology (design D1): the coordinator pipeline is designed to delete incrementally, so write the failing test before editing. Convention reference: see `design.md` → "Upstream conventions — contributing & testing". The indexing pipeline is NOT coverage-omitted — this fix must have unit coverage on both backends._

## 1. Reproduce first (write the failing test before any fix)

- [ ] 1.1 In `tests/cli/test_db_reindex.py` (or `tests/indexing/…`): create an entity from a `.md`, delete the file, run `bm reindex` (no `--full`), assert the entity row is gone.
- [ ] 1.2 Extend the test to assert the **search-index** row is gone too (the reported "still searchable" symptom).
- [ ] 1.3 Run the test. If it **passes** already → the bug is version/environment-specific; the regression test is the deliverable (document which revision had the bug). If it **fails** → the failure pinpoints the stage to fix; proceed to §2.

## 2. Root-cause and fix in the shared pipeline (NOT the CLI flag)

- [ ] 2.1 Trace the delete path end-to-end: `run_project_index_coordinator` (`project_index_coordinator.py:276–279` `run_delete_batches`) → `change_detector.detect_all_changes` (`change_detector.py:79`) → `change_report.deleted_files` (`all_indexed_paths − observed_storage_paths`) → maintenance store `apply_project_index_delete_batch` (`project_index_maintenance.py`). Identify where the entity/search row survives.
- [ ] 2.2 Confirm the cascade reaches entity + observations + relations + **search-index** rows; fix the gap (likely the search-index row, per the "still searchable" symptom). Fix in the shared path so both incremental and `--full` benefit.
- [ ] 2.3 Do NOT gate any new logic on `force_full` — incremental and full share this path; the only `force_full`-dependent branch is `select_project_index_target_files` (which files to re-index), not the delete step.

## 3. Confirm / fix the live-deletion cascade

- [ ] 3.1 Verify `src/basic_memory/index/local_watch.py` invokes the full delete cascade on `watchfiles`' `Change.deleted`.
- [ ] 3.2 If it does not cascade → fix it in the same area (sub-fix) or file a follow-up with evidence if it proves separate.

## 4. Preserve the conservative guards

- [ ] 4.1 Keep `LocalProjectIndexDeletePathVerifier.confirm_deleted_paths` (positive-absence probe) and the observed-source carry-through of unreadable files/directories (`local_project.py` ~lines 326–379) unchanged.
- [ ] 4.2 Add a test: a transient FS error (unreadable file / unreadable directory) during incremental reindex does NOT delete still-existing files.

## 5. Tests (unit coverage required; integration where real FS+DB)

- [ ] 5.1 `tests/cli/test_db_reindex.py` — delete → incremental reindex → entity + search-index rows gone.
- [ ] 5.2 `tests/indexing/test_*` / `tests/services/test_*delete*` — cascade reaches observations + relations + search index.
- [ ] 5.3 Run the justfile recipe `local-project-index-directory-delete-test` (documented in the justfile) — green.
- [ ] 5.4 Cover SQLite in unit tests; keep Postgres parity green (`just test`).

## 6. Gate & commit

- [ ] 6.1 Run `just check` (ruff `--fix` + format + `ty`).
- [ ] 6.2 Run `just test-unit-sqlite` — green, including §1 and §4.2 cases.
- [ ] 6.3 Run `just test` (SQLite + Postgres) — green, so the cascade works on both backends.
- [ ] 6.4 Commit as one atomic commit, signed: `git commit -s -m "fix: incremental reindex removes stale entity and search-index entries"`.
