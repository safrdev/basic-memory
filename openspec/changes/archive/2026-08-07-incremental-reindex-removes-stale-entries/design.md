## Context

`bm reindex` runs the shared project-index pipeline: the CLI (`src/basic_memory/cli/commands/db.py::_reindex`) calls `run_local_project_index_for_project(..., force_full=full)`, which runs `run_project_index_coordinator`. The coordinator does, in order:

1. `observed_files = observed_file_source.list_observed_index_files()` — scans the filesystem; `LocalProjectIndexObservedFileSource` lists all on-disk files with checksums and **conservatively carries** unreadable files/directories through (so a mount hiccup never looks like a mass delete).
2. `change_report = change_detector.detect_all_changes(storage_files)` — `ChangeDetector.detect_all_changes` → `detect_project_file_changes` computes `deleted_files = all_indexed_paths − observed_storage_paths` (via `load_all_indexed_paths()`).
3. `maintenance_runner.run_delete_batches(deleted_paths=change_report.deleted_files)` — applies the deletes. This call is **not gated by `force_full`**.
4. `select_project_index_target_files(...)` — only here does `force_full` matter: incremental indexes just `new_files ∪ modified_files`; `--full` re-indexes everything.

There is also a delete-path verifier (`LocalProjectIndexDeletePathVerifier.confirm_deleted_paths`) that re-probes the filesystem and deletes only on a **positive confirmation of absence**.

**The puzzle:** read cold, this pipeline is designed to remove stale entries incrementally (delete detection is independent of `force_full`). Yet the POC empirically observed stale entities surviving an incremental `bm reindex` (still searchable, still in `build-context`). So the defect is subtle — likely one of:

- the delete **cascade** reaches the entity row but not the **search-index** row (the "still searchable" symptom points here), or
- the maintenance store's `apply_project_index_delete_batch` is incomplete under incremental conditions, or
- a verifier/refresher step refreshes search from a stale snapshot, or
- the symptom came from an older BM revision and the current pipeline already fixes it (in which case the "fix" is a regression test locking the behavior).

**Watch vs. reindex:** `bm watch` (Customization 2) handles **live** deletion events via `watchfiles`' `Change.deleted` in `index/local_watch.py`. Customization 4 is the **offline** gap — deletions that happened while no watcher ran and are only reconciled by a `reindex`. The two share deletion-cascade code; the live path's `Change.deleted` handling must also be confirmed to cascade.

## Goals / Non-Goals

**Goals:**
- An incremental `bm reindex` (no `--full`) removes the entity **and** its observations, relations, and search-index rows for any file confirmed deleted from disk — observable as the entity no longer appearing in `bm search`, `bm orphans`, or `build-context`.
- The conservative guards (positive-absence verification; carry-through of unreadable files/dirs) are preserved — a transient mount/permission error must never trigger deletes.
- A regression test locks the behavior so it cannot silently regress.
- Confirm the live `Change.deleted` path cascades too (sub-fix if not).

**Non-Goals:**
- **No change to `--full`.** `--full` already works; it is the correctness reference. The fix makes incremental match it.
- **No new CLI flag / no "purge" command.** Incremental reindex itself becomes correct.
- **No aggressive deletion heuristics.** No time-based or probabilistic staleness sweeping — only confirmed-missing files.
- **No change to the live watcher's event batching beyond confirming the cascade.**
- **No upstream reshape.** This is a bug fix every BM user hits.

## Decisions

**D1 — Reproduce first, then root-cause; do not edit on assumption.** *Why:* the coordinator pipeline is designed to delete incrementally, so "fixing" a plausible-looking line without reproducing risks editing working code and missing the real gap. *Method:* write the failing test first (delete a `.md` → `bm reindex` → assert entity + search row gone). If it passes already, the bug is environment/version-specific and the deliverable is the regression test. If it fails, the failure pinpoints the stage (detection? cascade? search refresh?) and the fix targets that stage.

**D2 — Fix in the shared pipeline, not the CLI flag.** *Why:* incremental and `--full` share `run_project_index_coordinator`; the only `force_full`-dependent branch is `select_project_index_target_files` (which files to *re-index*), not the delete step. A correct fix lives in the shared delete/cascade path and benefits both modes. *Alternative:* special-case the CLI to force a delete sweep on every incremental reindex — rejected: duplicates logic and hides the real gap.

**D3 — The cascade must reach the search index.** *Why:* the reported symptom is "still searchable." An entity row delete that leaves the `search_index` row (or fails to refresh it) reproduces exactly that symptom. The fix/verification MUST assert the search-index rows are gone, not just the entity row.

