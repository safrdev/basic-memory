# identifier-resolution Specification

## Purpose
How BM resolves a note identifier (title / permalink / `memory://` URL / short title) to an entity — exact match first, then conservative fuzzy resolution of short titles to a unique candidate (permalink-suffix or `generate_permalink`-normalized title), refusing with candidates on ambiguity (never silently editing the wrong entity), and falling back to create only on zero candidates.

## Requirements
### Requirement: Short titles resolve to a unique entity

When an identifier does not match exactly (exact permalink, exact title, or file path), the resolver SHALL attempt conservative fuzzy resolution: it SHALL find entities whose permalink ends with `/<normalized-short-identifier>` or whose normalized title matches the normalized identifier. If exactly one candidate exists, the resolver SHALL resolve to it (so an edit targets the existing entity rather than creating a duplicate).

#### Scenario: Unique short title edits instead of duplicating
- **WHEN** an entity exists with permalink `liberator/docs/specs/test-atomic-write`
- **AND** `bm tool edit-note "test-atomic-write"` is run
- **THEN** the existing entity is edited (no duplicate entity is created)

#### Scenario: Unique title match resolves
- **WHEN** an entity exists with title `Test Atomic Write` and no exact permalink match for the identifier `test-atomic-write`
- **AND** normalization makes them equal
- **THEN** the resolver resolves to that entity

### Requirement: Exact matches keep their current behavior

The fuzzy step SHALL run only after the existing exact-match steps (exact permalink → exact title shortest-path → file path) fail. An identifier that matches exactly SHALL resolve exactly as before; fuzzy resolution SHALL NOT change existing exact-match behavior.

#### Scenario: Exact permalink still wins
- **WHEN** `bm tool edit-note "liberator/docs/specs/test-atomic-write"` is run and that permalink exists
- **THEN** it resolves to that entity by exact permalink (unchanged behavior)

#### Scenario: Exact title still resolves by shortest path
- **WHEN** multiple entities share an exact title in different folders
- **AND** the identifier exactly equals that title
- **THEN** the existing shortest-path resolution applies (unchanged)

### Requirement: Ambiguity is safe-fail, never a guess

When fuzzy resolution finds more than one candidate, the resolver SHALL NOT mutate. It SHALL return the candidate list with a warning. This SHALL hold unconditionally, and especially in `strict` (destructive edit/move) mode. The resolver MUST NEVER silently edit an entity chosen by guessing among multiple candidates.

#### Scenario: Ambiguous short title lists candidates and does not edit
- **WHEN** two entities have permalinks ending with `/x` (e.g. `a/specs/x` and `b/notes/x`)
- **AND** `bm tool edit-note "x"` is run
- **THEN** no entity is edited or created
- **AND** both candidates are listed with a warning naming them and their permalinks

#### Scenario: Strict mode refuses ambiguity
- **WHEN** `edit-note` (a destructive/strict path) is given an ambiguous short title
- **THEN** the resolver refuses to mutate and reports the candidates (strict multi-title behavior is preserved and extended to fuzzy candidates)

### Requirement: Zero candidates falls back to create

When fuzzy resolution finds no candidate, the resolver SHALL fall back to the current behavior (create a new entity). The fuzzy step SHALL NOT suppress entity creation when nothing matches.

#### Scenario: No match creates as before
- **WHEN** `bm tool edit-note "brand-new-note"` is run and no entity matches (exact or fuzzy)
- **THEN** a new entity is created (unchanged behavior)

### Requirement: Normalization is shared with link resolution

The fuzzy step SHALL lower identifiers using the existing `normalize_link_text` lowering (shared with the indexing-time `[[wiki-link]]` resolver), so case, slug, and punctuation variants compare equal. The CLI identifier path SHALL NOT introduce a divergent third normalizer.

#### Scenario: Case and slug variants compare equal
- **WHEN** an entity has permalink suffix `test-atomic-write`
- **AND** the identifier is `Test Atomic Write` or `test_atomic_write`
- **THEN** normalization makes them compare equal and resolution proceeds under the uniqueness rule

### Requirement: Behavior is backend-consistent

Identifier resolution SHALL produce identical results on SQLite and Postgres. A divergence between backends for the unique/ambiguous/no-match cases is a defect.

#### Scenario: SQLite and Postgres agree
- **WHEN** the same unique/ambiguous/no-match identifier cases are run on both backends
- **THEN** both resolve (unique), refuse (ambiguous), or create (no match) identically

