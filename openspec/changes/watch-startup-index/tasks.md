## Implementation tasks

- [x] **1. Resolve the `Project` row in `_run_watcher`.** Edit `src/basic_memory/cli/commands/watch.py::_run_watcher` (`:208`): after obtaining `session_maker`, fetch the constrained project's `Project` ORM row (via `ProjectRepository` + a scoped session, mirroring `initialize_file_indexing`'s `get_active_projects` + name filter). Handle: not-found → clear error; cloud / not-locally-syncable (`app_config.is_locally_syncable(name, path)`) → set a `locally_indexable=False` flag (watch only). Verify: `uv run ty check src/basic_memory/cli/commands/watch.py` clean.
- [x] **2. Add materialization recovery.** In `_run_watcher`, when `locally_indexable`, call `await recover_project_materializations(project, session_maker)` before the watch loop. Import from `basic_memory.services.initialization` (`read_cache` defaults to `None` — omit it). Verify import resolves: `uv run python -c "from basic_memory.services.initialization import recover_project_materializations, run_initial_project_index; print('ok')"`.
- [x] **3. Start the concurrent background initial index.** In `_run_watcher`, when `locally_indexable`, create `index_task = asyncio.create_task(run_initial_project_index(project, runtime_factory=LocalProjectIndexRuntimeFactory()))` (import `LocalProjectIndexRuntimeFactory` from `basic_memory.index.local_project`). Hold `index_task` in scope reachable from the stop handler.
- [x] **4. Cancel the background task on shutdown.** Extend `_request_stop` (`:242`) / the cancellation path so a pending `index_task` is cancelled before the loop closes (avoid "Task was destroyed but it is pending"). Leave `await watch_service.run()` (`:252`) unchanged.
- [x] **5. Static + type gate.** `just fast-check` (ruff `--fix` + format + `ty`). If the `just` shim is broken in the worktree, use `uv run ruff check . --fix && uv run ruff format . && uv run ty check src tests test-int`.
- [x] **6. Integration test — the defining regression.** Extend `test-int/cli/test_watch.py`: create/edit a note file while no watcher is running, then start `bm watch --project <name>`, and assert the edit is indexed (entity/search row present) after start **without** any further file event. (This is the behavior that does not hold today and proves the change.)
- [x] **7. Integration test — task lifecycle.** Extend `test-int/cli/test_watch.py`: start `bm watch`, stop it while the background index could be running, and assert no leaked/destroyed-pending task (clean shutdown).
- [x] **8. Smoke gate.** `just test-smoke` green (no regression to the MCP file-indexing smoke flow).
- [x] **9. Targeted gate + commit.** Run `just check` (ruff + ty), then the **targeted** watch integration tests (`uv run pytest test-int/cli/test_watch.py -x`), then `just test-smoke`; all green. **Do NOT run the broad `just test-sqlite` / `just test-int-sqlite`** — the full integration gate is deferred (the fork's standing decision: verify on the changed surface only, as with fts_matched). Then `git commit -s -m "feat(cli): bm watch indexes on startup, replicating the MCP"` (DCO signed). One customization = one commit.

## Acceptance (verbatim)

```bash
just check                                   # green: ruff + format + ty
uv run pytest test-int/cli/test_watch.py -x  # green: pre-start-edit regression + task-cancellation
just test-smoke                              # green: MCP smoke flow unbroken
# DEFERRED: just test-sqlite / just test-int-sqlite (full integration gate) — run later / under Docker.
```

- Integration (`test-int/cli/test_watch.py`): a pre-start edit is indexed after `bm watch` starts (no further event); clean shutdown cancels the background index task.

## Notes

- **Reuse, do not reimplement** — call `recover_project_materializations` + `run_initial_project_index` from `services/initialization.py`; both backends and the MCP use them, so this is backend-neutral by construction.
- **Coverage:** `_run_watcher` lives in `cli/**` (omitted) → validated by integration/smoke, not unit coverage. Do not relocate into a covered module.
- **No schema migration, no WatchService/lock/stop/status change.** Rollback = revert `_run_watcher` to its C2 form.
- **Deferred broad gate:** the full SQLite suite (`just test-sqlite` / `just test-int-sqlite`) and Postgres (`just test`) are deferred — verify on the changed surface only (the watch integration tests + smoke), matching the fork's standing decision (see fts_matched). The full gate runs later / under Docker.


## Implementation log

- **Done.** `_run_watcher` now resolves the `Project` ORM row (`get_active_projects` + name filter), guards with `is_locally_syncable` (not-found → error log + watch only; non-local → info log + watch only), then — only when locally indexable — awaits `recover_project_materializations(project, session_maker)` and starts `run_initial_project_index(project, runtime_factory=LocalProjectIndexRuntimeFactory())` as a tracked background task. `watch_service.run()` is unchanged.
- **Cancellation.** `index_task` is held in `_run_watcher` scope and cancelled in `_request_stop` (before the main task) on the SIGTERM path, mirroring the MCP. No new lock/mutex; the per-project watch lock is untouched.
- **Verify-items resolved.** `recover_project_materializations` accepts the CLI `session_maker` without `read_cache` (keyword-optional, default `None`) — confirmed. The background task + cancellation composes cleanly with `asyncio.run`'s teardown (no "Task was destroyed but it is pending") — confirmed by `test_run_watcher_cancels_background_index_on_stop`.
- **DB alignment (test note).** `engine_factory` sets `db._engine`/`db._session_maker`; `get_or_create_db` returns the cached engine regardless of path, so both `_run_watcher` and `run_initial_project_index`'s dependency provider write to the test DB — no patching of `get_or_create_db` needed in the lifecycle test.
- **Gates.** `uv run ruff check` + `uv run ty check` clean on the two changed files; `uv run pytest test-int/cli/test_watch.py -x` → 15 passed (incl. the pre-start-edit regression + task-cancellation); `just test-smoke` → 1 passed. Broad `just test-sqlite`/`just test-int-sqlite` deferred per the standing fork decision.
- **Review fix (parity).** The background index task now wraps `run_initial_project_index` in an inner `index_project_background(project)` coroutine with try/except + `logger.error`, mirroring the MCP's `services/initialization.py` guard verbatim — so a non-cancellation scan failure is logged (not a silent "Task exception was never retrieved") without affecting the watch loop. `CancelledError` (a `BaseException`) is not caught, so SIGTERM shutdown still propagates cleanly. Covered by `test_run_watcher_logs_background_index_error_without_propagating`.