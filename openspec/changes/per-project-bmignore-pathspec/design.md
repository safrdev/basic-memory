## Context

Basic Memory decides what to index via `src/basic_memory/ignore_utils.py`. The current design has two defects that compound:

1. **`.bmignore` is global-only.** `load_gitignore_patterns(base_path)` reads the global `<data dir>/.bmignore` (via `load_bmignore_patterns()` → `get_bmignore_path()`), then unions in `base_path / ".gitignore"`. The project's own `.bmignore` is **never** read — even though its `.gitignore` is. So the two ignore mechanisms are inconsistent: git rules are per-project, BM rules are global.
2. **Matching is `fnmatch` (plain glob).** `should_ignore_path()` loops over a `Set[str]` of patterns calling `fnmatch.fnmatch`. This cannot express: `!`-negation (un-ignore), `**` (any depth), nested-path anchoring, or directory-only (`/`) rules the way real gitignore semantics do. The function has hand-rolled special cases for leading `/` and trailing `/` that approximate — incorrectly — what `pathspec`'s `gitwildmatch` matcher does natively and correctly.

All 8+ callers (`watch_service.py`, `local_project.py`, `local_watch.py`, `filesystem.py`, `knowledge_router.py`, `upload.py`, `bisync_commands.py`, `project_zip_import.py`) route exclusively through the four shared functions (`load_gitignore_patterns`, `load_bmignore_patterns`, `should_ignore_path`, `filter_files`). None opens a `.bmignore` or matches a pattern itself. This is what makes the change one-file: rewrite the four functions, every caller inherits the new behavior.

Dependency note (verified against `pyproject.toml` + `uv.lock`): `pathspec` is **absent entirely** today — not declared, not transitive. The `gitwildmatch` matcher requires it, so this change adds a first-party dependency.

## Goals / Non-Goals

**Goals:**
- `.bmignore` is honored **per-project**, merged with the global file, with **project overriding global**.
- Ignore matching uses real gitignore semantics via pathspec's `GitIgnoreSpecPattern` (the non-deprecated class; `"gitwildmatch"` is deprecated in pathspec 1.x) — negation, `**`, nested paths, directory-only rules all work.
- Merge order is **authoritative-correct**: `.gitignore` first (baseline), `.bmignore` last (final word, can `!un-ignore`).
- Contained to `ignore_utils.py` plus three type-adaptation sites: `local_project.py` and `filesystem.py` widen their ignore-pattern type aliases (`set[str]` → `PathSpec[Any]`), and `project_zip_import.py`'s in-archive pattern builder returns a `PathSpec`. No routing caller changes.
- Ships with tests proving the new semantics and stays green under the fork's quality gates.

**Non-Goals:**
- **No per-project config architecture.** We do not introduce `.bmconfig.json` or any per-project config object. `ConfigManager().config` stays a global singleton. Per-project tuning of the few settings we need is done via CLI flags elsewhere (e.g. `bm watch --debounce`), not here.
- **No cloud-sync `.bmignore` conversion.** rclone/sync ignore translation is a separate concern; we are CLI/local-only.
- **No change to the API/MCP rejection detail string.** `IGNORED_PATH_REJECTION_DETAIL` keeps describing ".bmignore or project .gitignore" — the message remains accurate (more so, now).
- **No upstream reshape.** We build what serves the POC→main merge. The "split into two upstream PRs" (capability-add vs. order-reversal) is a future upstream-submission tactic, noted but **not** performed now; on the fork both land as one commit.

## Decisions

**D1 — Adopt `pathspec` with the `gitwildmatch` matcher.** *Why:* `pathspec` is the de-facto standard Python gitignore implementation (used by GitPython, black, uv, pip-tools). Its `gitwildmatch` matcher implements the full `.gitignore` spec: `!`-negation, `**`, leading-`/` anchoring, trailing-`/` directory-only, and last-match-wins ordering. The current `fnmatch` loop cannot do any of these and its hand-rolled special cases are buggy. *Alternative considered:* extend the `fnmatch` loop with more special cases — rejected: it would be a partial, bug-prone reimplementation of a solved problem. *Cost:* one new first-party dependency (`pathspec`), declared in `[project.dependencies]`.

**D2 — Compile patterns once into a `pathspec.PathSpec`, not a `Set[str]`.** *Why:* `should_ignore_path` is called per-file during scans and watches; matching against a compiled spec is cheaper and correct than re-iterating a set. The shared functions change their internal representation from `Set[str]` to `PathSpec`. Callers never see the patterns directly — they call the functions — so this is a pure internal change. `DEFAULT_IGNORE_PATTERNS` stays as the fallback seed; `filter_files`'s `ignore_patterns` parameter changes type from `Set[str] | None` to `PathSpec | None` (only `filter_files` itself constructs/passes it; verify no external caller passes a hand-built set — the call-site scan confirms callers pass `None` or the result of `load_gitignore_patterns`).

**D3 — Read `base_path / ".bmignore"` and merge global + project, project authoritative.** *Why:* mirrors how `.gitignore` already works per-project; gives each project local control without touching the global config singleton. Global `<data dir>/.bmignore` is still read (baseline defaults live there). *Order — load `.gitignore` first, `.bmignore` last:* under `pathspec`, later lines override earlier ones, so loading `.bmignore` last makes BM's own rules authoritative — a project can `!un-ignore` something git ignored. This is the correct semantic: BM's config gets the final word over git's. The global `.bmignore` is loaded before the project `.bmignore` so the project file can override the global one too.

   Full precedence (last wins): `.gitignore` (baseline) → global `.bmignore` → project `.bmignore` (authoritative).

