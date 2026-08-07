## Context

Search tag filtering today routes as follows:

1. **CLI** (`src/basic_memory/cli/commands/tool.py:1133`): `--tag` → `tags: Optional[List[str]]`, help "Filter by frontmatter tag (repeatable)". Passed as `tags=tags` (~line 1281).
2. **Service** (`src/basic_memory/services/search_service.py:111`): `tags = query.tags`; the `tag:<value>` free-text shorthand also maps here (~lines 116–120). At ~line 137: `if tags: metadata_filters.setdefault("tags", tags)`. So `--tag` becomes a structured metadata filter keyed `tags`.
3. **Repositories** (two concrete backends, both subclass `SearchRepositoryBase` in `search_repository_base.py`):
   - **SQLite** — `sqlite_search_repository.py:790–848`: the `tags` filter matches **`entity.tags_json` only** (the computed column holding frontmatter tags), via `json_each(entity.tags_json)` / `LIKE`.
   - **Postgres** — `postgres_search_repository.py:731+`: the parallel metadata-filter branch, also entity-level.

The `observation.tags` column — where inline `#tag` values are stored during indexing — is a separate `JSON` (`list[str]`) column on the `observation` table (`src/basic_memory/models/knowledge.py:296`), indexed by `entity_id` (`ix_observation_entity_id`). It is **not** consulted by the current `tags` filter at all. So a note whose only `slippage` tag is an inline observation tag is invisible to `--tag slippage` (though hybrid FTS+vector search for the word "slippage" can still find it — that is a different, text-search path, not tag filtering).

Both backends must change because `just test` runs SQLite **and** Postgres, and the two repositories implement the filter SQL independently.

## Goals / Non-Goals

**Goals:**
- `--tag <value>` finds a tag whether it lives in entity frontmatter (`entity.tags_json`) or inline on an observation (`observation.tags`).
- Works identically on both backends (SQLite + Postgres).
- Clean, minimal, upstreamable change (one commit), without a new flag on the fork.

**Non-Goals:**
- **No `--tag-include-observations` flag on the fork.** That explicit-separation flag is the variant we'd offer upstream maintainers if they prefer to keep entity vs. observation tags distinct. Deferred — on our fork `--tag` just works.
- **No change to search ranking / the FTS+vector fusion.** Score-based hybrid retrieval is untouched.
- **No change to how/where tags are stored.** Entity tags stay on the entity; observation tags stay on `observation.tags`. We only change the filter, not the storage.
- **No upstream reshape.** We build what serves the POC now.

## Decisions

**D1 — `--tag` spans both levels ("just works").** *Why:* tag filtering should find tags; the level a tag lives at is an implementation detail a user should not have to know. Accepted 2026-08-05. *Alternative:* keep `--tag` entity-only and add `--tag-include-observations` — rejected for the fork (more friction, two commands for one intent). The explicit flag remains the documented upstream variant.

**D2 — Change both backend repositories, not a shared base method.** *Why:* the tag-filter SQL is backend-specific (`json_each` on SQLite vs. Postgres JSON operators), implemented in each subclass. The base class (`SearchRepositoryBase`) defines the interface and shared orchestration, not the dialect-specific filter SQL. *Verify at implement time:* confirm the tag-filter SQL is not already factored into a shared helper; if a shared helper exists, change it once. Either way both backends end up consistent.

**D3 — OR-in an `observation.tags` match via the entity↔observation relation.** *Why:* the metadata filter currently constrains `search_index JOIN entity`. To also match observation tags, add an OR condition: the entity's tag matches (`entity.tags_json`) **OR** any observation of that entity has the tag (`EXISTS (SELECT 1 FROM observation WHERE observation.entity_id = entity.id AND <observation.tags contains value>)`). The `entity_id` index (`ix_observation_entity_id`) keeps this cheap. Dialect differs: SQLite uses `EXISTS (SELECT 1 FROM json_each(observation.tags) WHERE value = :tag)`; Postgres uses its JSON containment (`observation.tags @> CAST(:tag AS jsonb)` or `jsonb_exists`). *Alternative:* pre-join and aggregate observation tags into the entity row at index time — rejected: denormalization/index change, larger blast radius, not needed for a filter.

**D4 — Broaden the `--tag` help text.** *Why:* "Filter by frontmatter tag" is now inaccurate. Change to a tag-level-agnostic wording so users are not misled into thinking inline tags are excluded.

