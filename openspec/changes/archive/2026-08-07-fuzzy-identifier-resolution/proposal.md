## Why

`bm tool edit-note "test-atomic-write"` created a duplicate instead of editing the original entity. Short titles don't resolve reliably — getting the identifier wrong silently creates an orphan entity. The full permalink (`liberator/docs/specs/test-atomic-write`) works, but at scale (100+ entities) requiring the full permalink for every capture is friction the skill prescribes around rather than fixes. We need a conservative fuzzy step so a short title resolves to its unique intended entity when there is exactly one candidate, and refuses (listing candidates) when ambiguous. This is a POC friction point now; upstream contribution is deferred (better as a discussion first — it changes resolution semantics).

**Acceptance bar (one line):** `bm tool edit-note "test-atomic-write"` edits the unique match instead of orphan-duplicating; an ambiguous short title prints the candidates + a warning and does not mutate; a no-match still creates; `just check` is green; `just test-unit-sqlite` passes including unique/ambiguous/no-match cases.

## What Changes

- **Add a conservative fuzzy-resolution step** to the entity identifier resolver (`services/link_resolver.py::LinkResolver`), attempted **after** the existing exact-match steps (exact permalink → exact title (shortest-path) → file path) fail. The step: find entities whose permalink ends with `/<normalized-short>` or whose normalized title matches the short identifier.
  - **Exactly one candidate** → resolve to it.
  - **More than one candidate** → do NOT mutate; return the candidate list with a warning (especially in `strict`/destructive edit paths).
  - **Zero candidates** → current behavior (create new).
- **Normalization:** reuse the existing `normalize_link_text` lowering (from `indexing/link_resolution.py`; there is a parallel one in `link_resolver.py`) so `Test Atomic Write`, `test-atomic-write`, and a permalink suffix `test-atomic-write` compare equal.
- **Never silently edit the wrong entity.** The cardinal invariant: ambiguity is safe-fail (list + warn, no mutate), never a guess. This protects the create-vs-edit decision — today "no exact match = create"; fuzzy resolution must not turn that into "silently edit a different entity."
- **Respect `strict` mode.** The resolver already has a `strict` flag for destructive edit/move paths (issue #1148). Fuzzy resolution honors it: in strict mode, ambiguity always refuses; in non-strict (read) mode, behavior may surface candidates but still must not silently pick the wrong one.

## Capabilities

### New Capabilities

- `identifier-resolution`: how BM resolves a note identifier (title / permalink / `memory://` URL / short title) to an entity — exact match first, then conservative fuzzy resolution of short titles to a unique candidate, refusing (with candidates) on ambiguity, and falling back to create only on zero candidates.

### Modified Capabilities

<!-- None — no existing specs under openspec/specs/. -->

## Impact

- **Code — the resolver:** `src/basic_memory/services/link_resolver.py` (`LinkResolver.resolve_link` / `resolve_entity`; the resolution-order docstring ~lines 88–103; `build_permalink_resolution_candidates`; `normalize_link_text` ~line 74). The fuzzy step is added here, after the exact steps.
- **Code — repository lookup:** `src/basic_memory/repository/entity_repository.py` (`get_by_permalink`, `get_by_title` (shortest-path), `get_by_file_path`) — add/extend a lookup for "permalink ends with `/<short>`" and normalized-title match returning the candidate set (not just the first).
- **Code — normalization reuse:** `src/basic_memory/indexing/link_resolution.py::normalize_link_text` (the lowering). Note: this is the indexing-time `[[wiki-link]]` resolver, a *different* path from the CLI identifier path; reuse its lowering only.
- **CLI (reference only):** `src/basic_memory/cli/commands/tool.py` (`edit-note`/`write-note`/`read-note` `<identifier>` → MCP tool → API → `LinkResolver`) — the invocation surface; the change is in the resolver, not the command plumbing.
- **Tests:** `tests/cli/test_tool*.py` / `test-int/cli/`; resolver tests in `tests/services/`. Add: unique short title → edits (no duplicate); ambiguous → warns + lists candidates + no mutate; no match → creates. Because the resolver is NOT coverage-omitted, it must have unit coverage.
- **Scope: feature, one commit.** No schema change.
