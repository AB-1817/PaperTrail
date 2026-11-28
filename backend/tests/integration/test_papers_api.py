from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.persist import persist_batch
from tests.integration.factories import paper
from tests.integration.search_support import Sessions
from tests.integration.users import api_client


@pytest.mark.parametrize("by", ["id", "doi"])
async def test_references_are_listed_by_id_or_doi(
    db: AsyncSession, sessions: Sessions, by: str
) -> None:
    outcome = await persist_batch(db, [paper("W1", doi="10.1/main", reference_dois=["10.1/a"])])
    key = outcome.stored[0][1].paper_id if by == "id" else "10.1/main"
    async with api_client(sessions) as (client, _):
        response = await client.get(f"/api/v1/papers/{key}/references")

    assert response.status_code == 200
    assert [r["doi_fallback"] for r in response.json()["data"]] == ["10.1/a"]


@pytest.mark.parametrize("key", [str(uuid.uuid4()), "10.1-unknown"])
async def test_references_of_an_unknown_paper_are_404_not_an_empty_list(
    sessions: Sessions, key: str
) -> None:
    async with api_client(sessions) as (client, _):
        response = await client.get(f"/api/v1/papers/{key}/references")

    assert response.status_code == 404
