# Tasks — `--tag` spans inline observation tags

_Implementation steps for Customization 3. Each task names the exact file/symbol and is independently verifiable. Convention reference: see `design.md` → "Upstream conventions — contributing & testing". The search repositories and service are NOT coverage-omitted — this change must have unit coverage on both backends._

## 1. Extend the tag filter — SQLite backend

- [ ] 1.1 In `src/basic_memory/repository/sqlite_search_repository.py`, in the `tags` metadata-filter branch (~lines 805–848), add an OR condition so an entity matches if its `entity.tags_json` matches **OR** any of its observations carries the tag in `observation.tags` (e.g. `EXISTS (SELECT 1 FROM observation WHERE observation.entity_id = entity.id AND EXISTS (SELECT 1 FROM json_each(observation.tags) WHERE value = :tag))`).
- [ ] 1.2 Verify the value/op shape (`contains` op via `json_each`) is reused so multi-value `--tag` repeatable inputs work.

## 2. Extend the tag filter — Postgres backend

- [ ] 2.1 In `src/basic_memory/repository/postgres_search_repository.py`, mirror the change at the parallel metadata-filter branch (~line 731+) using Postgres JSON syntax (`observation.tags @> …` or `jsonb_exists`) so SQLite and Postgres produce identical result sets.

## 3. Confirm shared-helper vs. duplicated SQL (implement-time verify)

- [ ] 3.1 Confirm whether the tag-filter SQL is factored into a shared base helper in `search_repository_base.py` or duplicated per backend. If shared, change it once and ensure both subclasses pick it up; if duplicated, both edits above are complete.

## 4. CLI + service plumbing

- [ ] 4.1 Update the `--tag` help text in `src/basic_memory/cli/commands/tool.py` (~line 1135) from "Filter by frontmatter tag (repeatable)" to a tag-level-agnostic wording.
- [ ] 4.2 Review `src/basic_memory/services/search_service.py` (~lines 111–138) — ensure `--tag` still routes to `metadata_filters["tags"]`; add a distinct signal only if the repository needs to know to include observations (per D3, the repository infers this from the `tags` filter key, so likely no change).

## 5. Tests (unit coverage required — module is covered)

- [ ] 5.1 Add to `tests/repository/test_accepted_note_search_repository.py` (or the search-service tests): a note whose only `<value>` tag is an inline observation `#tag` is returned by `--tag <value>`.
- [ ] 5.2 Add/keep: a note with a frontmatter-only tag still matches (no regression).
- [ ] 5.3 Add/keep: a tag absent at both levels is not matched.
- [ ] 5.4 Cover the SQLite path in unit tests; keep Postgres parity green.

## 6. Gate & commit

- [ ] 6.1 Run `just check` (ruff `--fix` + format + `ty`).
- [ ] 6.2 Run `just test-unit-sqlite` — green, including the new inline-tag case.
- [ ] 6.3 Run `just test` (SQLite + Postgres) — green, so both backends agree on the inline-tag query.
- [ ] 6.4 Commit as one atomic commit, signed: `git commit -s -m "feat: --tag search filter spans entity and observation tags"`.
