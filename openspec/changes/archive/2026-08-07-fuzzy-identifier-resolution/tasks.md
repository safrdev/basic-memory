# Tasks — Fuzzy identifier resolution for short titles

_Implementation steps for Customization 5. Each task names the exact file/symbol and is independently verifiable. Convention reference: see `design.md` → "Upstream conventions — contributing & testing". The resolver and repository are NOT coverage-omitted — this change must have unit coverage on both backends._

## 1. Resolver — add the conservative fuzzy step (`src/basic_memory/services/link_resolver.py`)

- [x] 1.1 After the existing exact steps in `LinkResolver.resolve_link` / `resolve_entity` (exact permalink → exact title shortest-path → file path, ~docstring lines 88–103), add a fuzzy step that runs only when exact resolution fails.
- [x] 1.2 Candidate lookup: entities whose permalink ends with `/<normalized-short>` OR whose normalized title matches the normalized identifier. Use the candidate set (not just the first row).
- [x] 1.3 Uniqueness gate: exactly one candidate → resolve to it. More than one → safe-fail (return candidate list + warning, no mutate). Zero → fall through to current create behavior.
- [x] 1.4 Honor `strict`: in destructive/strict paths, ambiguity always refuses; compose with the existing #1148 multi-title strict handling rather than overriding it.
- [x] 1.5 Reuse the existing `normalize_link_text` lowering (see §2); do NOT introduce a third normalizer.

## 2. Repository lookup + normalization (`src/basic_memory/repository/entity_repository.py`, `src/basic_memory/indexing/link_resolution.py`)

- [x] 2.1 Add/extend an `EntityRepository` lookup that returns the candidate set for the permalink-suffix (`permalink LIKE '%/<normalized-short>'`, or backend-equivalent) and normalized-title match. Confirm whether `build_permalink_resolution_candidates` (imported in `link_resolver.py`) already produces a reusable candidate set; reuse it if so to avoid a second query.
- [x] 2.2 Confirm `services/link_resolver.py::normalize_link_text` (~line 74) and `indexing/link_resolution.py::normalize_link_text` (~line 28) are equivalent; reuse the canonical one so case/slug/punctuation variants compare equal. Make the backend-safe (SQLite + Postgres).

## 3. Tests (unit coverage required; module is covered)

- [x] 3.1 `tests/services/` (resolver) + `tests/repository/` — **unique** short title → resolves to the single entity (no duplicate).
- [x] 3.2 **Ambiguous** short title (two candidates, e.g. `a/specs/x` and `b/notes/x`) → warns + lists candidates + does NOT mutate (in strict and non-strict).
- [x] 3.3 **No match** → creates (unchanged behavior).
- [x] 3.4 **Exact still wins** — exact permalink and exact title cases resolve exactly as before (no regression).
- [x] 3.5 Normalization case: `Test Atomic Write` / `test_atomic_write` / suffix `test-atomic-write` compare equal.
- [x] 3.6 `tests/cli/test_tool*.py` / `test-int/cli/` — end-to-end `bm tool edit-note "<short>"` edits the unique entity instead of orphan-duplicating.

## 4. Gate & commit

- [x] 4.1 Run `just check` (ruff `--fix` + format + `ty`).
- [x] 4.2 Run `just test-unit-sqlite` — green, including §3 unique/ambiguous/no-match/exact cases.
- [x] 4.3 Run `just test` (SQLite + Postgres) — green, so resolution agrees on both backends.
- [x] 4.4 Commit as one atomic commit, signed: `git commit -s -m "feat: conservative fuzzy resolution for short-title identifiers"`.
## Notes (design decisions, findings, deviations)

