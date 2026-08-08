## Context

Search results flow: repository `SearchIndexRow` → `to_search_results` (`api/v2/utils.py:209`) → `SearchResult` (Pydantic, `schemas/search.py:125`) → `SearchResponse` → `response.model_dump(mode="json", exclude_none=True)` in the MCP `search_notes` tool (`mcp/tools/search.py:594,686,1234`). So any field added to `SearchResult` reaches agents in the JSON payload automatically, as long as it is populated (not `None`, since the dump uses `exclude_none=True`).

The fused hybrid score lives in `_search_hybrid` (`search_repository_base.py:2061`):

```
fused = max(v, f) + 0.3 * min(v, f)        # FUSION_BONUS = 0.3
```

- `v` = vector cosine similarity, raw `[0, 1]` (not re-normalized).
- `f` = FTS score, **batch-normalized to `[0, 1]`** via `abs(score)/fts_max` over that query's FTS rows (`:2148-2159`).

FTS membership is already known per result while fusing: `fts_scores` and `fts_ranks` are built keyed on `(type, id)` (`:2153-2164`). A row is FTS-matched iff `fts_scores.get(key, 0.0) > 0` (the gate at `:2160-2162` zeroes sub-threshold values). That fact is exactly the containment signal we want — it is just not surfaced today.

Retrieval dispatch is `_retrieve` (`search_repository_base.py:~1587-1644`), which selects FTS, vector, or hybrid by `retrieval_mode`. Both backends inherit from `SearchRepositoryBase`, so the change is backend-neutral.

## Goals / Non-Goals

**Goals:**
- Every search result exposes `fts_matched: bool` — `True` when the lexical/FTS leg returned the row, `False` when it is a vector-only / semantic-neighbor result.
- The signal is **deterministic** and independent of the relevance score; it survives reranking (reranker rescores `score` only).
- Additive only: no score/formula/reranker change, no DB column, no migration. One commit.

**Non-Goals:**
- Not flipping the reranker default (per-user config only).
- Not guaranteeing every multi-term query term is verbatim present (OR-relaxation: `fts_matched: True` = "≥ 1 token matched").
- Not a verbatim-substring guarantee — `fts_matched` reflects the **backend tokenizer** (SQLite `unicode61` exact-token; Postgres `english` stemming).

## Decisions

**D1 — Derive `fts_matched` from the existing `fts_scores`, never recompute.** *Why:* the FTS leg already records, per `(type, id)`, whether it matched; recomputing would duplicate FTS logic and risk drift. *Where:* `_search_hybrid._materialize` sets `fts_matched = fts_scores.get(row_key, 0.0) > 0`. *Alternative:* scan `matched_chunk` for the literal term — rejected: that re-implements tokenization incorrectly (FTS matches tokens, not substrings) and breaks on stemming/relaxation.

**D2 — `fts_matched` rides on the row, so it survives reranking.** *Why:* `_materialize` runs before `_rerank_and_paginate` (`:2206`), and the reranker overwrites only `score` (via `replace(row, score=...)`). So with the reranker ON — when scores collapse to semantic `[0,1]` and the `> 1.0` signal vanishes — `fts_matched` becomes the **only** deterministic containment signal. This is the point of the change.

**D3 — Pure-FTS / title / permalink → `True`; pure-vector → `False`.** *Why:* these modes are unambiguously lexical or unambiguously semantic. Set `True` once on the FTS result list at the `_retrieve` dispatch boundary; vector rows keep the dataclass default `False`. No per-row branching needed in the pure paths.

**D4 — Field is computed, not persisted.** *Why:* it is derivable from in-flight retrieval state; a column would force a migration and a backfill for no query benefit. `SearchIndexRow.from_mapping` does not touch it (it stays at the `False` default and is set post-hydration).

**D5 — Always populate, never leave `None`.** *Why:* the MCP JSON dump is `exclude_none=True`; a `None` field would be silently dropped from the agent payload. `SearchResult.fts_matched` defaults to `None` for schema tolerance, but every populated result sets it to a real bool.

## Risks / Trade-offs

