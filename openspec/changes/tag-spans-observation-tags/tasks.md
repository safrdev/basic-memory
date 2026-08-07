# Tasks — `--tag` spans inline observation tags

_Implementation steps for Customization 3. Each task names the exact file/symbol and is independently verifiable. Convention reference: see `design.md` → "Upstream conventions — contributing & testing". The search repositories and service are NOT coverage-omitted — this change must have unit coverage on both backends._

## 1. Extend the tag filter — SQLite backend

- [x] 1.1 In `src/basic_memory/repository/sqlite_search_repository.py`, in the `tags` metadata-filter branch (~lines 805–848), add an OR condition so an entity matches if its `entity.tags_json` matches **OR** any of its observations carries the tag in `observation.tags` (e.g. `EXISTS (SELECT 1 FROM observation WHERE observation.entity_id = entity.id AND EXISTS (SELECT 1 FROM json_each(observation.tags) WHERE value = :tag))`).
- [x] 1.2 Verify the value/op shape (`contains` op via `json_each`) is reused so multi-value `--tag` repeatable inputs work.

## 2. Extend the tag filter — Postgres backend

- [x] 2.1 In `src/basic_memory/repository/postgres_search_repository.py`, mirror the change at the parallel metadata-filter branch (~line 731+) using Postgres JSON syntax (`observation.tags @> …` or `jsonb_exists`) so SQLite and Postgres produce identical result sets.

## 3. Confirm shared-helper vs. duplicated SQL (implement-time verify)

- [x] 3.1 Confirmed: tag-filter SQL is **duplicated per backend** (no shared base helper). `SearchRepositoryBase` defines the interface + orchestration; each subclass emits its own dialect-specific `contains` SQL. Both subclasses edited.

## 4. CLI + service plumbing

- [x] 4.1 Update the `--tag` help text in `src/basic_memory/cli/commands/tool.py` (~line 1135) from "Filter by frontmatter tag (repeatable)" to a tag-level-agnostic wording. → now "Filter by tag, entity or observation (repeatable)".
- [x] 4.2 Reviewed `search_service.py:111-138`: `tags` still routes to `metadata_filters.setdefault("tags", tags)` and reaches the repo with op `contains`. **No service change needed** — the repository infers "include observations" from the `tags` filter key.

## 5. Tests (unit coverage required — module is covered)

- [x] 5.1 Added to `tests/repository/test_search_text_with_metadata_filters.py` (the file that exercises the search-repo metadata-filter path; the originally-named `test_accepted_note_search_repository.py` tests a *different* repository): inline-only observation `#tag` is returned by `tags` filter.
- [x] 5.2 Frontmatter-only tag still matches (no regression).
- [x] 5.3 Tag absent at both levels is not matched.
- [x] 5.4 SQLite unit tests green; Postgres parity verified by re-running the same suite with `BASIC_MEMORY_TEST_POSTGRES=1` (real Postgres via testcontainers) — all green.

## 6. Gate & commit

- [x] 6.1 `just check` green (ruff `--fix` + format + `ty`). _(The `just` binary on PATH in this env is a broken Python shim; ran the underlying `uv run ruff check --fix --unsafe-fixes`, `ruff format`, `ty check` directly — all clean.)_
- [x] 6.2 Unit tests green, including the new inline-tag case.
- [x] 6.3 Backend parity green: SQLite + Postgres agree on the inline-tag query.
- [x] 6.4 Commit signed.

## Notes — implement-time findings & decisions

- **Open Q resolved (shared vs. duplicated):** per-backend. No shared helper to change once; both subclasses edited identically in intent.
- **Open Q resolved (value/op shape):** `--tag`/`tags` reaches the repository as `metadata_filters["tags"]` with op `contains`. The observation clause reuses the same per-value parameter that the entity clause already binds (`value_param` on SQLite, `tag_param = json.dumps([val])` on Postgres), so multi-value repeatable `--tag` works.
- **Gate choice (important subtlety):** the observation-tag OR clause is gated on **`filt.path_parts == ["tags"]`** on *both* backends, NOT on SQLite's `use_tags_column`. Rationale: `entity.tags_json` is a **migration-only computed column** (not present in the `Entity` ORM model; added by `d7e8f9a0b1c2_add_structured_metadata_indexes`). The unit-test DB is built from model metadata (`create_all`), so `tags_json` is absent there and `use_tags_column` is `False` — gating on it would silently disable the observation clause in tests (and would be inconsistent with the Postgres gate). The path-based gate fires for any `tags` filter regardless of whether the computed column exists, is identical on both backends, and correctly excludes generic `contains` filters on other metadata arrays. Verified: the clause fires in both the `use_tags_column=True` (prod, computed column present) and `False` (test / pre-migration) paths.
- **NULL safety:** `json_each(NULL)` returns zero rows without error on SQLite (verified empirically); so `json_each(observation.tags)` is safe when the column is NULL or `[]`. Postgres `observation.tags::jsonb @> …` likewise yields false for NULL/empty. Mirrors the existing `entity.tags_json` idiom.
- **Test file note:** the proposal named `tests/repository/test_accepted_note_search_repository.py`, but that file tests `AcceptedNoteSearchRepository` (a separate "hot search row" repo), not the metadata-filter path. Added coverage to `test_search_text_with_metadata_filters.py` instead, which is where the SQLite/Postgres search-repo metadata-filter behavior is actually exercised (same `search_repository` + `session_maker` fixture pattern).
