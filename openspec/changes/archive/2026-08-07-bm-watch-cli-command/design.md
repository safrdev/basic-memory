## Context

BM's `WatchService` (`src/basic_memory/index/watch_service.py`) is a complete, production watcher:

- `watchfiles.awatch()` loop with `debounce=self.app_config.index_delay` and a `watch_filter`.
- `constrained_project` parameter already filters `_select_projects_to_watch()` to one project.
- Per-project ignore patterns via `load_gitignore_patterns` (cached).
- Error recovery (sleep + retry) and config-reload restart (`watch_project_reload_interval`).
- Status: `write_status()` serializes `WatchServiceState` to `app_config.data_dir_path / WATCH_STATUS_JSON`.

Its constructor signature:
```python
WatchService(
    app_config: BasicMemoryConfig,
    project_repository: ProjectRepository,
    session_maker: async_sessionmaker[AsyncSession],
    quiet: bool = False,
    event_index_runtime_factory: WatchEventIndexRuntimeFactory | None = None,
    constrained_project: str | None = None,
    excluded_projects: Sequence[str] | None = None,  # added by this change (server-side deferral)
)
```

It is started **only** inside the server process: `services/initialization.py::initialize_file_indexing` builds the deps (db session, `ProjectRepository`, the `LocalWatchEventIndexRuntimeFactory`), constructs `WatchService`, and calls `await watch_service.run()` (which blocks — runs until stopped). We run CLI-only, so this path never executes and external edits are not reindexed.

The command needs the same dependency wiring the server uses: a DB session maker, a `ProjectRepository`, the event-index runtime factory, and the resolved `BasicMemoryConfig`. The CLI already has a composition point for config (`cli/container.py::CliContainer.create()` → `ConfigManager().config`); the DB session/runtime factories are built the same way `initialize_file_indexing` builds them. `filelock` (`filelock>=3.12`) is already a declared dependency and is used in `hooks/inbox.py` for exactly this kind of OS-advisory, death-released lock.

## Goals / Non-Goals

**Goals:**
- `bm watch --project <name>` runs the existing `WatchService` for one project as a standalone foreground process.
- `--debounce <ms>` overrides `index_delay` for that instance only (no global config mutation).
- A cross-process lock prevents two watchers (MCP server vs. `bm watch`, or two `bm watch`) on the same project.
- `bm watch --project <name> stop` stops a running watcher; `bm watch --project <name> status` prints its status.
- `WatchService` is consumed unchanged. One commit.

**Non-Goals:**
- **Lifecycle management is out of scope for the fork.** Something must guarantee `bm watch` is running (or edits silently stop reindexing — a regression vs. the in-process `auto-reindex.ts`). The fork delivers `bm watch` + the lock **only**. Lifecycle (an omp session-start hook that starts/ensures the watcher; a macOS `launchd` LaunchAgent / Linux systemd user unit for when no omp session is open) is a **separate deliverable in our own repo**, not built by this change. Documented upgrade paths:
  - **A1 (now, separate repo):** omp extension session-start hook checks the lock / `bm watch status` and starts the watcher if absent. Guarantee holds **while an omp session is open**.
  - **A2 (later, optional):** promote to a persistent OS service (`launchd` LaunchAgent / systemd user unit) if we need edits made with no omp session running caught. At that point A1 retires.