- **[Multi-term OR-relaxation over-reports "matched"]** → `fts_matched: True` means ≥ 1 query token matched, not all. → *Mitigation:* documented in the spec/proposal; for single-term queries (the common agent case) it is exact. An agent needing "all terms present" should AND-split the query or run `search_type="text"`.
- **[Backend tokenizer divergence]** → SQLite `unicode61` = exact-token; Postgres `english` = stemmed. → *Mitigation:* documented; both backends' FTS matches are still genuinely lexical. Run `just test-sqlite` (Postgres needs Docker).
- **[`exclude_none` drops an unset field]** → if any path forgets to set it, the field vanishes from JSON rather than defaulting visibly. → *Mitigation:* D5 + a test asserting the JSON payload always contains `fts_matched`.
- **[Coverage]** → the repository (`search_repository_base.py`) is **not** on the omit list, so the new branching needs unit coverage. The MCP text formatter (`mcp/tools/search.py`) and CLI are omitted → validated by integration, not unit.

## Upstream conventions — contributing & testing

_This is the team's first Python project. These conventions are reproduced here so an implementer works straight from the spec._

**Tooling:** `uv` (package manager) + `just` (task runner). Python 3.12+, full type hints (3.12 `type` aliases / PEP 695), 100-char line max. Lint + format: `ruff`. Types: `ty` (pyright available). Setup: `just install` (→ `uv sync`). (In a worktree where the `just` shim is broken, fall back to `uv run ruff` / `uv run ty check` / `uv run pytest`.)

**Tests — pytest, two homes:**
- `tests/` — unit; fast, mocked; in-memory SQLite for DB code. Mirrors the module path (`tests/repository/…`).
- `test-int/` — integration; real filesystem + real DB; SQLite **and** Postgres (testcontainers). Do not mock inside integration tests.
- `testpaths = ["tests", "test-int", "plugins"]`; `asyncio_mode = "strict"` → async tests need `@pytest.mark.asyncio`. Markers: `benchmark`, `slow`, `postgres`, `windows`, `smoke`, `semantic`, `live`.

**Coverage — "practical 100%":** `--cov=basic_memory` on by default; new code in covered modules must be covered. `search_repository_base.py` and `schemas/` are **NOT** omitted → unit coverage required. (Omitted, for reference: `cli/**`, `watch_service.py`, `db.py`, `services/initialization.py`, `mcp/tools/search.py`, etc.)

**Run commands (exact):** `just test` (full gate, SQLite+Postgres) · `just test-sqlite` · `just test-unit-sqlite` · `just test-int-sqlite` · `just fast-check` (ruff `--fix` + format + `ty`) · `just check` (`fix`+`format`+`typecheck`).

**Prove this change (exact commands + tests):**
- `just check` — green.
- `just test-sqlite` — green, including: (a) hybrid result present in both legs → `fts_matched=True` and score `> 1.0` when reranker is off; (b) vector-only hybrid result → `fts_matched=False`; (c) `search_type="text"` → all results `True`; (d) `search_type="vector"` → all results `False`; (e) the MCP/CLI JSON payload always contains `fts_matched`.
- `just test` (SQLite + Postgres) — green, so the field agrees on both backends.

**Commits:** sign every commit `git commit -s` (DCO). One customization = one commit.

## Migration Plan

1. Add `fts_matched: bool = False` to `SearchIndexRow`.
2. Set it in `_search_hybrid._materialize` from `fts_scores` (D1, D2).
3. Set `True` on the pure-FTS / title / permalink path at the `_retrieve` boundary; confirm vector stays `False` (D3, D4).
4. Add `fts_matched: Optional[bool] = None` to `SearchResult`; map it in `to_search_results`.
5. (Optional) add a `lexical:` line to `_format_search_markdown`.
6. Add unit + integration tests (above). `just check` + `just test-sqlite` green → commit (`git commit -s`).
7. **Rollback:** revert the field + the three set-sites + the schema map. No data migration — fully reversible.

## Open Questions

- Verify-item: confirm `_retrieve` is the single dispatch boundary where pure-FTS results can be tagged `True` in one place (vs. per-backend `search()`). Expected yes — both backends inherit `_retrieve`; if not, tag at the concrete `search()` return in `sqlite_search_repository.py` / `postgres_search_repository.py`.
- Verify-item: confirm the multi-project merge path (`_qualify_results_for_project` → `result.model_dump()`) preserves `fts_matched` through the dict merge. Expected yes — it is a plain key once `SearchResult` carries it.
