# Tasks — `bm watch` CLI command

_Implementation steps for Customization 2. Each task names the exact file/symbol and is independently verifiable. `WatchService` is consumed unchanged. Convention reference: see `design.md` → "Upstream conventions — contributing & testing". Recall: `cli/**`, `watch_service.py`, `services/initialization.py` are coverage-omitted — validate via integration/smoke, not unit coverage._

## 1. New command module — `src/basic_memory/cli/commands/watch.py`

- [ ] 1.1 Create a Typer sub-app `watch_app = typer.Typer(...)` with `invoke_without_command=True` so `bm watch --project X` runs the watcher with no subcommand.
- [ ] 1.2 Run callback: resolve config via the CLI container (`ConfigManager().config`); apply `--debounce` via `config.model_copy(update={"index_delay": N})` when given.
- [ ] 1.3 Build watcher deps the same way `initialize_file_indexing` does — DB session maker (`db.get_or_create_db(...)`), `ProjectRepository`, `LocalWatchEventIndexRuntimeFactory` — then construct `WatchService(app_config=..., project_repository=..., session_maker=..., constrained_project=<project>)`.
- [ ] 1.4 Acquire the per-project `filelock` on `.watch-<project>.lock` (in the project's BM data dir) with `timeout=0`; store the PID in/alongside the lock; refuse with a clear error (holding PID + `status`/`stop` hint) if already held.
- [ ] 1.5 `await watch_service.run()` in the foreground (async entry — run under `asyncio.run` or the project's existing async CLI runner).
- [ ] 1.6 `stop` subcommand: read the holding PID from the lock; send `SIGTERM`; report stopped or "no watcher running".
- [ ] 1.7 `status` subcommand: read + print the `WATCH_STATUS_JSON` (`WatchServiceState`); report "not running" when absent.

## 2. Register the command

- [ ] 2.1 In `src/basic_memory/cli/commands/watch.py`, register the sub-app: `app.add_typer(watch_app, name="watch")` (import `app` from `basic_memory.cli.app`, matching the `orphans.py` pattern).
- [ ] 2.2 Add `watch` to the import block in `src/basic_memory/cli/main.py` (the `from basic_memory.cli.commands import (...)` list, ~lines 18–37).

## 3. Server-side lock check

- [ ] 3.1 In `src/basic_memory/services/initialization.py::initialize_file_indexing`, before `await watch_service.run()`, check the per-project `.watch-<project>.lock` for each active project; skip starting the in-process watcher for projects whose lock is held by an external `bm watch` (initial background indexing may still run). Keep the change localized to this function.

## 4. Integration / smoke tests (NOT unit coverage — paths are omitted)

- [ ] 4.1 Add `test-int/cli/test_watch.py`:
  - start watcher for a project → externally edit a tracked file → assert it reindexes within ~debounce ms;
  - second `bm watch` on the same project refuses (lock held);
  - `bm watch ... stop` stops the process and releases the lock;
  - `bm watch ... status` reports running / not-running correctly;
  - different projects watch independently.
- [ ] 4.2 Keep existing `tests/index/test_local_watch_*` parity tests green.
- [ ] 4.3 Confirm the server-side lock check does not break normal MCP startup (server starts its own watcher when no external lock is held).

## 5. Gate & commit

- [ ] 5.1 Run `just check` (ruff `--fix` + format + `ty`); the new `watch.py` and the `initialization.py` edit must typecheck.
- [ ] 5.2 Run `just test-int-sqlite` — green, including `test-int/cli/test_watch.py`.
- [ ] 5.3 Run `just test-smoke` — green.
- [ ] 5.4 Manual proof: `bm watch --project liberator --debounce 500 &`; external edit reindexes; `bm watch --project liberator stop` releases the lock; a second watcher refuses while the first holds it.
- [ ] 5.5 Commit as one atomic commit, signed: `git commit -s -m "feat: expose WatchService as standalone bm watch CLI command"`.