- **No per-project config architecture.** `ConfigManager().config` stays a global singleton. The only per-project tuning is the `--debounce` instance flag. (Contrast: `.bmconfig.json` / per-project config is an architecture change we explicitly declined — see the idea file's "What We DON'T Touch".)
- **No change to `WatchService` internals.** No new debounce/config plumbing inside the class.
- **No upstream reshape.** We build what serves CLI-only deployments now.

## Decisions

**D1 — Reuse `WatchService` nearly unchanged; build the command + lock, plus one additive filter.** *Why:* the class already exposes `constrained_project`, `index_delay`-driven debounce, status JSON, and a blocking `run()`. Forking or subclassing it would invite rebase pain and duplicate working code. The command assembles the same deps the server assembles and calls `run()`. *One additive exception:* `WatchService` gains an optional `excluded_projects: Sequence[str] | None = None` constructor parameter (default none) so the server can defer per-project to an external `bm watch` (see D6). It is a 2-line, backward-compatible addition to `__init__`/`_select_projects_to_watch`; all existing callers (and `bm watch` itself) omit it and are unaffected. *Alternative considered:* keep `WatchService` byte-for-byte unchanged and make server deferral all-or-nothing — rejected: it reintroduces the core "edits go unindexed" regression for non-held sibling projects when a global server overlaps a single external watcher. *Alternative:* refactor a shared "build watcher deps" helper out of `initialize_file_indexing` — rejected (broader edit, marginal benefit); the command inlines the same few lines.

**D2 — `bm watch` is a Typer sub-app with `invoke_without_command=True`.** *Why:* matches the desired UX exactly — `bm watch --project liberator` runs (no subcommand), while `stop`/`status` are explicit subcommands. Registered via `app.add_typer(watch_app, name="watch")` in the command module; the module is imported by adding `watch` to the import block in `cli/main.py` (lines ~18–37). *Alternative:* three top-level commands (`bm watch-run`, `bm watch-stop`, …) — rejected: clutters the top-level namespace and breaks the `bm watch …` grouping the idea file specifies.

**D3 — `--debounce` via `config.model_copy(update={"index_delay": N})`.** *Why:* `BasicMemoryConfig` is a Pydantic model; `model_copy(update=…)` produces an isolated per-instance config without mutating the global singleton or persisting anything. Passed straight to `WatchService(app_config=…)`. *Alternative:* add a constructor debounce param to `WatchService` — rejected: unnecessary API growth; `index_delay` already flows through the config.

**D4 — Per-project `filelock` on `.watch-<project>.lock`, acquired on start, auto-released on death.** *Why:* filelock is an OS advisory lock released when the holding process exits (crash, SIGTERM, SIGKILL) — exactly the death-released semantics we need, and the same library BM already uses for inbox flushes (`hooks/inbox.py` uses `FileLock(..., timeout=0)`). Per-project granularity (not one global lock) lets different projects be watched by different processes. *Lock location:* the project's BM data dir (alongside `WATCH_STATUS_JSON`), so it is project-scoped and survives cwd changes.

**D5 — `stop` reads the PID from a separate `.watch-<project>.pid` file and sends SIGTERM.** *Why:* the running watcher's `asyncio` `stop_event` is in-process and unreachable from another process; the only robust cross-process stop is a signal. *PID storage:* the holder writes its PID to a **separate** `.watch-<project>.pid` file (not the lock file) after acquiring the lock — empirically, `filelock` clobbers the lock file's content on a *failed* `acquire()` (the probe path `stop`/`status`/a-second-`watch` take), so a PID written into the lock file would be wiped exactly when it is needed. `stop`/`status` gate on the OS advisory lock (`_lock_held`, the source of truth — released by the kernel on death) and then read the PID; `stop` `SIGTERM`s, the process exits, and filelock auto-releases. *Alternative:* poll a "stop flag" file the watcher checks — rejected: more moving parts, still needs the watcher to notice it; SIGTERM is simpler and the watcher already handles clean shutdown.

**D6 — Server-side per-project deferral via `excluded_projects`.** *Why:* without it, starting the MCP server while `bm watch` runs would spawn a second watcher on the same project (race on the DB, double-indexing). Before constructing its watcher, the server checks each active project's watch lock (`_watch_lock_held`), then passes the externally-held project names to `WatchService(excluded_projects=...)`. `_select_projects_to_watch` drops only those, so the server still watches every other project while deferring the held one to the external `bm watch` (the spec's "other projects are watched normally"). If *every* active project is externally held, the server skips its long-running watcher entirely; initial background indexing runs for all projects regardless. This is a localized edit to one function plus the additive `excluded_projects` parameter (D1). *Rejected alternative:* all-or-nothing server deferral (skip the watcher if any project is held) — it would leave non-held sibling projects unwatched, reintroducing the core regression.

## Risks / Trade-offs

