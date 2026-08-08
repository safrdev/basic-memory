# fts-matched-flag Specification

## Purpose
Every search result exposes an `fts_matched: bool` indicating whether the lexical (full-text) retrieval leg returned the row — a deterministic lexical-containment signal independent of the fused relevance score, and the only such signal once the reranker collapses scores to a semantic `[0, 1]`. Derived from the FTS leg's per-row membership during hybrid fusion; `True` for pure FTS/title/permalink results, `False` for vector-only (semantic-neighbor) results. Survives reranking (the reranker overwrites only the score), so it is stable whether or not the reranker is enabled.

## Requirements
### Requirement: Every search result exposes an fts_matched flag

Each search result returned by the search system — across FTS, title, permalink, vector, and hybrid retrieval — SHALL carry an `fts_matched: bool` field indicating whether the lexical (full-text) retrieval leg returned that row.

#### Scenario: Hybrid JSON payload contains fts_matched

- **WHEN** a hybrid search is run and results are returned as JSON
- **THEN** every result object contains an `fts_matched` key with a boolean value (never absent, never `null`)

### Requirement: fts_matched reflects lexical retrieval, not the score

For a hybrid search, `fts_matched` SHALL be `True` if and only if the FTS leg returned the row (the row is present in the FTS result set with a positive normalized score). It SHALL be `False` for rows returned only by the vector leg (semantic neighbors). The value SHALL be derived from the existing per-row FTS membership computed during fusion, not recomputed.

#### Scenario: Dual-source result is matched

- **WHEN** a result appears in both the FTS and the vector legs of a hybrid search
- **THEN** its `fts_matched` is `True`

#### Scenario: Vector-only semantic neighbor is not matched

- **WHEN** a result appears only in the vector leg (the search term is absent from the note)
- **THEN** its `fts_matched` is `False`, regardless of its relevance score

### Requirement: Pure retrieval modes set fts_matched deterministically

For `search_type` of `text`, `title`, or `permalink` (lexical retrievals), every result SHALL have `fts_matched = True`. For `search_type` of `vector`, every result SHALL have `fts_matched = False`.

#### Scenario: Text search marks all results matched

- **WHEN** `bm tool search-notes --text <word>` returns results
- **THEN** every result has `fts_matched = True`

#### Scenario: Vector search marks all results unmatched

- **WHEN** a pure vector search returns results
- **THEN** every result has `fts_matched = False`

### Requirement: fts_matched survives reranking

When the reranker is enabled, the reranker rescores result relevance to a semantic `[0, 1]`. `fts_matched` SHALL remain correct (reflecting the FTS leg) after reranking, because the reranker overwrites only the score.

#### Scenario: Reranker on does not corrupt fts_matched

- **WHEN** reranking is enabled and a hybrid search runs
- **AND** a result was returned by the FTS leg
- **THEN** its `fts_matched` is `True` even though its reranked score is in `[0, 1]`

### Requirement: fts_matched is always populated in the agent payload

The search result SHALL always set `fts_matched` to a real boolean before serialization, so the MCP JSON payload (which excludes `None`) never drops the field.

#### Scenario: No result omits fts_matched

- **WHEN** any search returns results through the API/MCP path
- **THEN** no serialized result omits the `fts_matched` key

### Requirement: Behavior is backend-consistent

`fts_matched` SHALL reflect the FTS leg consistently on SQLite and Postgres. The only permitted backend difference is the underlying tokenizer (SQLite `unicode61` exact-token vs. Postgres `english` stemming); the flag's presence and its derivation from FTS membership SHALL be identical.

#### Scenario: SQLite and Postgres agree on the flag

- **WHEN** the same FTS/vector/hybrid queries run on both backends
- **THEN** `fts_matched` is derived identically (the field exists and follows the FTS leg on both)

