---
title: 2026-08-04 BM Fork — Custom Distribution
type: note
permalink: liberator/docs/ideas/2026-08-04-bm-fork-bmignore
---

# BM Fork — Our Custom Distribution

- **Status:** Vision agreed. Customizations 1-2 fully designed. Not yet implemented.
- **Date:** 2026-08-04
- **Spawned from:** BM POC pain points across multiple sessions
- **Related:** [BM POC idea file](./2026-08-02-basic-memory-poc.md) — setup findings, hygiene investigation, identifier friction
- **Local clone:** `examples/basic-memory/`

---

## The Vision

We depend on Basic Memory heavily — it's core infrastructure for our agent-memory and proxy architecture. The upstream is excellent but we have specific needs it doesn't meet yet. Rather than wait for PRs to merge (or not), we maintain **our own distribution**: a fork with a clean series of customizations, rebased periodically against upstream.

Upstream PRs are a bonus — we contribute back when we think they'll want it. We don't depend on their merge decision. Our fork runs regardless.

## Guiding principles — what the resulting specs must carry

_This is the team's first Python project together. The specs that grow out of this idea must state these explicitly, so we aren't unhappy with the results later._

**1. Build to our need; upstream is a later, optional guest.** The fork exists because we need these five capabilities to unblock the POC→main merge — not to produce upstream PRs. Every customization is built to serve our use, in the cleanest, least-invasive way we can manage. We do **not** contort a design to anticipate what upstream maintainers might prefer. If, later, the upstream project wants any of this back, we'll shape the contribution to their taste at that point and they can have it — our fork runs regardless. **The acceptance bar in every spec is "works for us, cleanly" — never "designed to maximize upstream merge odds."** Upstream communication is deferred until after our merge to main.

**2. Testing is non-negotiable and follows BM's house style.** BM is a `uv` + `just` + `pytest` project on Python 3.12. Every customization ships with tests and must pass `just check` (ruff `--fix` + format + `ty` typecheck) **and** `just test` before it counts as done.
- Two test homes: `tests/` = unit (mocked; in-memory SQLite for DB code); `test-int/` = integration (real filesystem + real DB; SQLite **and** Postgres). Logic → `tests/` matching the module path; anything touching filesystem or DB → `test-int/`.
- Coverage is "practical 100%" (`--cov=basic_memory` on by default) — new code in covered modules must be covered. **But** a documented omit list excludes `cli/**`, `watch_service.py`, `db.py`, `services/initialization.py`, `sync/sync_service.py`, and a few others. So **Customization 2 (`bm watch`) is validated by integration/smoke tests, not unit coverage.** Don't fight the omit list; don't sneak uncovered code into covered modules.
- `asyncio_mode = "strict"` → async tests need `@pytest.mark.asyncio`. Use the markers (`benchmark`, `slow`, `postgres`, `smoke`, …). In-memory SQLite for DB unit tests; avoid mocking inside integration tests.
- Local loop: `just fast-check` (fix + format + typecheck, no tests) + `just fast-test` (testmon — only impacted tests). Full gate before handoff: `just test`.
- Each customization's concrete acceptance (the exact `just …` command + the test that proves it) is in the "Implementation detail" section. The specs must carry that bar forward verbatim.
- Sign commits with `git commit -s` (DCO) from the start — fork-only commits don't strictly require it, but it costs nothing and keeps the upstream path open without a later re-signing pass.

**3. Be precise — no assumed Python fluency.** Because this is the team's first Python effort, the specs must name exact files, commands, and conventions (lean on the "Upstream conventions" and "Implementation detail" sections here — don't re-derive). A reader should be able to implement straight from the spec without independently rediscovering BM's layout.

## Fork Structure