- **[Edits stop reindexing if `bm watch` is not running]** → *Mitigation:* this is precisely the lifecycle gap; the fork ships the capability, and the A1 omp session-start hook (separate repo deliverable) closes it for in-session edits. Documented explicitly as out-of-scope here so it is not mistaken for a regression. The acceptance bar proves the capability, not the lifecycle.
- **[`stop` via SIGTERM is platform-dependent]** → `signal.SIGTERM` is POSIX; on Windows the equivalent is less clean. → *Mitigation:* our deployment is macOS/Linux; `windows` is a documented test marker. If Windows support is ever needed, fall back to process termination via the lock/PID plus `taskkill`. Out of scope now.
- **[Stale lock after a hard crash that doesn't release]** → filelock releases on process death in practice; a truly stuck lock (e.g. NFS hiccup) would block start. → *Mitigation:* `bm watch start` acquires with `timeout=0` and reports the holding PID + `bm watch status` hint so the user can `stop` or investigate. Do not auto-break locks (silent data risk).
- **[Coverage-omit interaction]** → `cli/**`, `watch_service.py`, `services/initialization.py` are omitted from coverage enforcement. → *Mitigation:* validate via integration/smoke (`test-int/cli/test_watch.py`, `just test-smoke`), not unit coverage. Do not relocate code into a covered module to force coverage.

## Upstream conventions — contributing & testing

_This is the team's first Python project. These conventions are reproduced here so an implementer works straight from the spec._

**Tooling:** `uv` (package manager) + `just` (task runner). Python 3.12+, full type hints, 100-char line max. Lint + format: `ruff`. Types: `ty` (pyright available). Setup: `just install` (→ `uv sync`).

**Tests — pytest, two homes:**
- `tests/` — unit; fast, mocked; in-memory SQLite for DB code. Unit tests live here mirroring the module path.
- `test-int/` — integration; real filesystem + real DB; SQLite **and** Postgres (testcontainers). Do not mock inside integration tests.
- `testpaths = ["tests", "test-int", "plugins"]`; `asyncio_mode = "strict"` → async tests need `@pytest.mark.asyncio`. Markers: `benchmark`, `slow`, `postgres`, `windows`, `smoke`, `semantic`, `live`.

**Coverage — "practical 100%":** `--cov=basic_memory` on by default; new code in covered modules must be covered. **Omitted from enforcement:** `cli/**`, `watch_service.py`, `db.py`, `services/initialization.py`, `sync/sync_service.py`, `background_sync.py`, `services/migration_service.py`, auth. → **This customization lives entirely in omitted paths** (`cli/commands/watch.py`, `services/initialization.py`, consuming `watch_service.py`). **Coverage burden is relaxed — validate via integration/smoke tests instead.** Do not fight the omit list and do not relocate code into a covered module to force coverage.

**Run commands (exact):** `just test` (full gate, SQLite+Postgres) · `just test-sqlite` · `just test-int-sqlite` · `just test-smoke` (MCP smoke flow) · `just fast-check` (ruff `--fix` + format + `ty`) · `just check` (`fix`+`format`+`typecheck`).

**Prove this change (exact commands + tests):**
- `just check` — green (the new `watch.py` must typecheck + lint even though it's coverage-omitted).
- `just test-int-sqlite` — green, including new `test-int/cli/test_watch.py` (start/stop/status + lock contention).
- `just test-smoke` — green (the CLI command must not break the MCP smoke flow, and the server-side lock check must not break normal server startup).
- Manual proof: `bm watch --project liberator --debounce 500 &`; edit a tracked file externally (or `git pull`); confirm it reindexes within ~debounce ms; `bm watch --project liberator stop` releases the lock; a second `bm watch --project liberator` refuses while the first holds the lock.

**Commits:** sign every commit `git commit -s` (DCO). One customization = one commit.

## Migration Plan

1. Create `src/basic_memory/cli/commands/watch.py` (Typer sub-app: run callback + `stop`/`status` commands).
2. Add `watch` to the import block in `src/basic_memory/cli/main.py`.
3. Add the per-project lock acquire (PID stored) in the run path; add the lock check in `services/initialization.py::initialize_file_indexing`.
4. Add `test-int/cli/test_watch.py`; run `just check` + `just test-int-sqlite` + `just test-smoke`.
5. **Rollback:** delete `watch.py`, remove the import line, revert the `initialization.py` check. No schema/data migration — fully reversible.

## Open Questions

- Implement-time verify-item (low risk): the exact `BasicMemoryConfig` field name for debounce is `index_delay` (used in `watch_service.py`); confirm `model_copy(update={"index_delay": N})` round-trips through `WatchService`. Trivial to confirm when wiring the command.
- Confirm `stop`'s PID read + `SIGTERM` behaves under the omp session lifecycle (A1, separate repo) — out of scope here.