**D4 — Keep `get_bmignore_path()` and the global file; do not remove the global `.bmignore`.** *Why:* the global file holds sensible defaults (`DEFAULT_IGNORE_PATTERNS`) and is created on first run by `create_default_bmignore()`. Removing it would be a breaking change for existing setups and an architecture change. We keep it as the baseline layer; the project file layers on top.

**D5 — One commit on the fork.** Both the capability addition (per-project + pathspec) and the order reversal land together as a single atomic commit. The two-PR upstream split is documented for later, not executed now.

## Risks / Trade-offs

- **[Behavior change: `.bmignore` can now override `.gitignore`]** → *Mitigation:* this is intentional and the desired semantic (BM's config authoritative). Document it in the function docstrings and the spec. Anyone who relied on `.gitignore` winning can move the rule into `.bmignore` (which now wins) — same effect, intentional control. Marked in the proposal as the semantic change.
- **[Matching semantics differ from the buggy `fnmatch` approximations]** → Some edge cases that were *accidentally* ignored (or not) under `fnmatch` will now follow correct gitignore rules. → *Mitigation:* this is a correctness improvement, not a regression. The new unit tests pin the canonical behaviors (negation, `**`, nested, dir-only); the existing parity/integration tests must stay green and catch any real regression.
- **[New first-party dependency]** → `pathspec` is small, pure-Python, stable, widely depended-upon. → *Mitigation:* declare in `[project.dependencies]`, regenerate `uv.lock`, confirm `uv sync` resolves. Adds trivial install surface.
- **[`filter_files` parameter type changes (`Set[str]` → `PathSpec`)]** → *Mitigation:* the call-site scan shows callers pass `None` or the result of `load_gitignore_patterns`; if any passes a hand-built set, it breaks at typecheck. The implementer runs `just typecheck` (`ty`) — it will flag any mismatched caller before merge.

## Upstream conventions — contributing & testing

_This is the team's first Python project. These conventions are reproduced here so an implementer works straight from the spec without rediscovering BM's layout. They apply to every customization._

**Tooling:** `uv` (package manager) + `just` (task runner). Python 3.12+, full type hints (PEP 695 `type` aliases and type params are in use), 100-char line max. Lint + format: `ruff`. Types: `ty` (pyright available). Setup: `just install` (→ `uv sync`).

**Tests — pytest, two homes:**
- `tests/` — unit; fast, mocked; in-memory SQLite for DB code. Unit tests live here mirroring the module path (`src/basic_memory/ignore_utils.py` → `tests/test_ignore_utils.py`).
- `test-int/` — integration; real filesystem + real DB; SQLite **and** Postgres (testcontainers). Do not mock inside integration tests.
- `testpaths = ["tests", "test-int", "plugins"]`; `asyncio_mode = "strict"` → async tests need `@pytest.mark.asyncio`. Markers: `benchmark`, `slow`, `postgres`, `windows`, `smoke`, `semantic`, `live`.

**Run commands (exact):** `just test` (full gate, SQLite+Postgres) · `just test-sqlite` (all, SQLite) · `just test-unit-sqlite` · `just test-int-sqlite` · `just fast-check` (ruff `--fix` + format + `ty`, no tests) · `just fast-test` (testmon, impacted only) · `just check` (`fix`+`format`+`typecheck`) · `just coverage` (HTML).

**Coverage — "practical 100%":** `--cov=basic_memory` on by default; new code in covered modules must be covered. Omitted from enforcement: `cli/**`, `watch_service.py`, `db.py`, `services/initialization.py`, `sync/sync_service.py`, `background_sync.py`, `services/migration_service.py`, auth. → **This customization (`ignore_utils.py`) is NOT omitted** — it must have unit coverage. Do not sneak uncovered code into a covered module.

**Prove this change (exact commands + tests):**
- `just check` — green (ruff `--fix` + format + `ty`).
- `just test-unit-sqlite` — green, including the two new cases: `test_per_project_bmignore_overrides_global` and `test_pathspec_negation` (plus an `**`/nested case).
- `just test-sqlite` — green (catches the parity/integration tests across watch, upload, knowledge-router, zip-import).

**Commits:** sign every commit `git commit -s` (DCO). One customization = one commit.

## Migration Plan

1. Add `pathspec` to `[project.dependencies]`; run `uv lock` (regenerates `uv.lock`), then `uv sync`.
2. Rewrite the four functions in `src/basic_memory/ignore_utils.py` per D1–D4; keep `DEFAULT_IGNORE_PATTERNS`, `get_bmignore_path`, `create_default_bmignore`.
3. Extend `tests/test_ignore_utils.py`; keep the parity/integration tests green.
4. `just check` + `just test-sqlite` green → commit (`git commit -s`).
5. **Rollback:** `git revert <commit>` restores the `fnmatch`/global behavior; remove `pathspec` from `pyproject.toml` and re-run `uv lock`. No data migration, no schema change — fully reversible.

## Open Questions

- None blocking. The one implement-time verify-item: confirm no caller passes a hand-built `Set[str]` into `filter_files` (the scan says no; `just typecheck` confirms).
