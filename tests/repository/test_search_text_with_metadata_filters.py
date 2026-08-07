"""Regression coverage for combined text + metadata filtering."""

from datetime import datetime, timezone
from typing import Any

import pytest

from basic_memory import db
from basic_memory.models.knowledge import Entity, Observation
from basic_memory.repository.search_index_row import SearchIndexRow
from basic_memory.schemas.search import SearchItemType


async def _index_entity(search_repository, session_maker, title: str, status: str) -> Entity:
    slug = "-".join(title.lower().split())
    now = datetime.now(timezone.utc)
    file_path = f"notes/{slug}.md"
    permalink = f"notes/{slug}"

    async with db.scoped_session(session_maker) as session:
        entity = Entity(
            project_id=search_repository.project_id,
            title=title,
            note_type="note",
            permalink=permalink,
            file_path=file_path,
            content_type="text/markdown",
            entity_metadata={"status": status},
            created_at=now,
            updated_at=now,
        )
        session.add(entity)
        await session.flush()

    await search_repository.index_item(
        SearchIndexRow(
            project_id=search_repository.project_id,
            id=entity.id,
            type=SearchItemType.ENTITY.value,
            title=entity.title,
            content_stems="CLI metadata filter regression",
            content_snippet="CLI metadata filter regression",
            permalink=entity.permalink,
            file_path=entity.file_path,
            entity_id=entity.id,
            metadata={"note_type": entity.note_type},
            created_at=entity.created_at,
            updated_at=entity.updated_at,
        )
    )

    return entity


@pytest.mark.asyncio
async def test_search_text_and_metadata_filters_work_together(search_repository, session_maker):
    """Combined text + metadata filters should work without MATCH context errors."""
    active = await _index_entity(search_repository, session_maker, "CLI Active Result", "active")
    await _index_entity(search_repository, session_maker, "CLI Inactive Result", "inactive")

    results = await search_repository.search(
        search_text="CLI",
        metadata_filters={"status": "active"},
    )

    assert {row.id for row in results} == {active.id}


async def _index_tagged_note(
    search_repository,
    session_maker,
    title: str,
    *,
    frontmatter_tags: list[str] | None = None,
    observation_tags: list[str] | None = None,
) -> Entity:
    """Index a note with optional frontmatter tags and an optional tagged observation.

    The note body carries no tag words so a tag-only filter cannot match on text —
    any hit must come from the structured tag filter (entity or observation level).
    """
    slug = "-".join(title.lower().split())
    now = datetime.now(timezone.utc)
    entity_metadata: dict[str, Any] = {"status": "active"}
    if frontmatter_tags is not None:
        entity_metadata["tags"] = frontmatter_tags

    async with db.scoped_session(session_maker) as session:
        entity = Entity(
            project_id=search_repository.project_id,
            title=title,
            note_type="note",
            permalink=f"notes/{slug}",
            file_path=f"notes/{slug}.md",
            content_type="text/markdown",
            entity_metadata=entity_metadata,
            created_at=now,
            updated_at=now,
        )
        session.add(entity)
        await session.flush()
        if observation_tags:
            session.add(
                Observation(
                    project_id=search_repository.project_id,
                    entity_id=entity.id,
                    content=f"Observation for {title}",
                    category="note",
                    tags=observation_tags,
                )
            )
            await session.flush()

    await search_repository.index_item(
        SearchIndexRow(
            project_id=search_repository.project_id,
            id=entity.id,
            type=SearchItemType.ENTITY.value,
            title=entity.title,
            content_stems=title,
            content_snippet=title,
            permalink=entity.permalink,
            file_path=entity.file_path,
            entity_id=entity.id,
            metadata={"note_type": entity.note_type},
            created_at=entity.created_at,
            updated_at=entity.updated_at,
        )
    )
    return entity


@pytest.mark.asyncio
async def test_tag_filter_matches_inline_observation_tag(search_repository, session_maker):
    """`--tag` spans observation tags: a tag living only on an observation is found.

    This entity has no frontmatter `tags:` (entity.tags_json is NULL), so the only
    way `--tag slippage` can match is via the observation.tags OR clause.
    """
    tagged = await _index_tagged_note(
        search_repository, session_maker, "Slippage Model", observation_tags=["slippage"]
    )

    results = await search_repository.search(metadata_filters={"tags": ["slippage"]})

    assert {row.id for row in results} == {tagged.id}


@pytest.mark.asyncio
async def test_tag_filter_still_matches_frontmatter_only_tag(search_repository, session_maker):
    """Regression: a tag present only in frontmatter (no observation tags) still matches."""
    tagged = await _index_tagged_note(
        search_repository, session_maker, "Python Guide", frontmatter_tags=["python"]
    )

    results = await search_repository.search(metadata_filters={"tags": ["python"]})

    assert {row.id for row in results} == {tagged.id}


@pytest.mark.asyncio
async def test_tag_filter_absent_at_both_levels_not_matched(search_repository, session_maker):
    """A tag present at neither frontmatter nor observation is not matched."""
    await _index_tagged_note(
        search_repository,
        session_maker,
        "Unrelated Note",
        frontmatter_tags=["other"],
        observation_tags=["also-other"],
    )

    results = await search_repository.search(metadata_filters={"tags": ["missing"]})

    assert results == []
