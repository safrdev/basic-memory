## Context

`bm watch`'s runner is `_run_watcher` (`src/basic_memory/cli/commands/watch.py:208`). Today it: gets a `session_maker`, constructs `WatchService(constrained_project=project, ...)`, installs a SIGTERM→cancel handler, and `await watch_service.run()`. It does **no** startup indexing — `WatchService.run()` (`index/watch_service.py:202`) is event-only (a `watchfiles` loop; `last_scan` is just a timestamp on event batches, not a directory scan). So edits between restarts are missed.

The MCP server's equivalent, `initialize_file_indexing` (`services/initialization.py:204`), does for each active project (`:275-348`):

1. `recover_project_materializations(project, session_maker, read_cache=...)` (`:279`) — synchronous, before the scan.
2. *(release startup barrier — N/A for CLI)*
3. `asyncio.create_task(run_initial_project_index(project, runtime_factory=LocalProjectIndexRuntimeFactory()))` (`:308-311`) — **background**, concurrent with the watcher.
4. `await watch_service.run()` (`:348`).

`run_initial_project_index` (`:31`) is a 15-line wrapper over `run_local_project_index_for_project(project, runtime_factory=...)` — **incremental** (no `force_full`), so it enqueues changed/deleted files and removes stale entries (the C4 guarantee). Both `recover_project_materializations` and `run_initial_project_index` are importable from `services/initialization.py`. `LocalProjectIndexRuntimeFactory` is the exact factory the MCP uses (`:254`).

The constrained project is resolved the same way the MCP filters: fetch active projects, filter by name (`initialize_file_indexing` does `get_active_projects` then `constrained_project` filter at `:262-263`).

## Goals / Non-Goals

**Goals:**
- `bm watch` runs the MCP startup recipe for its project: recover materializations + a concurrent background initial project index, then watch — a faithful standalone equivalent of the MCP file-indexing runtime.
- Reuse the existing functions; do not reimplement indexing.
- The background index task is cancelled cleanly on shutdown (SIGTERM / `stop`).
- One commit; no schema change; no change to `WatchService`, the lock, `stop`, or `status`.

**Non-Goals:**
- No `--no-sync` skip flag (MCP has none).
- No shared `read_cache` (passes `None`).
- No change to the MCP path or to multi-project support.
- Not a `--full` rebuild (incremental, matching the MCP).

## Decisions

**D1 — Reuse `recover_project_materializations` + `run_initial_project_index`, do not reimplement.** *Why:* both already exist in `services/initialization.py` and are exactly the MCP's recipe. Reimplementing would duplicate scan/index logic and drift. *Alternative:* call `run_local_project_index_for_project` directly — rejected: `run_initial_project_index` is the MCP's own thin wrapper and carries the canonical logging; calling it keeps `bm watch` and the MCP on identical code.

**D2 — Run the initial index as a background task concurrent with the watch loop (mirror the MCP), not a blocking pre-scan.** *Why:* the user asked to "replicate the MCP version," and the MCP starts indexing concurrently with `watch_service.run()` (`:308` then `:348`). A blocking pre-scan would diverge and add a window where the watcher is not yet live. *Tracking/cancellation:* hold the task in a local reference and cancel it on the same SIGTERM path that already cancels the watcher (`_request_stop` at `:242`), so a `stop` does not leak the index task. *Alternative:* sync-first (`await` before `run()`) — rejected as unfaithful; the blind window during scan is avoided by concurrency.

**D3 — Always index on start; no skip flag.** *Why:* the MCP has no flag to skip startup indexing, so faithful replication means `bm watch` always does it. A user who just ran `bm reindex` pays one redundant incremental pass — the same cost the MCP has. *Alternative:* add `--no-sync` — deferred (possible future enhancement; not in scope for "replicate the MCP").

**D4 — Pass `read_cache=None`.** *Why:* the MCP injects a host-owned shared semantic cache; constructing/holding one in a standalone CLI is extra plumbing for a perf-only gain. With `None` the runtime builds its own / recomputes — identical results. Decided out of scope this round.

**D5 — Resolve the `Project` by name with the MCP's guards.** *Why:* `_run_watcher` currently holds only the project *name string*; the recipe needs the `Project` ORM row. Fetch via `ProjectRepository` (mirroring `initialize_file_indexing`'s `get_active_projects` + name filter). Guards: not-found → clear error; cloud / not-locally-syncable (`app_config.is_locally_syncable`, the `:270` guard) → skip indexing, **watch only** (no local files to scan).

