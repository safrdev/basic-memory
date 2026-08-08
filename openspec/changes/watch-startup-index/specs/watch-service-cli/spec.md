## ADDED Requirements

### Requirement: `bm watch` indexes on startup, replicating the MCP

When `bm watch` starts for a project, it SHALL run the MCP file-indexing startup recipe for that project before/concurrent with watching: it SHALL recover stuck note materializations, then start an initial incremental project index, then run the watch loop. This makes `bm watch` a faithful standalone equivalent of the MCP's file-indexing runtime, so file edits that occurred while the watcher was down are indexed on the next start rather than silently dropped.

#### Scenario: An edit made before start is indexed

- **WHEN** a note file is edited (or created/deleted) while no watcher is running
- **AND** `bm watch --project <name>` is then started
- **THEN** that edit is indexed after start (its entity/search row reflects the change) without any further file event

#### Scenario: Startup index is incremental, not a full rebuild

- **WHEN** `bm watch` starts
- **THEN** the initial project index is an incremental pass (`run_initial_project_index` / `run_local_project_index_for_project` with default `force_full=False`), not a `--full` rebuild

### Requirement: Materialization recovery runs on startup

Before the initial project index, `bm watch` SHALL recover stuck note materializations and lost cleanup for its project (the same `recover_project_materializations` the MCP runs on startup), so a crash between accepting a DB snapshot and writing the markdown file does not leave the project in a half-written state.

#### Scenario: Stuck materialization is recovered on start

- **WHEN** a prior `bm watch` (or MCP) process exited with a note in a writing/pending/failed materialization state
- **AND** `bm watch --project <name>` is started
- **THEN** the stuck materialization is re-driven to convergence before the initial index scans

### Requirement: The startup index runs concurrently with the watch loop

`bm watch` SHALL start the initial project index as a background task concurrent with the watch loop (mirroring the MCP), not as a blocking pre-scan. The background index task SHALL be cancelled on shutdown (SIGTERM or `bm watch ... stop`) so it does not outlive the watcher.

#### Scenario: Watch loop is not blocked by the startup scan

- **WHEN** `bm watch` starts
- **THEN** `watch_service.run()` proceeds without waiting for the initial project index to finish (the index runs concurrently as a tracked background task)

#### Scenario: Startup index task is cancelled on stop

- **WHEN** `bm watch` is stopped (SIGTERM or `bm watch ... stop`) while the background initial index is still running
- **THEN** the background index task is cancelled (no leaked task)

### Requirement: Startup indexing reuses the MCP functions

`bm watch` SHALL obtain its startup indexing by calling the existing `recover_project_materializations` and `run_initial_project_index` from `services/initialization.py` (with `LocalProjectIndexRuntimeFactory`), the same functions the MCP uses. It SHALL NOT reimplement project indexing.

#### Scenario: No duplicated indexing logic

- **WHEN** the change is applied
- **THEN** `bm watch`'s startup recipe calls `recover_project_materializations` and `run_initial_project_index`; no new scan/index implementation is introduced

### Requirement: Non-indexable projects watch only

If the constrained project is a cloud project or is not locally syncable (`is_locally_syncable` is false), `bm watch` SHALL skip the startup index for it and run the watch loop only (there are no local files to scan), mirroring the MCP's `is_locally_syncable` guard. A project name that resolves to no project SHALL produce a clear error.

#### Scenario: Cloud / non-local project skips indexing

- **WHEN** `bm watch --project <cloud-only-name>` is started
- **THEN** no local startup index runs and the watcher starts (or reports it has nothing local to watch, per existing behavior)