**D4 — Keep the conservative verifiers.** *Why:* false-positive deletes (network mount blip, rename-in-progress) destroy data. The existing `confirm_deleted_paths` (positive-absence probe) and the observed-source carry-through of unreadable paths already encode the right conservatism. The fix removes only confirmed-missing files and changes none of these guards. *Risk note from the idea file:* "edge cases can cause false positives — ship the basic fix first; refine later." We ship the correct, guarded fix; the guards ARE the refinement.

**D5 — Confirm the live `Change.deleted` cascade (sub-fix if missing).** *Why:* `bm watch` (C2) depends on live deletions cascading correctly; if `local_watch.py`'s `Change.deleted` handling does not invoke the same delete cascade, that is a related bug in the same area and should be fixed alongside (or filed as a follow-up if it proves separate).

## Risks / Trade-offs

- **[Editing working code]** → the pipeline looks correct; a blind fix could introduce a regression. → *Mitigation:* D1 — reproduce-first; the failing test is the compass. If the bug does not reproduce on the current revision, ship the regression test and document.
- **[False-positive deletes destroy data]** → a transient FS error masquerading as deletion. → *Mitigation:* D4 — preserve the positive-absence verifier and the unreadable-path carry-through; the test suite must include a "transient error does not delete" case.
- **[Search-index row orphaned after entity delete]** → the precise symptom. → *Mitigation:* D3 — the regression test asserts the search row is gone, not just the entity.
- **[Postgres parity]** → the cascade SQL may differ between SQLite and Postgres. → *Mitigation:* run `just test` (both backends); add the delete-then-reindex case to the shared indexing tests so both exercise it.

## Upstream conventions — contributing & testing

_This is the team's first Python project. These conventions are reproduced here so an implementer works straight from the spec._

**Tooling:** `uv` (package manager) + `just` (task runner). Python 3.12+, full type hints, 100-char line max. Lint + format: `ruff`. Types: `ty` (pyright available). Setup: `just install` (→ `uv sync`).

**Tests — pytest, two homes:**
- `tests/` — unit; fast, mocked; in-memory SQLite for DB code. Mirrors the module path (`tests/indexing/…`, `tests/services/…`).
- `test-int/` — integration; real filesystem + real DB; SQLite **and** Postgres (testcontainers). Do not mock inside integration tests.
- `testpaths = ["tests", "test-int", "plugins"]`; `asyncio_mode = "strict"` → async tests need `@pytest.mark.asyncio`. Markers: `benchmark`, `slow`, `postgres`, `windows`, `smoke`, `semantic`, `live`.

**Coverage — "practical 100%":** `--cov=basic_memory` on by default; new code in covered modules must be covered. The indexing pipeline and services are **NOT** on the omit list → this fix must have unit coverage. (Omitted paths, for reference: `cli/**`, `watch_service.py`, `db.py`, `services/initialization.py`, `sync/sync_service.py`, etc.) The justfile also exposes a `local-project-index-directory-delete-test` recipe — use it.

**Run commands (exact):** `just test` (full gate, SQLite+Postgres) · `just test-sqlite` · `just test-unit-sqlite` · `just test-int-sqlite` · `just fast-check` (ruff `--fix` + format + `ty`) · `just check` (`fix`+`format`+`typecheck`).

**Prove this change (exact commands + tests):**
- `just check` — green.
- `just test-unit-sqlite` — green, including the new case: delete a file → `bm reindex` (no `--full`) → entity **and** search-index rows gone; plus "transient FS error does not delete."
- `just test` (SQLite + Postgres) — green, so the cascade works on both backends.

**Commits:** sign every commit `git commit -s` (DCO). One customization = one commit. (This is a `fix:`, not `feat:`.)

## Migration Plan

1. Write the failing reproduction test (delete → incremental reindex → assert entity + search row gone).
2. If it fails: root-cause the stage (detection / cascade / search refresh) and fix in the shared pipeline (not the CLI flag). If it passes: the deliverable is the regression test; document the version where the bug was present.
3. Confirm `local_watch.py` `Change.deleted` cascades; fix as a sub-step if not.
4. `just check` + `just test` green → commit (`git commit -s`, `fix:` prefix).
5. **Rollback:** revert the pipeline edit. No schema/data migration — fully reversible (the next `--full` reindex rebuilds correct state regardless).

## Open Questions

- **Root cause is an implement-time finding** (by design — see D1). The candidate locations: the delete cascade not reaching `search_index`; `apply_project_index_delete_batch` incompleteness under incremental conditions; a search refresh reading a stale snapshot; or the bug being version-specific.
- Verify-item: does `index/local_watch.py` invoke the full delete cascade on `Change.deleted`? If not, that is a sub-fix in the same commit.
- Verify-item: do entity vs. search-index deletes share one cascade path, or are they separate (relevant to D3)?
