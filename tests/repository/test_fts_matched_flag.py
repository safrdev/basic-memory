"""Unit tests for the fts_matched lexical-containment flag on search results.

Covers every derivation path required by the fts-matched-flag spec:

- hybrid dual-source (FTS + vector leg)  -> fts_matched=True
- hybrid vector-only (semantic neighbor) -> fts_matched=False
- pure FTS / title / permalink retrieval -> fts_matched=True
- pure vector retrieval                  -> fts_matched=False

The hybrid cases exercise ``_materialize`` derivation from ``fts_scores`` (D1/D2)
with a minimal concrete subclass; the pure-FTS and pure-vector cases exercise the
real SQLite backend through the shared ``search_repository`` fixture (D3/D4).
"""

from datetime import datetime, timezone
from typing import Any, Optional, cast, override
from unittest.mock import AsyncMock, patch

import pytest

from basic_memory.repository.embedding_provider import EmbeddingProvider
from basic_memory.repository.search_index_row import SearchIndexRow
from basic_memory.repository.search_repository_base import SearchRepositoryBase
from basic_memory.repository.sqlite_search_repository import SQLiteSearchRepository
from basic_memory.schemas.search import SearchItemType, SearchRetrievalMode

_NOW = datetime.now(timezone.utc)


def _row(
    *,
    id: int,
    type: str = "entity",
    score: float = 0.0,
    content_snippet: Optional[str] = None,
    matched_chunk_text: Optional[str] = None,
) -> SearchIndexRow:
    """A fully-formed SearchIndexRow for hybrid-fusion tests (the real dataclass)."""
    return SearchIndexRow(
        project_id=1,
        id=id,
        type=type,
        file_path=f"row/{id}.md",
        created_at=_NOW,
        updated_at=_NOW,
        title=f"row-{id}",
        permalink=f"row/{id}",
        score=score,
        content_snippet=content_snippet,
        matched_chunk_text=matched_chunk_text,
    )


# ---------------------------------------------------------------------------
# Hybrid path: minimal concrete subclass (mirrors test_hybrid_fusion.py)
# ---------------------------------------------------------------------------


def _fake_embedding_provider() -> EmbeddingProvider:
    return cast(
        EmbeddingProvider,
        type(
            "EP",
            (),
            {
                "model_name": "fake",
                "dimensions": 4,
                "embed_query": AsyncMock(return_value=[0.0] * 4),
                "embed_documents": AsyncMock(return_value=[]),
                "runtime_log_attrs": lambda self: {},
            },
        )(),
    )


class _HybridRepo(SearchRepositoryBase):
    """Minimal concrete subclass so ``_search_hybrid`` can run without a DB."""

    def __init__(self) -> None:
        self._semantic_enabled = True
        self._semantic_vector_k = 100
        self._semantic_min_similarity = 0.0
        self._embedding_provider = _fake_embedding_provider()
        self._vector_dimensions = 4
        self._vector_tables_initialized = True
        self.session_maker = None  # type: ignore[assignment]
        self.project_id = 1

    @override
    async def init_search_index(self) -> None:  # pragma: no cover
        pass

    @override
    def _prepare_search_term(self, term, is_prefix=True):  # pragma: no cover
        return term

    @override
    async def search(
        self,
        search_text: Optional[str] = None,
        permalink: Optional[str] = None,
        permalink_match: Optional[str] = None,
        title: Optional[str] = None,
        note_types: Optional[list[str]] = None,
        after_date: Optional[datetime] = None,
        search_item_types: Optional[list[SearchItemType]] = None,
        categories: Optional[list[str]] = None,
        metadata_filters: Optional[dict[str, Any]] = None,
        retrieval_mode: SearchRetrievalMode = SearchRetrievalMode.FTS,
        min_similarity: Optional[float] = None,
        limit: int = 10,
        offset: int = 0,
        allow_relaxed: bool = False,
    ) -> list[SearchIndexRow]:  # pragma: no cover
        return []

    @override
    async def _ensure_vector_tables(self) -> None:  # pragma: no cover
        pass

    @override
    async def _run_vector_query(
        self, session, query_embedding, candidate_limit
    ):  # pragma: no cover
        return []

    @override
    async def _write_embeddings(self, session, jobs, embeddings):  # pragma: no cover
        pass

    @override
    async def _delete_entity_chunks(
        self, session, entity_id, *, expected_deletions=None
    ):  # pragma: no cover
        return []

    @override
    async def _delete_stale_chunks(
        self, session, stale_ids, entity_id, *, expected_deletions=None
    ):  # pragma: no cover
        return []

    async def _update_timestamp_sql(self):  # pragma: no cover
        return "CURRENT_TIMESTAMP"

    @override
    def _distance_to_similarity(self, distance: float) -> float:  # pragma: no cover
        return 1.0 / (1.0 + max(distance, 0.0))