```
bm-fork/  (= examples/basic-memory/)
├── remote: upstream → https://github.com/basicmachines-co/basic-memory.git
├── branch: custom  (our changes on top of upstream/main)
│
│   Commit series (one feature per commit, clean, atomic):
│   ├── feat: per-project .bmignore with pathspec matching
│   ├── feat: expose WatchService as standalone CLI command (bm watch)
│   ├── feat: --tag filters inline observation tags
│   ├── fix: incremental reindex removes stale entries
│   └── feat: fuzzy identifier resolution for short titles
│
└── install: uv tool install -e .
```

**Rebase workflow:**
```bash
git fetch upstream
git rebase upstream/main
# Resolve per-commit conflicts (each commit is independent)
uv tool install --force -e .
```

Each commit is one customization. If upstream merges one, drop that commit. If a rebase conflicts, resolve just that commit. Add new customizations as we find more friction.

**Design principle:** all customizations are "add a feature" or "fix a bug." None "change an architecture." This keeps rebases clean and upstream PRs viable.

---

## Customization 1: Per-project `.bmignore` + `pathspec`

**Problem:** `.bmignore` is global-only (`~/.basic-memory/.bmignore`). Uses `fnmatch` (glob), not proper gitignore semantics. Nested paths silently fail. Negation unsupported. `**` doesn't work. Meanwhile `.gitignore` IS read per-project — the inconsistency IS the bug.

**Files:** `basic_memory/ignore_utils.py` (one file, zero caller changes)
**Dependency:** adds `pathspec` as a declared dependency (not currently in `[project.dependencies]` — at most transitive). Required for the `gitwildmatch` matcher.

**Change 1 — Per-project `.bmignore`:** In `load_gitignore_patterns(directory)`, also read `directory / ".bmignore"` and merge with global patterns (project overrides global).

**Change 2 — `pathspec` instead of `fnmatch`:** Replace `fnmatch`-based `should_ignore_path()` with `pathspec.PathSpec.from_lines('gitwildmatch', patterns)`. Battle-proven, handles negation, nested paths, `**`, directory-only rules — all natively.

**Change 3 — Reverse merge order:** Currently `load_gitignore_patterns` loads `.bmignore` first, then `.gitignore` second (additive). With `fnmatch` + `Set` union this doesn't matter (no negation). But with `pathspec`, order becomes load-bearing — later patterns override earlier ones. Load `.gitignore` first (baseline), then `.bmignore` second so it's authoritative (can un-ignore via `!pattern`). This is the correct semantic: BM's own config gets the final word over git's.

**Upstream: two separate PRs.** We don't know why upstream chose the current order. Split into two PRs so each can land independently:
- **PR 1:** per-project `.bmignore` + `pathspec` (capability addition — objectively better, any maintainer wants this)
- **PR 2:** reverse merge order (semantic change — upstream may reject if existing users rely on `.gitignore` winning)

On our fork, both land together as one commit. The split is only for upstream submission strategy.

All 8+ call sites (`watch_service.py`, `local_project.py`, `knowledge_router.py`, `upload.py`, `filesystem.py`, `local_watch.py`, `project_zip_import.py`) go through these two functions. Zero caller changes.

**Upstream PR worthiness:** High. BM already supports per-project `.gitignore` — this is the obvious gap. `pathspec` is the standard. Any maintainer would want this.

---

## Customization 2: `bm watch` CLI command

**Problem:** BM's `WatchService` (file watcher using `watchfiles`, debounce, ignore patterns, project routing, indexing) is fully built but only starts inside the MCP/API server process. We run CLI-only (no MCP server) — so the watch service never runs. We built an omp auto-reindex hook as a workaround, but it only catches omp tool calls, not external edits (Obsidian, git pull).

**What already exists:** `basic_memory/index/watch_service.py` — 350 lines, fully functional:
- `watchfiles.awatch()` with configurable debounce (`index_delay`)
- Per-project ignore patterns (via `load_gitignore_patterns`)
- `constrained_project` parameter — already supports watching one project
- Error recovery (sleep + retry)
- Status JSON output
- Config reload cycle

**The fix:** One new CLI command file (~50 lines) that instantiates WatchService and runs it:

