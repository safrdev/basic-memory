## Why

`bm tool search-notes --tag <value>` only matches **entity-level** frontmatter `tags:` — it filters on `entity.tags_json` (the computed column + `idx_entity_tags_json`). Inline observation tags (e.g. `- [todo] Fix slippage modeling #slippage`) are parsed and stored in the DB on the `observation.tags` JSON column, but the `--tag` filter never consults them. So the most intuitive command for tag-based filtering silently misses any tag that lives inline on an observation. We need `--tag` to find a tag regardless of which level (entity frontmatter vs. observation inline) it lives at. This is a POC friction point now; upstream contribution is deferred.

**Acceptance bar (one line):** `bm tool search-notes --tag slippage` returns a note whose **only** `slippage` tag is an inline observation `#slippage`; `just check` is green; `just test-unit-sqlite` passes including a new case asserting an inline tag is found via `--tag`.

## What Changes

- **Extend `--tag` to span observation tags.** When `--tag <value>` is set, the search query MUST also match `observation.tags` (the inline `#tag` values already stored), in addition to `entity.tags_json`. A tag is found if it appears at **either** level. Implemented in **both** backend search repositories (SQLite and Postgres), which each have their own tag-filter branch.
- **Update the `--tag` help text.** It currently reads "Filter by frontmatter tag (repeatable)" — change to a tag-level-agnostic wording (e.g. "Filter by tag, entity or observation (repeatable)"), since `--tag` no longer means frontmatter-only.
- **No new flag on the fork.** On our fork `--tag` just works across both levels. The `--tag-include-observations` explicit-separation flag is the **upstream-friendly variant** we would offer maintainers if they prefer explicit control — documented as deferred, NOT built here.

## Capabilities

### New Capabilities

- `search-tag-filtering`: how the search `--tag` filter resolves a tag value — it SHALL match a tag whether it lives in entity frontmatter (`entity.tags_json`) or inline on an observation (`observation.tags`), across both the SQLite and Postgres search backends.

### Modified Capabilities

<!-- None — no existing specs under openspec/specs/. -->

## Impact

- **Code — search query (both backends):**
  - `src/basic_memory/repository/sqlite_search_repository.py` — the `tags` metadata-filter branch (~lines 805–848, currently `entity.tags_json` only) gains an OR against `observation.tags`.
  - `src/basic_memory/repository/postgres_search_repository.py` — the parallel metadata-filter branch (~lines 731+) gains the equivalent OR against `observation.tags`.
  - `src/basic_memory/repository/search_repository_base.py` — the abstract base; confirm whether the tag-filter SQL is shared or backend-specific (it appears backend-specific, so both subclasses change).
- **Code — CLI + service:**
  - `src/basic_memory/services/search_service.py` (~lines 111–138) — where `tags` becomes `metadata_filters.setdefault("tags", tags)`; no behavioral change needed there beyond ensuring the tag filter is still routed, but review for whether a distinct signal is needed so the repository knows to include observations.
  - `src/basic_memory/cli/commands/tool.py` (~lines 1133–1136, 1281) — `--tag` help text update; the `tags=tags` plumbing is unchanged.
- **Data model (read-only here):** `observation.tags` is a `JSON` column of `list[str]` on the `observation` table (`src/basic_memory/models/knowledge.py:296`), indexed by `entity_id` (`ix_observation_entity_id`). No schema change — the column already exists and is populated during indexing.
- **Tests:** `tests/repository/test_accepted_note_search_repository.py` + search-service tests; add a case where an inline `#tag` is found via `--tag`. Because both backends change, cover the SQLite path in unit tests and keep the Postgres parity green (`just test` runs both).
- **No architecture change:** extend-a-filter, one commit.
