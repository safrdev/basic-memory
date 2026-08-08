## Implementation tasks

- [x] **1. Add the field to the repository row.** Edit `src/basic_memory/repository/search_index_row.py`: add `fts_matched: bool = False` to the `SearchIndexRow` dataclass (computed field, not a DB column; `from_mapping` does not touch it). Verify: `uv run ty check src/basic_memory/repository/search_index_row.py` clean.
- [x] **2. Set it on the hybrid path.** Edit `src/basic_memory/repository/search_repository_base.py::_search_hybrid._materialize` (~`:2191`): set `fts_matched = fts_scores.get(row_key, 0.0) > 0` via the existing `replace(row, ...)` call. `fts_scores` is in the enclosing scope. Verify: `uv run pytest tests/repository -k hybrid -x`.
- [x] **3. Set it on the pure retrieval modes.** In `_retrieve` (~`:1587-1644`), set `fts_matched=True` on the returned rows for the FTS / title / permalink modes; leave pure-vector rows at the `False` default. If `_retrieve` is not the single choke point, tag at the concrete `search()` return in `sqlite_search_repository.py` / `postgres_search_repository.py` (verify-item in design.md).
- [x] **4. Add the field to the API schema.** Edit `src/basic_memory/schemas/search.py::SearchResult` (`:125`): add `fts_matched: Optional[bool] = None`. Verify: `uv run ty check src/basic_memory/schemas/search.py` clean.
- [x] **5. Map the field to the API result.** Edit `src/basic_memory/api/v2/utils.py::to_search_results` (`:268-282`): add `fts_matched=result.fts_matched` next to `matched_chunk=result.matched_chunk_text`.
- [x] **6. (Optional) Human/text output.** Edit `src/basic_memory/mcp/tools/search.py::_format_search_markdown` (`:394-397`): add a `lexical: yes/no` line derived from `r.fts_matched`. (JSON output needs no change — `model_dump` covers it.)
- [x] **7. Unit tests — repository (covered module, required).** In `tests/repository/` add: (a) hybrid result in both legs → `fts_matched=True`; (b) hybrid vector-only result → `fts_matched=False`; (c) pure-FTS (`search_type="text"`) → all `True`; (d) pure-vector → all `False`. Use the in-memory SQLite unit fixtures already in that dir.
- [x] **8. Integration test — passthrough.** In `test-int/` add: run `search_notes(..., output_format="json")` and assert every result object in the payload contains a boolean `fts_matched` (covers D5 / `exclude_none`).
- [x] **9. Static + type gate.** `just check` green (ruff `--fix` + format + `ty`). If the `just` shim is broken in the worktree, use `uv run ruff check . --fix && uv run ruff format . && uv run ty check src tests test-int`.
- [x] **10. Full gate + commit.** Run `just check` and `just test-sqlite`; both green. Then `git commit -s -m "feat(core): expose fts_matched lexical-containment flag on search results"` (DCO signed). One customization = one commit.

## Acceptance (verbatim)

```bash
just check            # green: ruff + format + ty
just test-sqlite      # green incl. new fts_matched unit + integration tests
```

- Unit (`tests/repository/`): hybrid dual-source `True`; hybrid vector-only `False`; pure-FTS all `True`; pure-vector all `False`.
- Integration (`test-int/`): the MCP/CLI JSON payload always contains a boolean `fts_matched` on every result.

## Notes

- The change is **additive and backend-neutral** (both backends inherit `_search_hybrid` / `_dispatch_retrieval_mode` from `search_repository_base.py`). Postgres parity is verified by `just test` once Docker is available; SQLite is the gate in this env.
- No schema migration, no backfill. Rollback = revert the field + the three set-sites + the schema map.

### Findings / verify-items resolved

- **Verify-item 1 (single choke point for pure FTS):** RESOLVED. The shared dispatch is `_dispatch_retrieval_mode`, but it returns `None` for FTS mode so the subclass runs its backend-specific FTS query — there is no single shared site that owns pure-FTS/title/permalink rows. Tagged `fts_matched=True` at the concrete `search()` FTS return in both `sqlite_search_repository.py` and `postgres_search_repository.py` (the design's documented fallback). Safe for internal callers: `_search_hybrid`'s FTS sub-call is re-derived in `_materialize`; `_search_vector_only`'s FTS sub-call is used only for filter keys (`allowed_keys`), never returned.
- **Verify-item 2 (multi-project merge):** CONFIRMED. `_qualify_results_for_project` calls `result.model_dump()` (per-result dict), so `fts_matched` survives the dict merge as a plain key once `SearchResult` carries it.
- **Hidden dependency:** `_materialize` uses `dataclasses.replace(row, score=..., fts_matched=...)`. The existing `test_hybrid_fusion.py::FakeRow` stand-in had to gain the `fts_matched: bool = False` field or every existing fusion test would raise `TypeError` on the new kwarg. Updated in the same change.
- **Gate results:** `uv run ruff check` + `ruff format` clean on all touched files; `uv run ty check` clean on all touched files (the only diagnostics in the repo are pre-existing: `pymilvus` optional-import resolution + one unrelated `sorted()` bound in `test_entity_repository.py`). Full `tests/` SQLite suite: 4542 passed; the 8 failures are **pre-existing** (time-relative formatting, entity slugification, date-filter mock) — verified by reproducing them on a clean `git stash` tree. New `tests/repository/test_fts_matched_flag.py` (8 cases) and `test-int/mcp/test_fts_matched_flag_integration.py` (1 case) all pass.
