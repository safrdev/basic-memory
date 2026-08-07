# Installing this custom fork build

This repository is a **custom distribution** of [Basic Memory](https://github.com/basicmachines-co/basic-memory), maintained on top of upstream `main` and rebased periodically. It is **not** the upstream PyPI package. Install it when you want the customizations below instead of (or over) a globally-installed `bm`.

## What's customized

Five clean, atomic commits on top of upstream:

1. **Per-project `.bmignore` + `pathspec`** — `.bmignore` is read per-project (not global-only) and matched with real gitignore semantics (`pathspec`'s `GitIgnoreSpecPattern`: `!`-negation, `**`, anchoring, directory-only rules). `.bmignore` is authoritative over `.gitignore`.
2. **`bm watch` CLI** — runs the existing `WatchService` as a standalone foreground process (`bm watch --project X [--debounce N]`, `stop`, `status`), with a cross-process `filelock` so the MCP server and `bm watch` never double-watch a project.
3. **`--tag` spans observation tags** — `bm tool search-notes --tag X` matches a tag whether it lives in entity frontmatter or inline on an observation (`observation.tags`), on both SQLite and Postgres.
4. **Incremental reindex removes stale entries** — `bm reindex` (no `--full`) removes DB + search-index state for deleted files (matching `--full`), with conservative guards so a transient storage error never deletes a still-existing file.
5. **Fuzzy identifier resolution** — a short title resolves to its unique intended entity (so `edit-note` edits instead of orphan-duplicating); ambiguity refuses with the candidate list and never silently edits the wrong entity.

## Replace a globally-installed `bm` with this build

```bash
# 1. Remove the current global bm (clears the upstream install record).
uv tool uninstall basic-memory

# 2. Install this fork, editable, from your fork clone.
#    (your local path: /Users/sf/Code/basic-memory-custom-build/basic-memory)
cd /Users/sf/Code/basic-memory-custom-build/basic-memory
uv tool install -e .
```

`-e` (editable) links the global `bm` to this source tree, so a `git pull`, rebase, or new customization commit is **live immediately** — no reinstall for plain code changes.

One-step alternative to 1 + 2 (overwrites in place): `uv tool install --force -e .`

### Extras (optional)

If you use Postgres / Milvus vector storage, match the extra you'd normally install:

```bash
uv tool install -e ".[milvus]"
```

## Verify

```bash
which bm                  # the uv tool bin, backed by this fork's source
bm --version              # runs the fork
bm watch --help           # the C2 command — proves this is the custom build
```

> The fork's version string is **unchanged from upstream**, so `bm --version` looks the same. Distinguish the custom build **by behavior** (`bm watch` exists), not by version.

## Update after a rebase or metadata change

Plain code changes are picked up automatically (editable install). Re-run this only after rebasing against upstream **or** changing entry points / package metadata:

```bash
cd /Users/sf/Code/basic-memory-custom-build/basic-memory
uv tool install --force -e .
```

## Notes

- **No data migration.** The global `bm` lives in `~/.basic-memory/` (or `$BASIC_MEMORY_CONFIG_DIR`). This build reads/writes the **same** data dir, database, and config — existing notes, `memory.db`, and the global `.bmignore` carry over unchanged. None of the customizations change the schema, so the DB is compatible as-is. (C1 still honors the global `.bmignore`; it additionally reads per-project ones.)
- **No shell-path setup.** You already have `bm` global, so the `uv tool` bin dir is on your `PATH`.
- **The global `bm` reflects this checkout's current branch.** Because the install is editable, `bm` runs whatever this clone is checked out to — keep the clone on the branch you want to run (typically `main` after merging customizations).
