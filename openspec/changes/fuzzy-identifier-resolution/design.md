## Context

Note identifier resolution today lives in `src/basic_memory/services/link_resolver.py::LinkResolver`. Its documented resolution order (~lines 88–103):

1. **Exact permalink match** (fastest) — `entity_repository.get_by_permalink`.
2. **Exact title match** — `entity_repository.get_by_title`, which returns entities ordered by **shortest path first** ("When multiple entities share the same title (in different folders) … shortest-path resolution for duplicate titles").
3. **File path with `.md` extension** (folder/title patterns).

The resolver carries a `strict` flag for destructive edit/move paths (issue #1148): in strict mode, a title matching more than one entity is refused unless resolved by an exact permalink or external_id; non-strict keeps its shortest-path behavior. Supporting helpers: `build_permalink_resolution_candidates`, `generate_permalink`, and `normalize_link_text` (~line 74). A **separate** `normalize_link_text` lives in `src/basic_memory/indexing/link_resolution.py` for indexing-time `[[wiki-link]]` resolution (exact match by permalink/title/file_path) — a different path; we reuse its text-lowering only.

The CLI note commands (`edit-note`, `write-note`, `read-note` in `src/basic_memory/cli/commands/tool.py`) pass `<identifier>` to the MCP tool → API → `LinkResolver`. So the create-vs-edit decision the user hits is made in the resolver path, not in the command.

**The friction:** a short identifier like `test-atomic-write` matches neither the full permalink (`liberator/docs/specs/test-atomic-write`) nor necessarily the display title (`Test Atomic Write`). Exact steps fail → "no match = create" → an orphan duplicate. There is no fuzzy step that says "exactly one entity has a permalink ending in `/test-atomic-write`; resolve to it."

## Goals / Non-Goals

**Goals:**
- A short title resolves to its **unique** intended entity when exactly one candidate exists (permalink-suffix match or normalized-title match), so `edit-note` edits instead of duplicating.
- Ambiguity is **safe-fail**: list candidates + warn, no mutation (always, and especially in `strict`/edit paths).
- Zero candidates → unchanged behavior (create new).
- Reuse the existing normalization so case/slug variants compare equal.
- One commit; clean and upstreamable.

**Non-Goals:**
- **No probabilistic / ranked fuzzy matching.** No edit-distance, no scoring, no "best guess." Only exact-after-normalization, uniqueness-gated resolution. A short title either resolves unambiguously or it doesn't.
- **No change to the indexing-time `[[wiki-link]]` resolver** (`indexing/link_resolution.py`) beyond reusing its `normalize_link_text` lowering. That path stays exact-match.
- **No change to permalink generation** (`generate_permalink`) or how permalinks are stored.
- **No new CLI flag** (e.g. `--fuzzy`). Resolution is conservative enough to be the default.
- **No upstream reshape.** This changes resolution semantics — better as an upstream discussion first; we build what serves the POC now.

## Decisions

**D1 — Fuzzy step runs AFTER exact steps, uniqueness-gated.** *Why:* exact matches must keep their current, predictable behavior; fuzzy is a fallback for the short-title case. The step resolves only when there is exactly one candidate (permalink ends with `/<normalized-short>` OR normalized title matches). *Alternative:* run fuzzy before exact title — rejected: would change existing behavior and risk editing the wrong entity for users who rely on exact shortest-path title semantics.

**D2 — Match on permalink-suffix and normalized-title.** *Why:* a short title is almost always the slug suffix of a path-qualified permalink (`…/specs/test-atomic-write`), or a casing/punctuation variant of the stored title. Both reduce to the same normalized form. Permalink-suffix match is the high-precision signal (permallinks are unique); normalized-title is the fallback for title-only matches. *Alternative:* match only one — rejected: permalink-suffix alone misses title-only entities; title alone risks more collisions.

**D3 — Ambiguity = safe-fail, never a guess (the cardinal invariant).** *Why:* silently editing the wrong entity is a data-integrity bug worse than the orphan-duplicate we're fixing. >1 candidate → return the candidate list + a warning; no mutation. In `strict` (destructive) mode this is mandatory; in non-strict (read) mode we still surface candidates rather than silently picking. *Alternative:* pick shortest-path on ambiguity (mirroring `get_by_title`) — rejected for the destructive path: shortest-path is a heuristic and the whole point is to stop guessing on edits.

**D4 — Lower identifiers with the canonical slugifier (`generate_permalink`).** *Why:* the spec scenario requires `Test Atomic Write` / `test_atomic_write` / permalink-suffix `test-atomic-write` to compare equal, so the comparison key must slugify (collapse spaces/underscores to hyphens, case-fold, strip punctuation) — not merely lowercase. *Verified at implement time:* the two `normalize_link_text` functions are **not** equivalent and neither slugifies — `services/link_resolver.py::normalize_link_text` returns the wiki-stripped text *without* lowercasing (a `(text, alias)` tuple); `indexing/link_resolution.py::normalize_link_text` lowercases but does not collapse separators. So neither can satisfy the scenario. The fuzzy step uses `generate_permalink` — the **canonical slugifier that produces stored permalinks** — so identifiers normalize exactly the way permalinks are generated. This achieves the original D4 goal (case/slug variants compare equal, consistent across paths) and avoids a divergent third normalizer; it refines only D4's *suggested means* (`normalize_link_text`), which provably cannot meet the scenario. The testable contract is the spec scenario; the spec prose's "normalize_link_text" mention is superseded by this decision.

**D5 — Honor `strict`.** *Why:* the resolver already distinguishes destructive (edit/move) from non-destructive (read) paths via `strict`. Fuzzy resolution must respect it — in strict mode, any ambiguity refuses; exact-unique still resolves. This composes with the existing #1148 multi-title strict handling rather than fighting it.

## Risks / Trade-offs

- **[Resolution semantics change: "no match" no longer always means "create"]** → a short title that uniquely matches an existing entity will now edit instead of creating. → *Mitigation:* this is the intended fix. It only fires on a *unique* candidate; ambiguity still creates nothing and warns. Document in the resolver docstring and the spec. Users who want a guaranteed-new entity can use a full, novel permalink.
- **[Permalink-suffix collision across folders]** → two entities with permalinks `a/specs/x` and `b/notes/x` both end in `/x`. → *Mitigation:* D3 — that is ambiguity; safe-fail lists both. The suffix match is high-precision in practice (permallinks include folder structure), and uniqueness-gating makes collisions safe.
- **[Normalization drift]** → a third normalizer would diverge from the indexing one. → *Mitigation:* D4 — reuse the existing lowering; one canonical normalizer.
- **[Postgres parity]** → the candidate lookup SQL may differ by backend. → *Mitigation:* run `just test` (SQLite + Postgres); add unique/ambiguous/no-match cases to the shared resolver tests.

## Upstream conventions — contributing & testing

_This is the team's first Python project. These conventions are reproduced here so an implementer works straight from the spec._

**Tooling:** `uv` (package manager) + `just` (task runner). Python 3.12+, full type hints, 100-char line max. Lint + format: `ruff`. Types: `ty` (pyright available). Setup: `just install` (→ `uv sync`).

**Tests — pytest, two homes:**
- `tests/` — unit; fast, mocked; in-memory SQLite for DB code. Mirrors the module path (`tests/services/…`, `tests/repository/…`).
- `test-int/` — integration; real filesystem + real DB; SQLite **and** Postgres (testcontainers). Do not mock inside integration tests.
- `testpaths = ["tests", "test-int", "plugins"]`; `asyncio_mode = "strict"` → async tests need `@pytest.mark.asyncio`. Markers: `benchmark`, `slow`, `postgres`, `windows`, `smoke`, `semantic`, `live`.

**Coverage — "practical 100%":** `--cov=basic_memory` on by default; new code in covered modules must be covered. The resolver and repository are **NOT** on the omit list → this change must have unit coverage. (Omitted paths, for reference: `cli/**`, `watch_service.py`, `db.py`, `services/initialization.py`, etc.)

**Run commands (exact):** `just test` (full gate, SQLite+Postgres) · `just test-sqlite` · `just test-unit-sqlite` · `just test-int-sqlite` · `just fast-check` (ruff `--fix` + format + `ty`) · `just check` (`fix`+`format`+`typecheck`).

**Prove this change (exact commands + tests):**
- `just check` — green.
- `just test-unit-sqlite` — green, including: (a) unique short title → edits the unique entity (no duplicate); (b) ambiguous short title → warns + lists candidates + does NOT mutate; (c) no match → creates (unchanged).
- `just test` (SQLite + Postgres) — green, so resolution agrees on both backends.

**Commits:** sign every commit `git commit -s` (DCO). One customization = one commit.

## Migration Plan

1. Add the fuzzy step to `LinkResolver` after the exact steps (D1): candidate lookup by permalink-suffix and normalized-title (D2); uniqueness gate (D3); reuse `normalize_link_text` (D4); honor `strict` (D5).
2. Add/extend the repository lookup that returns the candidate set for the suffix/title match.
3. Add the unit tests (unique / ambiguous / no-match); keep existing resolution tests green.
4. `just check` + `just test` green → commit (`git commit -s`).
5. **Rollback:** revert the resolver step + lookup. No schema/data migration — fully reversible.

## Open Questions

- Verify-item (RESOLVED): `services/link_resolver.py::normalize_link_text` and `indexing/link_resolution.py::normalize_link_text` are **not** equivalent and neither slugifies; the fuzzy step uses `generate_permalink` instead. See D4 and tasks.md N1.
- Verify-item (RESOLVED): strict-mode ambiguity refusal composes cleanly with #1148 — the #1148 exact-title raise fires *earlier* (untouched), and fuzzy ambiguity raises `AmbiguousIdentifierError` in both strict and non-strict modes; `knowledge_router.py` already surfaces it as HTTP 409. See tasks.md N3.
- Verify-item (RESOLVED): `build_permalink_resolution_candidates` emits permalink *lookup strings* (route forms), not a reusable candidate *set* for suffix/normalized-title matching, so it is not reused; the new `find_identifier_candidates` builds the set in Python over lightweight rows. See tasks.md N2.
