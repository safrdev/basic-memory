# Tasks — Fuzzy identifier resolution for short titles

_Implementation steps for Customization 5. Each task names the exact file/symbol and is independently verifiable. Convention reference: see `design.md` → "Upstream conventions — contributing & testing". The resolver and repository are NOT coverage-omitted — this change must have unit coverage on both backends._

## 1. Resolver — add the conservative fuzzy step (`src/basic_memory/services/link_resolver.py`)

- [ ] 1.1 After the existing exact steps in `LinkResolver.resolve_link` / `resolve_entity` (exact permalink → exact title shortest-path → file path, ~docstring lines 88–103), add a fuzzy step that runs only when exact resolution fails.
- [ ] 1.2 Candidate lookup: entities whose permalink ends with `/<normalized-short>` OR whose normalized title matches the normalized identifier. Use the candidate set (not just the first row).
- [ ] 1.3 Uniqueness gate: exactly one candidate → resolve to it. More than one → safe-fail (return candidate list + warning, no mutate). Zero → fall through to current create behavior.
- [ ] 1.4 Honor `strict`: in destructive/strict paths, ambiguity always refuses; compose with the existing #1148 multi-title strict handling rather than overriding it.
- [ ] 1.5 Reuse the existing `normalize_link_text` lowering (see §2); do NOT introduce a third normalizer.

## 2. Repository lookup + normalization (`src/basic_memory/repository/entity_repository.py`, `src/basic_memory/indexing/link_resolution.py`)

- [ ] 2.1 Add/extend an `EntityRepository` lookup that returns the candidate set for the permalink-suffix (`permalink LIKE '%/<normalized-short>'`, or backend-equivalent) and normalized-title match. Confirm whether `build_permalink_resolution_candidates` (imported in `link_resolver.py`) already produces a reusable candidate set; reuse it if so to avoid a second query.
- [ ] 2.2 Confirm `services/link_resolver.py::normalize_link_text` (~line 74) and `indexing/link_resolution.py::normalize_link_text` (~line 28) are equivalent; reuse the canonical one so case/slug/punctuation variants compare equal. Make the backend-safe (SQLite + Postgres).

## 3. Tests (unit coverage required; module is covered)

- [ ] 3.1 `tests/services/` (resolver) + `tests/repository/` — **unique** short title → resolves to the single entity (no duplicate).
- [ ] 3.2 **Ambiguous** short title (two candidates, e.g. `a/specs/x` and `b/notes/x`) → warns + lists candidates + does NOT mutate (in strict and non-strict).
- [ ] 3.3 **No match** → creates (unchanged behavior).
- [ ] 3.4 **Exact still wins** — exact permalink and exact title cases resolve exactly as before (no regression).
- [ ] 3.5 Normalization case: `Test Atomic Write` / `test_atomic_write` / suffix `test-atomic-write` compare equal.
- [ ] 3.6 `tests/cli/test_tool*.py` / `test-int/cli/` — end-to-end `bm tool edit-note "<short>"` edits the unique entity instead of orphan-duplicating.

## 4. Gate & commit

- [ ] 4.1 Run `just check` (ruff `--fix` + format + `ty`).
- [ ] 4.2 Run `just test-unit-sqlite` — green, including §3 unique/ambiguous/no-match/exact cases.
- [ ] 4.3 Run `just test` (SQLite + Postgres) — green, so resolution agrees on both backends.
- [ ] 4.4 Commit as one atomic commit, signed: `git commit -s -m "feat: conservative fuzzy resolution for short-title identifiers"`.
