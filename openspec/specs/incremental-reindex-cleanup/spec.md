# incremental-reindex-cleanup Specification

## Purpose
The guarantee that an incremental `bm reindex` (no `--full`) removes DB and search-index state for files confirmed deleted from disk — matching `--full`'s full delete cascade (entity + observations + relations + search-index rows), while preserving conservative guards so a transient storage error never deletes a still-existing file.

## Requirements
### Requirement: Incremental reindex removes entries for deleted files

An incremental `bm reindex` (no `--full`) SHALL remove the DB entity and its observations, relations, and search-index rows for any file that is confirmed deleted from disk. After an incremental reindex, a deleted file's entity SHALL NOT appear in `bm search`, `bm orphans`, or `build-context` results. This SHALL match the behavior of `bm reindex --full`.

#### Scenario: Deleted file's entity is removed after incremental reindex
- **WHEN** a markdown file is deleted from a project
- **AND** `bm reindex` is run (no `--full`)
- **THEN** the file's entity row is gone from the database
- **AND** the entity no longer appears in `bm search` results
- **AND** the entity no longer appears in `bm orphans`

#### Scenario: Deleted file's search-index row is removed
- **WHEN** a markdown file is deleted from a project
- **AND** `bm reindex` is run (no `--full`)
- **THEN** the corresponding `search_index` row(s) are removed (not just the entity row)
- **AND** a search for the deleted file's content returns no result

#### Scenario: `--full` behavior is unchanged
- **WHEN** a markdown file is deleted from a project
- **AND** `bm reindex --full` is run
- **THEN** the entity and search-index rows are removed (existing behavior preserved)

### Requirement: Deletion only fires on confirmed absence

The incremental reindex delete step SHALL remove an entry only when the file's absence is positively confirmed. A transient storage error (network mount hiccup, permission error, rename-in-progress, unreadable directory) SHALL NOT cause deletion of still-existing files. The existing conservative guards (positive-absence verification; carry-through of unreadable files and directories through change detection) SHALL be preserved.

#### Scenario: Transient read error does not delete a still-existing file
- **WHEN** a file's stat/checksum raises a transient OS error during the scan
- **AND** the file still exists on disk
- **AND** `bm reindex` is run (no `--full`)
- **THEN** the file's entity and search-index rows are NOT removed

#### Scenario: Unreadable directory does not mass-delete its indexed files
- **WHEN** a project subdirectory cannot be listed during the scan (permission/mount error)
- **AND** `bm reindex` is run (no `--full`)
- **THEN** the indexed files under that directory are carried through (re-checked next pass), not deleted

### Requirement: The delete cascade is complete

Removing a deleted file's entry SHALL cascade to all dependent rows: the entity, its observations, its (outgoing) relations, and its search-index rows. A delete that removes the entity row but leaves observations, relations, or search-index rows orphaned is a defect.

#### Scenario: Cascade removes observations and relations
- **WHEN** a markdown file with observations and outgoing relations is deleted from a project
- **AND** `bm reindex` is run (no `--full`)
- **THEN** the entity, its observations, and its outgoing relations are all removed
- **AND** no orphaned observation or relation rows remain

### Requirement: The live-deletion path also cascades

The `bm watch` live-deletion path (`watchfiles` `Change.deleted` handling in `index/local_watch.py`) SHALL invoke the same delete cascade, so files deleted while a watcher is running are removed from the DB and search index — not only reconciled by the next `reindex`.

#### Scenario: Live deletion removes the entity
- **WHEN** a file is deleted while `bm watch` is running
- **THEN** the watcher's `Change.deleted` handling cascades the delete to the entity, observations, relations, and search-index rows
- **AND** the entity no longer appears in subsequent searches

### Requirement: Behavior is locked by a regression test

The incremental-reindex cleanup SHALL be covered by a regression test that deletes a file, runs an incremental reindex, and asserts the entity and search-index rows are gone — plus a test asserting a transient storage error does not delete a still-existing file. These tests SHALL pass on both SQLite and Postgres.

#### Scenario: Regression test guards the behavior
- **WHEN** the test suite runs
- **THEN** the incremental-reindex delete test passes on SQLite and Postgres
- **AND** the transient-error-does-not-delete test passes on SQLite and Postgres