```bash
bm watch --project liberator                    # realtime (default), 1000ms debounce
bm watch --project liberator --debounce 500     # aggressive, agent-critical
bm watch --project research --debounce 5000     # relaxed, background
bm watch --project liberator stop               # stop via PID/lock file
bm watch --project liberator status             # read status JSON
```

**Files:** `cli/commands/watch.py` (new file only). **Zero changes to `watch_service.py`** — the class is complete.

**Cross-process protection:** `filelock` lock file (`.watch-{project}.lock`) — BM already uses `filelock` for inbox flushing (`hooks/inbox.py`). Same library, same pattern (OS advisory lock, released on process death). Prevents the MCP server and `bm watch` from running simultaneously on the same project. The MCP server initialization (`services/initialization.py`) would check this lock before starting — small change, one file.

**CLI flags for per-project tuning:** `--debounce` overrides `index_delay` for that watch instance only. No `.bmconfig.json`, no config architecture change. The flag creates a `model_copy(update={"index_delay": debounce})` of the global config before passing to WatchService.

**What retires when this ships:** The omp auto-reindex hook (`auto-reindex.ts`) — with its `extractMdPaths()`, edit-path `[path#TAG]` regex parsing, `Bun.spawn(["bm", "reindex"])` subprocess calls. `bm watch` catches ALL file changes (omp tools, Obsidian, git pull, external editors, deletions). Strictly better.

**Watcher lifecycle (decision 2026-08-05 — A1 now, A2 documented upgrade):** `bm watch` is an external process, so something must guarantee it's running or edits silently stop reindexing (a regression vs. the in-process `auto-reindex.ts`). **Scope boundary:** the fork delivers `bm watch` + the lock only; lifecycle management is a separate deliverable in *our* repo.
- **A1 (now):** the omp extension (`.omp/extensions/basic-memory/`) gains a session-start hook that checks whether `bm watch` is running for the project (via the lock / `bm watch status`) and starts it if not — replacing `auto-reindex.ts`'s "always-on during sessions" role. In-repo, cross-platform, no OS config. Guarantee holds **while an omp session is open**. _(Separate from the fork — a fork-integration task in the liberator repo, not built by the Gemini crew.)_
- **A2 (documented upgrade path):** promote to a persistent OS service if we later need edits made with *no* omp session running caught (Obsidian at night, a bare `git pull`). macOS: launchd LaunchAgent at `~/Library/LaunchAgents/com.basic-memory.watch.liberator.plist` (`RunAtLoad` + `KeepAlive:{SuccessfulExit:false}` + `ThrottleInterval:10`, absolute `/Users/sf/.local/bin/bm` path, `BASIC_MEMORY_FORCE_LOCAL=true` + `PATH` env, logs → `~/.basic-memory/watch.log`, restart-after-update via `launchctl kickstart -k gui/$(id -u)/…`). Linux/VPS: systemd user unit (`~/.config/systemd/user/bm-watch.service` + `systemctl --user enable --now`). At that point the A1 hook retires. Full macOS steps worked out 2026-08-05.
- **Deciding factor:** A2's surface (platform-specific, machine-local, manual restart-on-update) pays off only if we regularly edit BM-tracked files outside omp sessions. Our workflow is almost entirely in-session → A1 covers it; revisit if that changes.

**Upstream PR worthiness:** High. "Expose WatchService as standalone CLI command for CLI-only deployments" solves a problem every non-MCP BM user has.

---

## Customization 3: `--tag` filters inline observation tags

**Problem:** `bm search --tag slippage` only checks entity-level frontmatter `tags:`. Inline observation tags (like `- [todo] Fix slippage modeling #slippage`) are stored in the DB but invisible to `--tag` filtering.

**Current workaround:** `bm search "slippage"` catches inline tags via hybrid FTS+vector. `--category [todo]` filters observation types. But `--tag` is the intuitive command for tag-based filtering, and it silently misses inline tags.