HYBRID_KWARGS: dict[str, Any] = dict(
    search_text="auth",
    permalink=None,
    permalink_match=None,
    title=None,
    note_types=None,
    after_date=None,
    search_item_types=None,
    categories=None,
    metadata_filters=None,
    limit=10,
    offset=0,
)


# ---------------------------------------------------------------------------
# Hybrid: fts_matched derivation from the FTS leg
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_hybrid_dual_source_result_is_fts_matched() -> None:
    """A result present in both FTS and vector legs has fts_matched=True."""
    repo = _HybridRepo()

    fts_results = [_row(id=1, score=5.0, content_snippet="auth login")]
    vector_results = [_row(id=1, score=0.9, content_snippet="auth login")]

    with (
        patch.object(repo, "search", new_callable=AsyncMock, return_value=fts_results),
        patch.object(
            repo, "_search_vector_only", new_callable=AsyncMock, return_value=vector_results
        ),
    ):
        results = await repo._search_hybrid(**HYBRID_KWARGS)

    assert len(results) == 1
    assert results[0].fts_matched is True


@pytest.mark.asyncio
async def test_hybrid_fts_only_result_is_fts_matched() -> None:
    """A result present only in the FTS leg has fts_matched=True."""
    repo = _HybridRepo()

    fts_results = [_row(id=1, score=5.0, content_snippet="auth login")]
    vector_results: list[SearchIndexRow] = []

    with (
        patch.object(repo, "search", new_callable=AsyncMock, return_value=fts_results),
        patch.object(
            repo, "_search_vector_only", new_callable=AsyncMock, return_value=vector_results
        ),
    ):
        results = await repo._search_hybrid(**HYBRID_KWARGS)

    assert len(results) == 1
    assert results[0].fts_matched is True


@pytest.mark.asyncio
async def test_hybrid_vector_only_result_is_not_fts_matched() -> None:
    """A semantic neighbor absent from the FTS leg has fts_matched=False."""
    repo = _HybridRepo()

    # No FTS hits; the only result comes from the vector leg.
    fts_results: list[SearchIndexRow] = []
    vector_results = [_row(id=1, score=0.9, matched_chunk_text="semantically nearby")]

    with (
        patch.object(repo, "search", new_callable=AsyncMock, return_value=fts_results),
        patch.object(
            repo, "_search_vector_only", new_callable=AsyncMock, return_value=vector_results
        ),
    ):
        results = await repo._search_hybrid(**HYBRID_KWARGS)

    assert len(results) == 1
    assert results[0].fts_matched is False


@pytest.mark.asyncio
async def test_hybrid_mixed_results_flag_each_row_independently() -> None:
    """Dual-source and vector-only rows in one result set get independent flags."""
    repo = _HybridRepo()

    fts_results = [_row(id=1, score=5.0, content_snippet="auth login")]
    vector_results = [
        _row(id=1, score=0.9, content_snippet="auth login"),
        _row(id=2, score=0.8, matched_chunk_text="semantic neighbor only"),
    ]

    with (
        patch.object(repo, "search", new_callable=AsyncMock, return_value=fts_results),
        patch.object(
            repo, "_search_vector_only", new_callable=AsyncMock, return_value=vector_results
        ),
    ):
        results = await repo._search_hybrid(**HYBRID_KWARGS)

    by_id = {r.id: r.fts_matched for r in results}
    assert by_id == {1: True, 2: False}


