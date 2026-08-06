## Why

BM's `WatchService` (`src/basic_memory/index/watch_service.py`) — `watchfiles`-based, debounced, ignore-aware, project-routed, error-recovering, status-JSON-emitting — is fully built but only ever starts **inside the MCP/API server process** (`services/initialization.py` → `initialize_file_indexing` → `await watch_service.run()`). We run CLI-only (no MCP server), so the watcher never runs, and external edits (Obsidian, a `git pull`, an external editor, a deletion) are not reindexed. Our interim omp `auto-reindex` hook only catches omp tool calls, not those external edits. We need `bm watch` to run the watcher as a standalone process. This unblocks real-time indexing for CLI-only deployments now; upstream contribution is deferred.

**Acceptance bar (one line):** `bm watch --project liberator --debounce 500` indexes an external edit (Obsidian / `git pull`) within ~debounce ms; `bm watch --project liberator stop` releases the lock; a second watcher on the same project refuses; `just check` + `just test-int-sqlite` + `just test-smoke` are green.

## What Changes

- **New CLI command `bm watch`.** A new file `src/basic_memory/cli/commands/watch.py` (~50–90 lines) instantiates the **existing, unchanged** `WatchService` and runs it. Subcommands/flags: `bm watch --project <name> [--debounce <ms>]` (run), `bm watch --project <name> stop` (stop via PID), `bm watch --project <name> status` (read the status JSON). **`WatchService` is not modified** — its public surface (`__init__(app_config, project_repository, session_maker, quiet=, event_index_runtime_factory=, constrained_project=)`, `async run()`, `write_status()`) already supports everything we need.
- **`--debounce` overrides `index_delay` for this instance only.** `--debounce N` produces `config.model_copy(update={"index_delay": N})` before passing the config to `WatchService`. No `.bmconfig.json`, no config-architecture change — the global `BasicMemoryConfig` singleton stays a singleton.
- **`constrained_project` wires `--project`.** `WatchService` already takes `constrained_project` and filters to that project in `_select_projects_to_watch()`. The command passes `--project` straight through.
- **Cross-process lock (filelock).** A `filelock.FileLock` on `.watch-<project>.lock` (in the project's data dir) is acquired on start; held for the life of the process and **auto-released on process death** (filelock is an OS advisory lock — the same library/pattern BM already uses for inbox flushes in `hooks/inbox.py`). `bm watch start` refuses with a clear error if the lock is already held.
- **Server-side lock check.** `services/initialization.py` (`initialize_file_indexing`) checks the lock before starting its own in-process watcher, so the MCP server and `bm watch` cannot double-watch one project.
- **Command registration.** Add `watch` to the import block in `src/basic_memory/cli/main.py`; register a Typer sub-app (`app.add_typer(watch_app, name="watch")`) so `bm watch` (run, via `invoke_without_command=True`), `bm watch stop`, and `bm watch status` all resolve.

## Capabilities

### New Capabilities

- `watch-service-cli`: a standalone `bm watch` CLI command that runs the existing `WatchService` for one project, with per-instance debounce override, a cross-process lock that prevents double-watching, and `stop`/`status` subcommands.

### Modified Capabilities

<!-- None — no existing specs under openspec/specs/. -->

## Impact

- **Code — new file:** `src/basic_memory/cli/commands/watch.py` (the command: build deps, acquire lock, construct `WatchService`, `await run()`; `stop` reads PID + SIGTERMs; `status` prints the `WATCH_STATUS_JSON`).
- **Code — edited:** `src/basic_memory/cli/main.py` (add `watch` to the `from basic_memory.cli.commands import (...)` block); `src/basic_memory/services/initialization.py` (lock check before `watch_service.run()`).
- **Code — NOT modified:** `src/basic_memory/index/watch_service.py` (the class is complete; we consume it as-is).
- **Dependencies:** none added — `filelock>=3.12` is already declared and used (`hooks/inbox.py`).
- **Coverage:** `cli/**`, `watch_service.py`, and `services/initialization.py` are all on the **coverage-omit** list. → This customization is validated by **integration/smoke tests, not unit coverage**. Do not fight the omit list; do not relocate code into a covered module to force coverage.
- **Tests:** new `test-int/cli/test_watch.py` (start/stop/status + lock contention); lean on existing `tests/index/test_local_watch_*` parity tests.
- **What retires when this ships:** the omp `auto-reindex.ts` hook (its `extractMdPaths()`, edit-path parsing, `Bun.spawn(["bm","reindex"])` calls). `bm watch` catches ALL file changes — strictly better.
- **No architecture change:** expose-a-capability, one commit.
