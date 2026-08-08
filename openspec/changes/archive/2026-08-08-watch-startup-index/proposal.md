## Why

`bm watch` (shipped as C2) runs `WatchService.run()` only — it watches for file changes from the moment it starts and **ignores everything that changed while it wasn't running**. The MCP server does not have this gap: on startup `initialize_file_indexing` (`services/initialization.py:204`) runs, per project, `recover_project_materializations(...)` then `run_initial_project_index(...)` as a background task, and only then `await watch_service.run()`. So a CLI-only deployment (no MCP server) that starts `bm watch` after external edits (Obsidian, `git pull`, a deletion) silently misses those edits until the next live file event. We want `bm watch` to be a faithful standalone replacement for the MCP's file-indexing runtime — "the bm way" — so it must replicate the MCP startup recipe, not just the watch loop. Upstream contribution is deferred.

**Acceptance bar (one line):** `bm watch --project <name>` runs the MCP startup recipe for that project (recover stuck materializations + an initial incremental project index as a background task) before/concurrent with watching, so a file edited while the watcher was down is indexed on the next `bm watch` start; `just check` + `just test-int-sqlite` + `just test-smoke` are green.

## What Changes

- **Replicate the MCP startup recipe inside `bm watch`.** In `_run_watcher` (`src/basic_memory/cli/commands/watch.py:208`), before `await watch_service.run()`, do for the constrained project exactly what `initialize_file_indexing` does for each active project:
  1. Resolve the `Project` ORM row for `--project` (today `_run_watcher` only holds the name string; fetch via `ProjectRepository`, mirroring `initialize_file_indexing`'s `get_active_projects` + `constrained_project` filter).
  2. `await recover_project_materializations(project, session_maker)` — recover stuck note writes / lost cleanup left by a prior crash.
  3. Start `run_initial_project_index(project, runtime_factory=LocalProjectIndexRuntimeFactory())` as a **background task** (concurrent with the watch loop, exactly as the MCP does — not a blocking pre-scan), tracked so it is cancelled on shutdown.
  4. `await watch_service.run()` (unchanged).
- **Reuse, do not duplicate.** Both `recover_project_materializations` and `run_initial_project_index` already live in `src/basic_memory/services/initialization.py` (`:53`, `:31`). The change imports and calls them; it does not reimplement indexing.
- **No cache (for now).** The MCP injects a shared `read_cache`; `bm watch` passes `None` (perf-only difference, decided out of scope this round).
- **Always index on start (mirror the MCP).** The MCP has no flag to skip startup indexing, so neither does `bm watch`. A user who just ran `bm reindex` pays one redundant incremental pass — the same cost the MCP has, accepted as the faithful-replication tradeoff.

## Capabilities

### New Capabilities

<!-- None — this extends the existing `watch-service-cli` command, not a new command. -->

### Modified Capabilities

- `watch-service-cli`: gains a startup-indexing requirement. `bm watch` SHALL run the MCP file-indexing startup recipe for its constrained project (materialization recovery + a concurrent background initial project index) before watching, so it is a faithful standalone replacement for the MCP's file-indexing runtime and no longer misses edits that happened between restarts.

## Non-goals

- **Not a `--no-sync` / skip flag.** The MCP always indexes on start; faithful replication means `bm watch` does too. A skip flag is a possible future enhancement, out of scope here.
- **Not threading the `read_cache`.** The MCP's shared semantic cache is a perf optimization; `bm watch` passes `None` (decided this round). No correctness impact.
- **Not changing `WatchService`, the lock, `stop`, or `status`.** Those are unchanged from C2 — the startup index runs before the (unchanged) watch loop and is cancelled on the same SIGTERM path.
- **Not changing the MCP path.** `initialize_file_indexing` is untouched; this is a CLI-side replication of its recipe.
- **Not a full (`--full`) rebuild on start.** The startup pass is incremental (`run_initial_project_index` → `run_local_project_index_for_project` with default `force_full=False`), matching the MCP. Full rebuild stays `bm reindex --full`.
- **Not multi-project.** `bm watch` is single-project (`constrained_project`); the recipe runs for that one project only.

## Impact

- **Code — edited:** `src/basic_memory/cli/commands/watch.py::_run_watcher` (`:208-252`) — add Project resolution + `recover_project_materializations` + a tracked background `run_initial_project_index`, then the unchanged `watch_service.run()`. Wire the background task into the existing SIGTERM/cancel shutdown path so it does not leak.
- **Imports (already exist, reused):** `services/initialization.py::{recover_project_materializations, run_initial_project_index}`; `index/local_project.py::LocalProjectIndexRuntimeFactory`.
- **Project resolution:** fetch the single `Project` by constrained name (handle: not-found → clear error; cloud / not-locally-syncable → skip indexing, watch only — mirror `initialize_file_indexing`'s `is_locally_syncable` guard).
- **Coverage:** `cli/**` is on the coverage-omit list → validated by **integration/smoke tests, not unit coverage** (same as the rest of C2). Do not relocate code into a covered module to force coverage.
- **Tests:** extend `test-int/cli/test_watch.py` (the C2 suite) — assert an edit made *before* `bm watch` starts is indexed after start (the regression that defines this change); assert the background index task is cancelled on stop.
- **Scope: feature, one commit.** No schema change; no architecture change — it calls existing functions.

*Guiding principle:* build to our need; upstream deferred; acceptance is "works for us, cleanly." `bm watch` becomes a true standalone equivalent of the MCP file-indexing runtime — recover + index-once + watch — so CLI-only deployments stop silently dropping edits between restarts.