**D6 — Lock semantics unchanged.** *Why:* `bm watch` already holds the per-project watch lock and the MCP already defers to it (C2). Running the startup index does not touch the lock and cannot double-index against the server (the server skips held projects). No new mutual-exclusion.

## Risks / Trade-offs

- **[Background task leaks on abnormal exit]** → if the index task is not cancelled, it can outlive the intended stop. → *Mitigation:* D2 — cancel it on the existing SIGTERM/cancel path; the OS lock + process exit are the final backstop (same as the MCP's module-level task set).
- **[Redundant scan after `bm reindex`]** → a user who reindexes then starts `bm watch` pays one extra incremental pass. → *Mitigation:* accepted (D3) — identical to MCP cost; incremental, so cheap on an up-to-date index.
- **[Index + watch race]** → a file changed during the startup scan: the scan reads it at scan-time state; a change after scan-but-before-watch-start could be missed. → *Mitigation:* concurrency (D2) shrinks this vs. a pre-scan; the MCP has the same property. Negligible for a foreground watcher.
- **[Coverage]** → `_run_watcher` lives in `cli/**`, which is coverage-omitted. → *Mitigation:* validate via integration/smoke (the C2 pattern); do not relocate into a covered module.

## Upstream conventions — contributing & testing

_This is the team's first Python project. Conventions reproduced here so an implementer works straight from the spec._

**Tooling:** `uv` + `just`. Python 3.12+, full type hints, 100-char lines. Lint/format: `ruff`. Types: `ty`. (In a worktree where the `just` shim is broken, fall back to `uv run ruff` / `uv run ty check` / `uv run pytest`.)

**Tests:** `tests/` (unit, mocked) + `test-int/` (integration, real FS + DB; SQLite and Postgres via testcontainers). `asyncio_mode = "strict"` → async tests need `@pytest.mark.asyncio`. Markers: `benchmark`, `slow`, `postgres`, `windows`, `smoke`, `semantic`, `live`.

**Coverage — "practical 100%":** `cli/**`, `watch_service.py`, and `services/initialization.py` are **omitted** → this change is validated by **integration/smoke tests, not unit coverage**. Do not fight the omit list.

**Run commands (exact):** `just test` (full gate, SQLite+Postgres) · `just test-sqlite` · `just test-int-sqlite` · `just test-smoke` · `just fast-check` (ruff `--fix` + format + `ty`) · `just check` (`fix`+`format`+`typecheck`).

**Prove this change (exact commands + tests):**
- `just check` — green.
- `uv run pytest test-int/cli/test_watch.py -x` — green, including the **defining regression**: a file edited *before* `bm watch` starts is indexed after start (assert its entity/search row exists post-start without any further file event). (Targeted only — the broad `just test-int-sqlite` / `just test-sqlite` full gate is deferred, per the fork's standing decision; see fts_matched.)
- `just test-smoke` — green (no regression to the MCP smoke flow).
- Assert the background index task is cancelled on `stop` (no leaked task).

**Commits:** sign every commit `git commit -s` (DCO). One customization = one commit.

## Migration Plan

1. In `_run_watcher`, resolve the `Project` row for the constrained name (D5).
2. Add `recover_project_materializations(project, session_maker)` before the watch loop (D1).
3. Create a tracked background task running `run_initial_project_index(project, runtime_factory=LocalProjectIndexRuntimeFactory())` (D1, D2); cancel it in `_request_stop` / on cancellation.
4. Leave `await watch_service.run()` unchanged.
5. Extend `test-int/cli/test_watch.py` with the edit-before-start regression + the task-cancellation-on-stop assertion.
6. `just check` + targeted `uv run pytest test-int/cli/test_watch.py -x` + `just test-smoke` green → commit (`git commit -s`). (Broad `just test-sqlite` / `just test-int-sqlite` deferred.)
7. **Rollback:** revert `_run_watcher` to its C2 form (construct + `run()`). No schema/data migration — fully reversible.

## Open Questions

- Verify-item: confirm `recover_project_materializations`'s signature accepts the CLI's `session_maker` without the `read_cache` (it is keyword-optional — `read_cache=None` default). Expected yes.
- Verify-item: confirm the background task reference + cancellation composes with `asyncio.run`'s teardown in `run_with_cleanup` (no "Task was destroyed but it is pending" warning). Expected yes if cancelled in the SIGTERM path before the loop closes.