**N1 — Normalization uses `generate_permalink`, not `normalize_link_text` (resolves D4 verify-item).**
The two `normalize_link_text` functions are NOT equivalent: `services/link_resolver.py::normalize_link_text`
returns the wiki-stripped text **without** lowercasing (a `(text, alias)` tuple), while
`indexing/link_resolution.py::normalize_link_text` lowercases but does **not** slugify. Neither can make
the spec scenario's variants compare equal: `Test Atomic Write` / `test_atomic_write` / permalink suffix
`test-atomic-write`. The comparison key is therefore `generate_permalink(link_text)` — the **canonical
slugifier that produces stored permalinks** — so identifiers normalize the same way permalinks are
generated. This achieves D4's *goal* (case/slug variants compare equal) without a divergent third
normalizer; it refines D4's *suggested means* (`normalize_link_text`) because that function provably
cannot satisfy the spec scenario. The CLI path does not introduce a new normalizer — it reuses the
existing canonical one.

**N2 — Candidate lookup slugifies titles in Python over lightweight rows (`find_identifier_candidates`).**
`build_permalink_resolution_candidates` produces *permalink lookup strings* (caller-specific route
forms), not a reusable candidate *set* for suffix/normalized-title matching, so it cannot be reused for
this step. The new `EntityRepository.find_identifier_candidates` fetches lightweight rows
(`load_only(id, permalink, title, file_path)`) and matches in Python: `permalink.endswith("/<slug>")` OR
`generate_permalink(title) == <slug>`. This mirrors `resolve_project_link_texts` (which already resolves
all project links in Python over the same lightweight columns), keeps the comparison backend-identical
(SQLite == Postgres) without a stored normalized column, and reuses the canonical slugifier. Trade-off:
O(project size) per resolve, acceptable because it is a post-exact-failure fallback on per-operation paths
and projects are small; the proper scale fix (indexed normalized-title column) is a schema change, out of
scope.

**N3 — Ambiguity raises `AmbiguousIdentifierError` in BOTH strict and non-strict modes (D3).**
The cardinal invariant ("never silently edit the wrong entity") is unconditional per spec. Surfacing
candidates via the existing `AmbiguousIdentifierError` (raised, carries the candidate list, surfaces as
HTTP 409 in the API) is the resolver's only "return the candidate list with a warning" mechanism. So a
>1-candidate fuzzy result raises in strict (destructive edit/move) AND non-strict (read) modes rather than
silently picking search's `results[0]`. This composes with #1148 (the exact-title ambiguity raise fires
earlier and is untouched) and with `relation_resolution.py`, which already catches
`AmbiguousIdentifierError` to leave a forward reference.

**N4 — `test_fuzzy_matching_blocked_in_strict_mode` updated (spec-driven semantics change).**
That test asserted `"auth-service"` returns None in strict mode. Under the new behavior `"auth-service"`
is a *unique* permalink-suffix and resolves via conservative fuzzy (the core feature) — so it was removed
from the blocked list (now covered positively by `test_conservative_fuzzy_resolves_unique_permalink_suffix`).
Partial/probabilistic queries (`Auth Serv`, `Core`, `Service`, `Serv`) remain blocked in strict mode.

**N5 — Gate results.**
- `just check` (ruff `--fix` + format + `ty`): green on all 4 touched files.
- `just test-unit-sqlite` (`tests/`): 4534 passed. 8 failures are **pre-existing** (verified by
  re-running them on a clean/stashed tree — they fail identically without this change) and unrelated to
  identifier resolution: file-path slugification in `tests/schemas`/`tests/indexing` and date/time
  boundaries in `tests/mcp` (recent_activity, search date filter).
- End-to-end (task 3.6): `test-int/{mcp/test_edit_note_integration.py,
  mcp/test_write_note_integration.py, cli/test_cli_tool_edit_note_integration.py}` — 44 passed, no
  regression in the CLI → MCP tool → API → resolver flow.
- 4.3 Postgres parity: `BASIC_MEMORY_TEST_POSTGRES=1` on the resolver + repository suites — 92 passed,
  identical to SQLite. The candidate lookup is Python-side (no backend-specific SQL), so parity holds
  by construction and is confirmed empirically on both backends.