@pytest.mark.asyncio
async def test_hybrid_zero_score_fts_result_is_not_fts_matched() -> None:
    """An FTS row whose normalized score is gated to zero reads as not matched.

    The fusion gate zeroes sub-threshold FTS scores; fts_matched follows the
    surviving positive normalized score, so a gated-to-zero FTS row is False.
    """
    repo = _HybridRepo()

    # score 0.0 -> normalized 0.0 (below FTS_GATE_THRESHOLD) -> not matched.
    fts_results = [_row(id=1, score=0.0)]
    vector_results: list[SearchIndexRow] = []

    with (
        patch.object(repo, "search", new_callable=AsyncMock, return_value=fts_results),
        patch.object(
            repo, "_search_vector_only", new_callable=AsyncMock, return_value=vector_results
        ),
    ):
        results = await repo._search_hybrid(**HYBRID_KWARGS)

    assert len(results) == 1
    assert results[0].fts_matched is False


# ---------------------------------------------------------------------------
# Pure FTS path: real SQLite backend
# ---------------------------------------------------------------------------


def _enable_semantic(repo: SQLiteSearchRepository) -> None:
    try:
        import sqlite_vec  # noqa: F401
    except ImportError:  # pragma: no cover
        pytest.skip("sqlite-vec dependency is required for vector search tests.")
    repo._semantic_enabled = True
    repo._embedding_provider = _VectorStub()
    repo._vector_dimensions = _VectorStub.dimensions
    repo._vector_tables_initialized = False
    repo._semantic_min_similarity = 0.0


class _VectorStub:
    """Deterministic embeddings: 'auth' docs align with the query axis."""

    model_name = "stub"
    dimensions = 4

    @staticmethod
    def _vectorize(text: str) -> list[float]:
        return [1.0, 0.0, 0.0, 0.0] if "auth" in text.lower() else [0.0, 0.0, 0.0, 1.0]

    async def embed_query(self, text: str) -> list[float]:
        return self._vectorize(text)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vectorize(t) for t in texts]

    def runtime_log_attrs(self) -> dict[str, Any]:
        return {}


def _entity_row(*, repo: SQLiteSearchRepository, row_id: int, content: str) -> SearchIndexRow:
    return SearchIndexRow(
        project_id=repo.project_id,
        id=row_id,
        type=SearchItemType.ENTITY.value,
        title=f"Entity {row_id}",
        permalink=f"specs/entity-{row_id}",
        file_path=f"specs/entity-{row_id}.md",
        metadata={"note_type": "spec"},
        entity_id=row_id,
        content_stems=content,
        content_snippet=content,
        created_at=_NOW,
        updated_at=_NOW,
    )


@pytest.mark.asyncio
async def test_pure_fts_search_marks_all_results_matched(search_repository) -> None:
    """Pure FTS retrieval (search_type text) marks every result fts_matched=True."""
    if not isinstance(search_repository, SQLiteSearchRepository):
        pytest.skip("Backend-specific fts_matched tagging verified on SQLite here.")

    await search_repository.init_search_index()
    await search_repository.index_item(
        _entity_row(repo=search_repository, row_id=501, content="auth login session token")
    )

    results = await search_repository.search(search_text="auth")

    assert len(results) == 1
    assert all(r.fts_matched is True for r in results)


@pytest.mark.asyncio
async def test_title_search_marks_results_matched(search_repository) -> None:
    """Title retrieval is lexical, so every result is fts_matched=True."""
    if not isinstance(search_repository, SQLiteSearchRepository):
        pytest.skip("Backend-specific fts_matched tagging verified on SQLite here.")

    await search_repository.init_search_index()
    await search_repository.index_item(
        _entity_row(repo=search_repository, row_id=502, content="auth login session token")
    )

    results = await search_repository.search(title="Entity 502")

    assert len(results) == 1
    assert all(r.fts_matched is True for r in results)


@pytest.mark.asyncio
async def test_pure_vector_search_marks_all_results_not_matched(search_repository) -> None:
    """Pure vector retrieval marks every result fts_matched=False."""
    if not isinstance(search_repository, SQLiteSearchRepository):
        pytest.skip("sqlite-vec repository behavior is local SQLite-only.")

    _enable_semantic(search_repository)
    await search_repository.init_search_index()
    await search_repository.bulk_index_items(
        [
            _entity_row(repo=search_repository, row_id=601, content="auth login session token"),
            _entity_row(repo=search_repository, row_id=602, content="auth login session deep dive"),
        ]
    )
    await search_repository.sync_entity_vectors(601)
    await search_repository.sync_entity_vectors(602)

    results = await search_repository.search(
        search_text="auth",
        retrieval_mode=SearchRetrievalMode.VECTOR,
        limit=5,
    )

    assert len(results) >= 1
    assert all(r.fts_matched is False for r in results)
