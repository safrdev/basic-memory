"""Integration test: fts_matched flag passes through the MCP JSON payload.

Covers spec requirement D5 / "fts_matched is always populated in the agent
payload": the MCP ``search_notes`` tool serializes with ``exclude_none=True``,
so an unset field would silently vanish. This test asserts every result object
in the JSON payload carries a real boolean ``fts_matched`` — never absent, never
null — and that an FTS (lexical) search marks every hit ``True``.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastmcp import Client


def _json_content(tool_result) -> Any:
    """Parse a FastMCP tool result content block into JSON."""
    assert len(tool_result.content) == 1
    assert tool_result.content[0].type == "text"
    return json.loads(tool_result.content[0].text)  # pyright: ignore [reportAttributeAccessIssue]


@pytest.mark.asyncio
async def test_search_notes_json_always_contains_fts_matched(mcp_server, app, test_project):
    """Every result in the JSON payload exposes a boolean fts_matched (D5)."""
    async with Client(mcp_server) as client:
        await client.call_tool(
            "write_note",
            {
                "project": test_project.name,
                "title": "FtsMatched Integration Note",
                "directory": "fts-matched-int",
                "content": "# FtsMatched Integration Note\n\nUniqueTokenLexical yes",
            },
        )

        result = await client.call_tool(
            "search_notes",
            {
                "project": test_project.name,
                "query": "UniqueTokenLexical",
                "output_format": "json",
            },
        )

        payload = _json_content(result)
        assert isinstance(payload, dict)
        results = payload["results"]
        assert isinstance(results, list)
        assert len(results) >= 1, "expected at least one search hit"

        for item in results:
            # The key must be present (exclude_none=True would drop a None) ...
            assert "fts_matched" in item, f"fts_missing on result: {item}"
            # ... and it must be a real boolean, not null.
            assert isinstance(item["fts_matched"], bool), f"non-bool fts_matched: {item}"

        # A lexical (FTS) query that matches the token marks every hit matched.
        assert all(item["fts_matched"] is True for item in results)
