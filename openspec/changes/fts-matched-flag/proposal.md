## Why

Hybrid search (the default when semantic search is on) fuses the FTS and vector legs into a single relevance number — `max(v,f) + 0.3·min(v,f)` (`search_repository_base.py::_search_hybrid`). That score measures *relevance*, not lexical containment: a result can land at 0.6–0.75 purely from vector (semantic) proximity with the search term **absent** from the note. An agent that needs "is this word actually in the note?" cannot read that off the score. The only score-grounded containment rule (`> 1.0`, which requires the FTS leg to have fired) is a high threshold that drops legitimate weak hits — and it **disappears entirely once the reranker is on**, because the reranker rescores to a semantic `[0, 1]` with no fusion bonus. We are enabling the reranker for our build, so we need an explicit, deterministic lexical-containment signal on the result itself. Upstream contribution is deferred.

**Acceptance bar (one line):** every search result carries an `fts_matched: bool` that is `True` exactly when the lexical (FTS) retrieval leg returned the row; for a single-term query it is `True` iff the term's token is in the indexed text (exact-token on SQLite, stemmed on Postgres); vector-only results are `False`; `just check` is green and `just test-sqlite` passes with fts-matched coverage on the FTS, vector, and hybrid paths.

## What Changes

- **Expose `fts_matched` on search results.** The FTS leg of hybrid already knows, per result, whether it matched — `fts_scores` keyed by `(type, id)` in `_search_hybrid` (`search_repository_base.py:2153-2163`). Surface that existing fact as a boolean; do **not** recompute it.
  - **Hybrid:** `fts_matched = fts_scores.get(key, 0.0) > 0`, set in `_materialize` (`:2191`). It **survives reranking**: `_materialize` runs *before* `_rerank_and_paginate`, and the reranker only overwrites `score`.
  - **Pure FTS / title / permalink search:** `True` for every returned row (these are lexical retrievals).
  - **Pure vector search:** `False` for every returned row (the row dataclass default).
- **Thread it to the API schema:** add `fts_matched` to `SearchIndexRow` (the repository row), to `SearchResult` (the API schema), and map it in `to_search_results`.
- **MCP JSON needs no code change.** `search_notes` returns `response.model_dump(mode="json", exclude_none=True)` (`mcp/tools/search.py:594,686,1234`), so `fts_matched` on `SearchResult` serializes automatically — provided it is always populated (never left `None`), which the rules above guarantee.
- **Precision characteristic (documented, not a bug):** for multi-term queries the FTS leg may OR-relax (`allow_relaxed=True` in hybrid), so `fts_matched: True` means "≥ 1 query token matched," not "every term is verbatim present." For single-term queries it is effectively "the token is present." Backend tokenizer differs: SQLite `unicode61` is exact-token; Postgres `to_tsquery('english')` stems.

## Capabilities

### New Capabilities

- `fts-matched-flag`: every search result (FTS, title, permalink, vector, hybrid) exposes an `fts_matched` boolean indicating whether the lexical/FTS retrieval leg returned the row — a deterministic lexical-containment signal independent of the fused relevance score, and stable whether or not the reranker is enabled.

### Modified Capabilities

<!-- None — no existing spec under openspec/specs/ covers the search-result shape. `search-tag-filtering` is narrowly about tag filtering, not result fields. -->

## Non-goals

- **Not flipping the reranker default in the fork.** The reranker stays off by default upstream; we enable it per-user (`bm config set reranker_enabled true`). Editing `config_models.py:430` would churn an upstream-owned file for no fork benefit. `fts_matched` is reranker-agnostic.
- **Not changing the score, the fusion formula, or the reranker.** `fts_matched` is purely additive.
- **Not guaranteeing every query term is verbatim present on multi-term queries** (FTS OR-relaxation; see above). For single-term queries it is exact.
- **Not a new DB column or migration.** The field is computed in the retrieval hot path from data already available (`fts_scores`); `SearchIndexRow.from_mapping` does not touch it.
- **Not adding `fts_matched` to non-search result shapes** (read_note, build_context item lists). Scoped to search results only.

## Impact

- `src/basic_memory/repository/search_index_row.py` — add `fts_matched: bool = False` to the `SearchIndexRow` dataclass (computed, not a DB column).
- `src/basic_memory/repository/search_repository_base.py` — set it in `_search_hybrid._materialize` (~`:2191`, from `fts_scores`); set `True` on the pure-FTS / title / permalink retrieval path in `_retrieve` (~`:1587-1644`); pure-vector (`_search_vector_only`, ~`:1975-1981`) keeps the default `False`. Both backends (SQLite, Postgres) inherit from this base — no per-backend change.
- `src/basic_memory/schemas/search.py` — add `fts_matched: Optional[bool] = None` to `SearchResult` (`:125`).
- `src/basic_memory/api/v2/utils.py` — map `fts_matched=result.fts_matched` in `to_search_results` (`:268-282`, alongside `matched_chunk=result.matched_chunk_text`).
- `src/basic_memory/mcp/tools/search.py` — **optional**: add a `lexical: yes/no` line to `_format_search_markdown` (`:394-397`) for the human/text output. JSON output needs no change.
- **Tests:** `tests/repository/` (FTS/vector/hybrid fts-matched — unit, in-memory SQLite; the repository is **not** coverage-omitted) + `test-int/` (MCP/API passthrough: JSON payload includes `fts_matched`).
- **Scope: feature, one commit.** No schema migration. Additive field only.

*Guiding principle:* build to our need; upstream deferred; acceptance is "works for us, cleanly." `fts_matched` is the deterministic lexical-containment signal the fused score cannot provide — especially once the reranker (enabled in our build via config) collapses scores to semantic `[0, 1]`.
