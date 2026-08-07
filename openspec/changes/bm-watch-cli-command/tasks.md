# Tasks — `bm watch` CLI command

_Implementation steps for Customization 2. Each task names the exact file/symbol and is independently verifiable. `WatchService` is consumed unchanged. Convention reference: see `design.md` → "Upstream conventions — contributing & testing". Recall: `cli/**`, `watch_service.py`, `services/initialization.py` are coverage-omitted — validate via integration/smoke, not unit coverage._

## 1. New command module — `src/basic_memory/cli/commands/watch.py`

- [x] 1.1 Create a Typer sub-app `watch_app = typer.Typer(...)` with `invoke_without_command=True` so `bm watch --project X` runs the watcher with no subcommand.
- [x] 1.2 Run callback: resolve config via the CLI container (`ConfigManager().config`); apply `--debounce` via `config.model_copy(update={"index_delay": N})` when given.
- [x] 1.3 Build watcher deps the same way `initialize_file_indexing` does — DB session maker (`db.get_or_create_db(...)`), `ProjectRepository`, `LocalWatchEventIndexRuntimeFactory` — then construct `WatchService(app_config=..., project_repository=..., session_maker=..., constrained_project=<project>)`.
- [x] 1.4 Acquire the per-project `filelock` on `.watch-<project>.lock` (in the project's BM data dir) with `timeout=0`; store the PID in/alongside the lock; refuse with a clear error (holding PID + `status`/`stop` hint) if already held.
- [x] 1.5 `await watch_service.run()` in the foreground (async entry — run under `asyncio.run` or the project's existing async CLI runner).
- [x] 1.6 `stop` subcommand: read the holding PID from the lock; send `SIGTERM`; report stopped or "no watcher running".
- [x] 1.7 `status` subcommand: read + print the `WATCH_STATUS_JSON` (`WatchServiceState`); report "not running" when absent.

## 2. Register the command

- [x] 2.1 In `src/basic_memory/cli/commands/watch.py`, register the sub-app: `app.add_typer(watch_app, name="watch")` (import `app` from `basic_memory.cli.app`, matching the `orphans.py` pattern).
- [x] 2.2 Add `watch` to the import block in `src/basic_memory/cli/main.py` (the `from basic_memory.cli.commands import (...)` list, ~lines 18–37).

## 3. Server-side lock check

- [x] 3.1 In `src/basic_memory/services/initialization.py::initialize_file_indexing`, before `await watch_service.run()`, check the per-project `.watch-<project>.lock` for each active project; skip starting the in-process watcher for projects whose lock is held by an external `bm watch` (initial background indexing may still run). Keep the change localized to this function.

## 4. Integration / smoke tests (NOT unit coverage — paths are omitted)

- [x] 4.1 Add `test-int/cli/test_watch.py`:
  - start watcher for a project → externally edit a tracked file → assert it reindexes within ~debounce ms;
  - second `bm watch` on the same project refuses (lock held);
  - `bm watch ... stop` stops the process and releases the lock;
  - `bm watch ... status` reports running / not-running correctly;
  - different projects watch independently.
- [x] 4.2 Keep existing `tests/index/test_local_watch_*` parity tests green.
- [x] 4.3 Confirm the server-side lock check does not break normal MCP startup (server starts its own watcher when no external lock is held).

## 5. Gate & commit

- [x] 5.1 Run `just check` (ruff `--fix` + format + `ty`); the new `watch.py` and the `initialization.py` edit must typecheck.
- [x] 5.2 Run `just test-int-sqlite` — green, including `test-int/cli/test_watch.py`.
- [x] 5.3 Run `just test-smoke` — green.
- [x] 5.4 Manual proof: `bm watch --project liberator --debounce 500 &`; external edit reindexes; `bm watch --project liberator stop` releases the lock; a second watcher refuses while the first holds it.
- [ ] 5.5 Commit as one atomic commit, signed: `git commit -s -m "feat: expose WatchService as standalone bm watch CLI command"`.

---

## Implementation notes (findings / decisions / deviations)

### Deviation — PID stored in a separate `.watch-<project>.pid` file, not in the lock file

**What:** design D5 / spec say "the lock file stores the PID on acquire". The implementation writes the holder PID to a **separate** `.watch-<project>.pid` file (alongside `.watch-<project>.lock` in the data dir). The `.lock` file holds only the `filelock` flock.

**Why:** `filelock` owns the lock file's *content* and clobbers it — empirically, a **failed** `acquire()` (the `Timeout` path that `stop`/`status`/a-second-`watch` take to probe a held lock) truncates the lock file to empty. So any PID the holder wrote into the lock file is wiped the moment another process probes the lock, making the PID unreadable exactly when `stop`/`status` need it. Verified by repro: holder writes its PID → a second process's `acquire()` raises `Timeout` → lock file content becomes `''`.

**Impact / contract preserved:** the mutual-exclusion + liveness source of truth is still the OS advisory lock (the flock in `.lock`, released by the kernel on process death) — unchanged. `stop` still reads the holder PID and `SIGTERM`s it; it only signals when the flock is genuinely held (so PID-reuse can't target an unrelated process). The intent of D5 (stop can find and signal the holder) is fully preserved; only the storage location moved.

### Decision — server-side deferral is per-project via an additive `excluded_projects` filter (review resolution)

**What:** `initialize_file_indexing` checks each active project's watch lock (`_watch_lock_held`), then passes the externally-held project names to `WatchService(excluded_projects=...)`. `_select_projects_to_watch` drops only those, so the server still watches every other project. If *every* active project is externally held, the server skips its long-running watcher entirely; initial background indexing runs for all projects regardless.

**Why this resolved a spec conflict:** the spec simultaneously required (a) `WatchService` unchanged and (b) per-project server deferral ("other projects are watched normally"). Those conflict — `WatchService` is monolithic (one `awatch` over all projects; its only filter is single `constrained_project`), so per-project exclusion is impossible without touching it. The first implementation chose all-or-nothing deferral to keep `WatchService` byte-for-byte unchanged, but review flagged that as a real regression: in the partial-overlap case (global server + `bm watch` on one of several projects) the non-held siblings go unwatched — exactly the "edits go unindexed" bug this change exists to fix. Resolved by giving `WatchService` one **additive, backward-compatible** parameter — `excluded_projects: Sequence[str] | None = None` (default none) + a 1-line filter in `_select_projects_to_watch`. All existing callers (and `bm watch`) omit it and are unaffected; the rebase surface is two lines. This honors the spec's per-project intent (b) and is rebase-friendly enough to relax (a). spec.md / proposal.md / design.md were updated to match (the "unchanged" requirement is now "additive only").

**Tested:** `test_server_deferral_excludes_only_held_projects` holds one project's lock and asserts the server (via `WatchService(excluded_projects=...)`) defers only it while a sibling stays watched; `test_watch_lock_held_reflects_external_holder` covers `_watch_lock_held` free/held/released. (`initialize_file_indexing` itself short-circuits on `is_test_env`, so the path is validated via these two components + their composition rather than the blocking `run()`.)

### Testing approach (per "lean on parity tests")

- The real `WatchService.run()` OS-event loop is `pragma: no cover` and the existing suite deliberately does not drive it (environment-dependent). So `test-int/cli/test_watch.py` proves the command's **dependency assembly** via `handle_changes` (mirroring `tests/index/test_local_watch_*`) and exercises the **lock/stop/status/refusal** surface with a separate holder subprocess (fcntl flock is per-process, so contention must come from another process, not the in-process `CliRunner`).
- The live reindex-within-debounce timing is covered by the **manual proof** (5.4), run against a throwaway project: watcher starts → second watcher refuses with the holding PID → an external edit reindexes (entity row appears) → `bm watch stop` SIGTERMs the holder and releases the lock → a fresh watcher can start. All green.
