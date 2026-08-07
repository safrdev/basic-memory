## Why

BM's `WatchService` (`src/basic_memory/index/watch_service.py`) — `watchfiles`-based, debounced, ignore-aware, project-routed, error-recovering, status-JSON-emitting — is fully built but only ever starts **inside the MCP/API server process** (`services/initialization.py` → `initialize_file_indexing` → `await watch_service.run()`). We run CLI-only (no MCP server), so the watcher never runs, and external edits (Obsidian, a `git pull`, an external editor, a deletion) are not reindexed. Our interim omp `auto-reindex` hook only catches omp tool calls, not those external edits. We need `bm watch` to run the watcher as a standalone process. This unblocks real-time indexing for CLI-only deployments now; upstream contribution is deferred.

**Acceptance bar (one line):** `bm watch --project liberator --debounce 500` indexes an external edit (Obsidian / `git pull`) within ~debounce ms; `bm watch --project liberator stop` releases the lock; a second watcher on the same project refuses; `just check` + `just test-int-sqlite` + `just test-smoke` are green.

## What Changes

- **New CLI command `bm watch`.** A new file `src/basic_memory/cli/commands/watch.py` instantiates `WatchService` and runs it. Subcommands/flags: `bm watch --project <name> [--debounce <ms>]` (run), `bm watch --project <name> stop` (stop via PID), `bm watch --project <name> status` (read the status JSON). `WatchService` is **minimally, additively modified**: it gains one optional constructor parameter, `excluded_projects: Sequence[str] | None = None` (default none), used only by the server-side deferral so it can skip projects owned by an external `bm watch`. The CLI command itself omits it and observes no behavior change; all existing callers are unaffected.
- **`--debounce` overrides `index_delay` for this instance only.** `--debounce N` produces `config.model_copy(update={"index_delay": N})` before passing the config to `WatchService`. No `.bmconfig.json`, no config-architecture change — the global `BasicMemoryConfig` singleton stays a singleton.
- **`constrained_project` wires `--project`.** `WatchService` already takes `constrained_project` and filters to that project in `_select_projects_to_watch()`. The command passes `--project` straight through.
- **Cross-process lock (filelock).** A `filelock.FileLock` on `.watch-<project>.lock` (in the project's data dir) is acquired on start; held for the life of the process and **auto-released on process death** (filelock is an OS advisory lock — the same library/pattern BM already uses for inbox flushes in `hooks/inbox.py`). `bm watch start` refuses with a clear error if the lock is already held.
- **Server-side per-project deferral.** `services/initialization.py` (`initialize_file_indexing`) checks each active project's watch lock before starting its in-process watcher and passes any externally-held project names as `WatchService(excluded_projects=...)`, so the server defers only those projects to the external `bm watch` while still watching every other project (the server and `bm watch` never double-watch one project). Initial background indexing still runs for all projects.
- **Command registration.** Add `watch` to the import block in `src/basic_memory/cli/main.py`; register a Typer sub-app (`app.add_typer(watch_app, name="watch")`) so `bm watch` (run, via `invoke_without_command=True`), `bm watch stop`, and `bm watch status` all resolve.

## Capabilities

### New Capabilities

- `watch-service-cli`: a standalone `bm watch` CLI command that runs the existing `WatchService` for one project, with per-instance debounce override, a cross-process lock that prevents double-watching, and `stop`/`status` subcommands.

### Modified Capabilities

<!-- None — no existing specs under openspec/specs/. -->

## Impact

- **Code — new file:** `src/basic_memory/cli/commands/watch.py` (the command: build deps, acquire lock, construct `WatchService`, `await run()`; `stop` reads PID + SIGTERMs; `status` prints the `WATCH_STATUS_JSON`).
- **Code — edited:** `src/basic_memory/cli/main.py` (add `watch` to the `from basic_memory.cli.commands import (...)` block); `src/basic_memory/services/initialization.py` (per-project lock check → `excluded_projects`).
- **Code — minimally modified (additive):** `src/basic_memory/index/watch_service.py` gains only the optional `excluded_projects` parameter + its filter in `_select_projects_to_watch` (defaulted; no behavior change for existing callers).
- **Dependencies:** none added — `filelock>=3.12` is already declared and used (`hooks/inbox.py`).
- **Coverage:** `cli/**`, `watch_service.py`, and `services/initialization.py` are all on the **coverage-omit** list. → This customization is validated by **integration/smoke tests, not unit coverage**. Do not fight the omit list; do not relocate code into a covered module to force coverage.
- **Tests:** new `test-int/cli/test_watch.py` (start/stop/status + lock contention); lean on existing `tests/index/test_local_watch_*` parity tests.
- **What retires when this ships:** the omp `auto-reindex.ts` hook (its `extractMdPaths()`, edit-path parsing, `Bun.spawn(["bm","reindex"])` calls). `bm watch` catches ALL file changes — strictly better.
- **No architecture change:** expose-a-capability, one commit.
