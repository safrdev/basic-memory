## Implementation tasks

- [ ] **1. Add the field to the repository row.** Edit `src/basic_memory/repository/search_index_row.py`: add `fts_matched: bool = False` to the `SearchIndexRow` dataclass (computed field, not a DB column; `from_mapping` does not touch it). Verify: `uv run ty check src/basic_memory/repository/search_index_row.py` clean.
- [ ] **2. Set it on the hybrid path.** Edit `src/basic_memory/repository/search_repository_base.py::_search_hybrid._materialize` (~`:2191`): set `fts_matched = fts_scores.get(row_key, 0.0) > 0` via the existing `replace(row, ...)` call. `fts_scores` is in the enclosing scope. Verify: `uv run pytest tests/repository -k hybrid -x`.
- [ ] **3. Set it on the pure retrieval modes.** In `_retrieve` (~`:1587-1644`), set `fts_matched=True` on the returned rows for the FTS / title / permalink modes; leave pure-vector rows at the `False` default. If `_retrieve` is not the single choke point, tag at the concrete `search()` return in `sqlite_search_repository.py` / `postgres_search_repository.py` (verify-item in design.md).
- [ ] **4. Add the field to the API schema.** Edit `src/basic_memory/schemas/search.py::SearchResult` (`:125`): add `fts_matched: Optional[bool] = None`. Verify: `uv run ty check src/basic_memory/schemas/search.py` clean.
- [ ] **5. Map the field to the API result.** Edit `src/basic_memory/api/v2/utils.py::to_search_results` (`:268-282`): add `fts_matched=result.fts_matched` next to `matched_chunk=result.matched_chunk_text`.
- [ ] **6. (Optional) Human/text output.** Edit `src/basic_memory/mcp/tools/search.py::_format_search_markdown` (`:394-397`): add a `lexical: yes/no` line derived from `r.fts_matched`. (JSON output needs no change — `model_dump` covers it.)
- [ ] **7. Unit tests — repository (covered module, required).** In `tests/repository/` add: (a) hybrid result in both legs → `fts_matched=True`; (b) hybrid vector-only result → `fts_matched=False`; (c) pure-FTS (`search_type="text"`) → all `True`; (d) pure-vector → all `False`. Use the in-memory SQLite unit fixtures already in that dir.
- [ ] **8. Integration test — passthrough.** In `test-int/` add: run `search_notes(..., output_format="json")` and assert every result object in the payload contains a boolean `fts_matched` (covers D5 / `exclude_none`).
- [ ] **9. Static + type gate.** `just check` green (ruff `--fix` + format + `ty`). If the `just` shim is broken in the worktree, use `uv run ruff check . --fix && uv run ruff format . && uv run ty check src tests test-int`.
- [ ] **10. Full gate + commit.** Run `just check` and `just test-sqlite`; both green. Then `git commit -s -m "feat(core): expose fts_matched lexical-containment flag on search results"` (DCO signed). One customization = one commit.

## Acceptance (verbatim)

```bash
just check            # green: ruff + format + ty
just test-sqlite      # green incl. new fts_matched unit + integration tests
```

- Unit (`tests/repository/`): hybrid dual-source `True`; hybrid vector-only `False`; pure-FTS all `True`; pure-vector all `False`.
- Integration (`test-int/`): the MCP/CLI JSON payload always contains a boolean `fts_matched` on every result.

## Notes

- The change is **additive and backend-neutral** (both backends inherit `_search_hybrid` / `_retrieve` from `search_repository_base.py`). Postgres parity is verified by `just test` once Docker is available; SQLite is the gate in this env.
- No schema migration, no backfill. Rollback = revert the field + the three set-sites + the schema map.