**Files:** Search repository / query builder (the `--tag` parameter handler in the search layer)

**Approach:** When `--tag <value>` is passed, also match observation-level tags (the inline `#tag` values already stored in the DB). `--tag` finds tags regardless of which level they live at.

**Decision (2026-08-05):** extend `--tag` to span both entity and observation tags — "just works." We accept the broader-results semantic (that's the point: tag filtering should find tags). Implemented cleanly/unobtrusively so it's upstreamable. The `--tag-include-observations` flag is the variant we'd offer maintainers if they prefer explicit separation — but on our fork `--tag` just works. Upstream communication is deferred; we build what we need now.

**Upstream PR worthiness:** Medium. The BM team might intentionally separate entity-level vs observation-level tags. A feature request / discussion first; implementation second.

---

## Customization 4: Incremental reindex removes stale entries

**Problem:** `bm reindex` (incremental) does NOT remove DB entries for deleted files. Only `bm reindex --full` does. This means: delete a markdown file → run `bm reindex` → the entity is STILL in the DB, still searchable, still appears in `build-context` results. Discovered empirically during the POC — test files survived as stale entries after deletion + incremental reindex.

**Impact:** Graph decay. Stale entities accumulate. `bm orphans` and `bm project info` show inflated counts. `bm watch` (Customization 2) would inherit this — deleted files' entries persist even though the watcher saw the deletion event.

**Files:** Index/sync layer (the reindex/watch service that compares file state to DB state)

**Approach:** During incremental reindex, detect files that existed in the DB but no longer exist on disk → remove their entities, observations, relations, and search index entries. This is what `--full` does; the fix makes incremental do it too.

**Risk:** Edge cases (network mount hiccup, rename-in-progress) can cause false positives. Ship the basic fix first — anyone can refine the edge cases once it's in the repo.

**Upstream PR worthiness:** High. Silent stale entries after incremental reindex is a bug, not a feature gap. Every BM user hits this.

---

## Customization 5: Fuzzy identifier resolution for short titles

**Problem:** `bm tool edit-note "test-atomic-write"` created a duplicate instead of editing the original entity. Short titles don't resolve reliably — you need full permalinks (`liberator/docs/specs/test-atomic-write`). Getting the identifier wrong silently creates an orphan entity.

**Impact:** Every capture needs the right identifier. At scale (100+ entities), this is friction. The skill prescribes full permalinks, but discipline ≠ ergonomics.

**Files:** Link resolver / entity lookup (the permalink resolution path in the repository layer)

**Approach:** When a short title is passed and it doesn't exactly match a permalink, attempt fuzzy resolution: check if exactly one entity has a matching `title` field or a permalink ending with `/<short-title>`. If unique match → resolve. If ambiguous → return the candidates with a warning. If no match → current behavior (create new).

**Design consideration:** Fuzzy resolution changes the "create vs edit" decision — currently, no match = create. With fuzzy resolution, no exact match might mean "you meant this existing entity." Must be conservative: only resolve when there's exactly one unambiguous candidate.

**Upstream PR worthiness:** Medium. Improves UX but changes resolution semantics. Better as a discussion first.

---

## What We DON'T Touch

- **`.bmconfig.json` / per-project config** — BM's config is a global singleton (`ConfigManager().config`). Every component reads from the same `BasicMemoryConfig` object. Per-project config would be an architecture change, not a feature addition. Makes every future rebase harder. Use CLI flags (`--debounce`) on `bm watch` for the few settings we need to tune per project.
- **Sync/rclone `.bmignore` conversion** — separate concern (cloud sync), we're CLI-only
- **The search ranking algorithm** — score-based fusion works well, no reason to touch
- **The FastEmbed embedding model** — `bge-small-en-v1.5` is fine
- **The markdown parser** — stable, well-tested, no friction
- **Cloud/API features** — we're local-only

If we encounter friction in these areas later, we reassess. The list grows organically from real pain, not from speculative improvement.

---

## Install & Update

```bash
# Initial install from local fork
cd examples/basic-memory
uv tool install -e .

# After making changes or rebasing
uv tool install --force -e .

# Verify
bm --version
bm project info --project liberator

# Start file watcher (replaces omp auto-reindex hook)
bm watch --project liberator --debounce 500 &
```

The `examples/basic-memory/` clone is already in `.gitignore` (the `examples` directory is excluded). Our customizations live as git commits in that clone — version-controlled locally, not in the liberator repo.

## Upstream conventions — contributing & testing

_Grounded from `examples/basic-memory/CONTRIBUTING.md`, `pyproject.toml`, `justfile`, `docs/testing-coverage.md`. The Gemini dept implements against these; upstream PRs require them._

**Tooling:** `uv` (package manager) + `just` (task runner). Python 3.12+, full type hints, 100-char lines, `ruff` for lint+format, `ty` (with `pyright` available) for types. Setup: `just install` (→ `uv sync`).

**Tests — pytest, two dirs:**
- `tests/` — unit (fast, mocked; in-memory SQLite for DB code).
- `test-int/` — integration (real FS + real DB; SQLite **and** Postgres via testcontainers).
- `testpaths = ["tests", "test-int", "plugins"]`; `asyncio_mode = "strict"` (async tests need `@pytest.mark.asyncio`).
- Markers: `benchmark`, `slow`, `postgres`, `windows`, `smoke`, `semantic`, `live`.
- Run: `just test` (all, SQLite+Postgres) · `just test-unit` · `just test-int` · `just fast-test` (testmon — impacted only) · `just coverage` (HTML).
- Quality gate: `just check` = `just fix` (ruff `--fix`) + `just format` (ruff format) + `just typecheck` (`ty`).

**Coverage — "practical 100%":** `--cov=basic_memory` on by default (`addopts`); new code must be covered. **Omitted from enforcement** (relevant to us): `cli/**`, `watch_service.py`, `db.py`, `services/initialization.py`, `sync/sync_service.py`, `background_sync.py`, `services/migration_service.py`, auth providers. → **Customization 2 (`bm watch` CLI + WatchService) sits in omitted paths** — coverage burden is relaxed; validate via integration/smoke tests instead.

**Upstream PR gates (per CONTRIBUTING.md):** PR against `main`, branch `feature/…`/`fix/…`; **DCO** — sign every commit `git commit -s` (`Signed-off-by:`); **CLA** — accept `CLA.md` (separate `license/cla` check); AGPL-3.0 license; CI green; PR description = what / why / how-tested / related issue. Create an issue to discuss before non-trivial PRs.

**Implication for our customizations:** each ships with unit tests in `tests/` (matching module path) + integration in `test-int/` where it touches FS/DB, passes `just check` + `just test`, and is commit-signed. DCO/CLA are optional for fork-only commits, mandatory the moment we submit upstream.

## Implementation detail (spec-draft — 2026-08-05)

_Grounded from the vendored BM source at `examples/basic-memory/`. Exact files, wiring points, tests, and acceptance per customization — the map for tomorrow's spec-draft. No code here._

### Customization 1 — per-project `.bmignore` + `pathspec`
- **Source:** `src/basic_memory/ignore_utils.py` (one file). Functions: `DEFAULT_IGNORE_PATTERNS`, `get_bmignore_path()`, `load_gitignore_patterns(directory)`, `load_bmignore_patterns()`, `should_ignore_path()`, `filter_files()`. All 8+ callers route through these — zero caller changes.
- **Change:** (a) `load_gitignore_patterns` also reads `directory/.bmignore`, merged with global (project overrides global); (b) replace `fnmatch`+`Set` in `should_ignore_path`/`filter_files` with `pathspec.PathSpec.from_lines("gitwildmatch", …)` (negation, nested paths, `**`); (c) reverse merge order — `.gitignore` first, `.bmignore` last (authoritative, can `!un-ignore`). Declares `pathspec` in `[project.dependencies]`.
- **Tests:** `tests/test_ignore_utils.py` (primary — update for pathspec semantics + per-project file); `test-int/…/test_local_watch_ignore_parity.py`; `tests/api/v2/test_knowledge_router.py` (`test_index_file_rejects_{gitignored,bmignored}_file`); `tests/cli/test_upload.py`; `tests/importers/test_project_zip_import.py`.
- **Acceptance:** a project-local `.bmignore` with `!`-negation and a nested `**` rule both take effect; `just test-unit-sqlite` green; new cases `test_per_project_bmignore_overrides_global` + `test_pathspec_negation` pass.

### Customization 2 — `bm watch` CLI
- **Source:** new `src/basic_memory/cli/commands/watch.py`, instantiating `WatchService` from `src/basic_memory/index/watch_service.py` (surface: `awatch()` loop, `index_delay` debounce, `constrained_project`, ignore patterns, status JSON).
- **Wiring:** register the command — add `watch` to the import list in `cli/main.py` (~lines 18-37) and `app.add_typer(...)` in `cli/app.py` (pattern at ~lines 156/165). `--debounce N` → `config.model_copy(update={"index_delay": N})` before passing to `WatchService`. `stop`/`status` subcommands read the lock/PID + the service status JSON.
- **Cross-process lock:** `filelock` (already a declared dep) on `.watch-<project>.lock`; `src/basic_memory/services/initialization.py` (server startup) checks it before starting its own watcher, so MCP server and `bm watch` can't double-watch one project.
- **Tests:** `cli/**` + `watch_service.py` are coverage-omitted → validate via integration/smoke, not unit coverage. Add `test-int/cli/test_watch.py` (start/stop/status + lock contention); lean on existing `tests/index/test_local_watch_*` parity tests.
- **Acceptance:** `bm watch --project liberator --debounce 500` indexes an external edit (Obsidian/git pull) within ~debounce ms; `bm watch … stop` releases the lock; a second watcher on the same project refuses; `just test-int-sqlite` + `just test-smoke` green.

### Customization 3 — `--tag` spans inline observation tags
- **Source:** the `--tag` flag is in `src/basic_memory/cli/commands/tool.py` (~lines 1132-1136; help literally "Filter by frontmatter tag"; passed as `tags=…` ~line 1281). It matches **entity** tags only — `entity.entity_metadata.tags` (the `tags_json` computed column + `idx_entity_tags_json`). Inline `#tag` values live on the **observation** table (`observation.tags`, JSON column).
- **Change:** the search query (`src/basic_memory/repository/search_repository_base.py` + `services/search_service.py`) must also match `observation.tags` when `--tag` is set.
- **Decision (2026-08-05):** extend `--tag` to span both entity + observation tags ("just works") — accepted. The `--tag-include-observations` flag is the upstream-friendly variant if maintainers prefer separation; on our fork `--tag` just works. Upstream PR shape is deferred — we build what we need now, cleanly.
- **Tests:** `tests/repository/test_accepted_note_search_repository.py` + search-service tests; add a case where an inline `#tag` is found via `--tag`.
- **Acceptance:** `bm tool search-notes --tag slippage` returns a note whose only `slippage` tag is an inline observation; `just test-unit-sqlite` green.

### Customization 4 — incremental reindex removes stale entries
- **Source:** the reindex command in `src/basic_memory/cli/commands/db.py` (`bm db reindex`, `--full` vs incremental). `--full` already removes deleted-file entities; incremental does not. Deletion cascade: `src/basic_memory/services/project_deletes.py` + `directory_deletes.py`. File↔DB comparison: `src/basic_memory/indexing/change_detector.py` + `project_index_maintenance.py`. Scan: `src/basic_memory/index/local_project.py`.
- **Change:** in the incremental path, detect DB entities whose `file_path` no longer exists on disk → invoke the existing delete cascade (entity + observations + relations + search-index rows). Port what `--full` does, gated to actually-missing files (guard transient mount hiccups — e.g. require the parent dir to still be walkable).
- **Watch vs reindex:** `bm watch` (C2) handles *live* deletion events (watchfiles `Change.deleted`) in `index/local_watch.py`; C4 is the *offline* gap — deletions that happened while no watcher ran. **[verify]** confirm `local_watch.py` already cascades on `Change.deleted` (if not, that's a sub-fix).
- **Tests:** `tests/cli/test_db_reindex.py`; `tests/indexing/test_*`; `tests/services/test_*delete*`; the justfile `local-project-index-directory-delete-test` recipe. Add: delete a file → `bm reindex` (no `--full`) → entity gone from DB + search.
- **Acceptance:** delete a `.md`, run `bm reindex` (incremental) → `bm search`/`bm orphans` no longer return it; `just test-unit-sqlite` green.

### Customization 5 — fuzzy identifier resolution
- **Source:** `edit-note`/`write-note` identifier resolution in `src/basic_memory/cli/commands/tool.py` (the `<identifier>` arg: title / permalink / `memory://` URL). Entity lookup in `src/basic_memory/repository/repository.py`. Note: `src/basic_memory/indexing/link_resolution.py` is a *different* resolver (for `[[wiki-links]]` during indexing — exact match by permalink/title/file_path), NOT the CLI identifier path; reuse its `normalize_link_text` lowering.
- **Change:** when an exact permalink/title match fails, attempt conservative resolution — exactly one entity whose `title` matches OR whose permalink ends with `/<short>` → resolve; >1 candidate → print candidates + warning, no mutate; 0 → current behavior (create). Must never silently edit the wrong entity.
- **Tests:** `tests/cli/test_tool*.py` / `test-int/cli/`; add: unique short title → edits (no duplicate); ambiguous → warns + lists; no match → creates.
- **Acceptance:** `bm tool edit-note "test-atomic-write"` edits the unique match instead of orphan-duplicating; `just test-unit-sqlite` green.

## Out of scope for now

_Deferred by explicit decision (2026-08-05) — not unresolved. Each carries enough context here to resume at speed later._

- **Fork setup steps (T8)** — the one-time GitHub fork → clone → `git remote add upstream` → `custom` branch off `upstream/main` → `just install`. The doc shows the *rebase* workflow but not this setup; fill in when POC→main is merged and the fork runs locally.
- **Dual-branch model (T9)** — `custom` branch aggregates all 5 commits (our runtime); per-customization `feature/…` branches off `upstream/main` feed upstream PRs. Only C1's "two PRs" split is sketched so far. Same trigger as T8.
- **Upstream PRs / discussions (T3)** — we build what we need now; maintainer communication + any reshape-to-their-taste happens after our merge to main. The per-customization "Upstream PR worthiness" notes are context for then.
- **Implementation order** — C2 and C4 both touch the index/deletion path; no order is forced, but sequence the C2↔C4 overlap when the Gemini crew batches the work.
- **Postgres test parity** — `just test` runs SQLite + Postgres (testcontainers); we're SQLite-only locally. Decide: keep Postgres green (slower, upstream-ready) or SQLite-only. Affects CI time + the upstream path.
- **Fork-level done-definition** — state the merge-unblocking gate as one line: "C1+C2 replace the interim workarounds AND all 5 pass `just test`." Implicit in poc-to-main #4; make explicit in the spec.
- **Distribution / pinning** — `uv tool install -e .` is editable/unpinned; reproducibility + version-pinning across machines (VPS, team) aren't specified. Matters once the fork runs beyond this Mac.
- **Non-blocking verify-items (deep-dive)** — implementation-time lookups, not design: C4 — does `index/local_watch.py` cascade on `Change.deleted` (sub-fix?); C3 — do entity vs observation tag indices share a query path; C2 — the exact `WatchService` constructor signature. Confirm at implement time.

---

This file is a thinking artifact, not a contract. The customization list grows as we find friction. Each item is a clean commit on the fork.
