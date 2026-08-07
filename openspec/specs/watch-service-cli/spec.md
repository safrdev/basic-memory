# watch-service-cli Specification

## Purpose
A standalone `bm watch` CLI command that runs the existing `WatchService` for one project (foreground, with per-instance debounce override), a cross-process `filelock` preventing double-watching (MCP server vs. `bm watch`), an additive `excluded_projects` filter enabling per-project server-side deferral, and `stop`/`status` subcommands.

## Requirements
### Requirement: `bm watch` runs the watcher for one project

A `bm watch` CLI command SHALL instantiate the existing `WatchService` for a single named project and run it in the foreground until stopped. The command SHALL pass the project name as `WatchService`'s `constrained_project` so only that project is watched. `WatchService` gains only an additive, backward-compatible `excluded_projects` filter (default none) so the MCP server can defer per-project to an external watcher; callers that omit it (including `bm watch`) observe no behavior change.

#### Scenario: Watch a named project
- **WHEN** `bm watch --project liberator` is run
- **THEN** a `WatchService` is constructed with `constrained_project="liberator"` and its `run()` is awaited in the foreground
- **AND** only the `liberator` project's file changes are indexed

#### Scenario: WatchService change is additive only
- **WHEN** the change is applied
- **THEN** `src/basic_memory/index/watch_service.py` gains only an optional `excluded_projects: Sequence[str] | None = None` constructor parameter (and the corresponding filter in `_select_projects_to_watch`), defaulted so all existing callers and behavior are unchanged

### Requirement: `--debounce` overrides debounce per instance

The `bm watch` command SHALL accept a `--debounce <ms>` option that overrides the watcher's debounce interval for that process only, without mutating or persisting the global config. The override SHALL be applied via an isolated copy of the config (e.g. `config.model_copy(update={"index_delay": N})`) passed to `WatchService`.

#### Scenario: Custom debounce takes effect
- **WHEN** `bm watch --project liberator --debounce 500` is run
- **THEN** the `WatchService` receives a config whose `index_delay` is `500`
- **AND** the global `ConfigManager().config.index_delay` is unchanged

#### Scenario: Default debounce when flag omitted
- **WHEN** `bm watch --project liberator` is run without `--debounce`
- **THEN** the watcher uses the global config's `index_delay`

### Requirement: A cross-process lock prevents double-watching

Starting a watcher for a project SHALL acquire an OS advisory lock (via `filelock`) named for that project (e.g. `.watch-<project>.lock` in the project's BM data dir). The lock MUST be auto-released when the holding process exits (crash, signal, or normal stop). If the lock is already held, the start SHALL refuse with a clear error naming the holding PID and pointing to `bm watch --project <name> status` / `stop`.

#### Scenario: Second watcher on the same project is refused
- **WHEN** `bm watch --project liberator` is already running
- **AND** a second `bm watch --project liberator` is started
- **THEN** the second start refuses without indexing
- **AND** reports the lock is held (with the holding PID)

#### Scenario: Lock releases on process exit
- **WHEN** a running `bm watch` is stopped (SIGTERM or `bm watch ... stop`)
- **THEN** the `.watch-<project>.lock` is released
- **AND** a subsequent `bm watch --project <name>` can start and acquire the lock

#### Scenario: Different projects are independently lockable
- **WHEN** `bm watch --project liberator` is running
- **THEN** `bm watch --project research` starts and runs independently (distinct per-project locks)

### Requirement: The MCP server defers to an external watcher

When the MCP/API server starts file indexing (`initialize_file_indexing`), it SHALL check the per-project watch lock before starting its own in-process watcher for each active project. For any project whose lock is already held by an external `bm watch`, the server SHALL skip starting its own long-running watcher for that project (initial background indexing may still proceed), so the server and `bm watch` never double-watch one project.

#### Scenario: Server skips a project held by `bm watch`
- **WHEN** `bm watch --project liberator` holds the lock
- **AND** the MCP server starts
- **THEN** the server does not start its own watcher for `liberator`
- **AND** other projects are watched normally by the server

#### Scenario: Server watches when no external watcher holds the lock
- **WHEN** no `bm watch` is running for `liberator`
- **AND** the MCP server starts
- **THEN** the server starts its own watcher for `liberator` as before

### Requirement: `bm watch stop` stops a running watcher

A `bm watch --project <name> stop` subcommand SHALL stop a running watcher for that project by reading the holding PID from the lock and sending a termination signal. The command SHALL report success (stopped) or the absence of a running watcher.

#### Scenario: Stop a running watcher
- **WHEN** `bm watch --project liberator` is running
- **AND** `bm watch --project liberator stop` is run
- **THEN** the running watcher receives a termination signal and exits
- **AND** the lock is released

#### Scenario: Stop with nothing running
- **WHEN** no watcher is running for `liberator`
- **AND** `bm watch --project liberator stop` is run
- **THEN** the command reports that no watcher is running (no error thrown)

### Requirement: `bm watch status` reports watcher status

A `bm watch --project <name> status` subcommand SHALL report the current state of the watcher for that project, sourced from the status JSON the watcher writes (`WatchServiceState` / `WATCH_STATUS_JSON`), including whether it is running, start time, and the last events. It SHALL indicate when no watcher is running.

#### Scenario: Status of a running watcher
- **WHEN** `bm watch --project liberator` is running
- **AND** `bm watch --project liberator status` is run
- **THEN** the command prints the watcher's running state and recent events

#### Scenario: Status with nothing running
- **WHEN** no watcher is running for `liberator`
- **AND** `bm watch --project liberator status` is run
- **THEN** the command reports that no watcher is running