**D5 — Result is "broader" by design.** A `--tag` query may now return entities whose match is purely an observation tag. This is the intended, accepted semantic (tag filtering should find tags).

## Risks / Trade-offs

- **[Broader results than before]** → *Mitigation:* intended. Document in the help text and spec. If a user wants entity-frontmatter-only, that is the deferred `--tag-include-observations=false` variant (not on the fork).
- **[Backend parity drift]** → two repositories change independently; a divergence would make SQLite and Postgres disagree. → *Mitigation:* add the inline-tag test case to the shared/accepted search tests so both backends exercise it; `just test` (SQLite + Postgres) is the gate.
- **[Performance: per-row EXISTS against observation]** → an EXISTS subquery per tag value, per matching entity. → *Mitigation:* `ix_observation_entity_id` makes the lookup index-backed; tag filters are selective by nature. Ship the straightforward fix; refine only if a benchmark (`@pytest.mark.benchmark`) shows a regression.
- **[Dialect-specific JSON syntax]** → SQLite `json_each` vs. Postgres JSON operators are easy to get subtly wrong. → *Mitigation:* mirror the existing `tags_json` filter's dialect handling in each file; the new `observation.tags` clause follows the same per-backend idiom.

## Upstream conventions — contributing & testing

_This is the team's first Python project. These conventions are reproduced here so an implementer works straight from the spec._

**Tooling:** `uv` (package manager) + `just` (task runner). Python 3.12+, full type hints, 100-char line max. Lint + format: `ruff`. Types: `ty` (pyright available). Setup: `just install` (→ `uv sync`).

**Tests — pytest, two homes:**
- `tests/` — unit; fast, mocked; in-memory SQLite for DB code. Unit tests live here mirroring the module path (e.g. `tests/repository/…`).
- `test-int/` — integration; real filesystem + real DB; SQLite **and** Postgres (testcontainers). Do not mock inside integration tests.
- `testpaths = ["tests", "test-int", "plugins"]`; `asyncio_mode = "strict"` → async tests need `@pytest.mark.asyncio`. Markers: `benchmark`, `slow`, `postgres`, `windows`, `smoke`, `semantic`, `live`.

**Coverage — "practical 100%":** `--cov=basic_memory` on by default; new code in covered modules must be covered. The search repositories and service are **NOT** on the omit list → this customization must have unit coverage. Omitted paths (for reference): `cli/**`, `watch_service.py`, `db.py`, `services/initialization.py`, `sync/sync_service.py`, etc.

**Run commands (exact):** `just test` (full gate, SQLite+Postgres) · `just test-sqlite` · `just test-unit-sqlite` · `just test-int-sqlite` · `just fast-check` (ruff `--fix` + format + `ty`) · `just check` (`fix`+`format`+`typecheck`).

**Prove this change (exact commands + tests):**
- `just check` — green (ruff `--fix` + format + `ty`).
- `just test-unit-sqlite` — green, including the new case: a note whose only `<value>` tag is an inline observation tag is returned by `--tag <value>` (and an entity-frontmatter-only tag still matches, preserving existing behavior).
- `just test` (or at minimum SQLite + Postgres tag parity) — green, so both backends agree.

**Commits:** sign every commit `git commit -s` (DCO). One customization = one commit.

## Migration Plan

1. In `sqlite_search_repository.py`, extend the `tags` filter branch to OR-in an `observation.tags` match (entity-tag match **OR** `EXISTS (... json_each(observation.tags) ...)`).
2. Mirror the change in `postgres_search_repository.py` using Postgres JSON operators.
3. Update the `--tag` help text in `tool.py`.
4. Add the inline-tag unit test; keep existing tag tests green.
5. `just check` + `just test` green → commit (`git commit -s`).
6. **Rollback:** revert the two repository edits + the help text. No data/schema migration — fully reversible.

## Open Questions

- Implement-time verify-item: confirm whether the tag-filter SQL is factored into a shared base helper or duplicated per backend (scan says per-backend; confirm when editing). If shared, change once.
- Implement-time verify-item: confirm the `--tag`/`tags` value reaches the repository as `metadata_filters["tags"]` with op `contains` (the SQLite branch handles `contains` via `json_each`); the observation clause must use the same op/value shape.
