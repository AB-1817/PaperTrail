from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import HTTPException

from app.papers import repository, service
from app.providers.base import ProviderError

DOI = "10.1234/live-example"


def stored_row(paper_id: uuid.UUID) -> dict[str, Any]:
    return {
        "id": paper_id,
        "doi": DOI,
        "title": "Live Paper",
        "authors": [{"name": "Live Author", "position": 1}],
        "topics": ["Testing"],
        "source_providers": ["openalex"],
    }


def empty_library(monkeypatch: pytest.MonkeyPatch, paper_id: uuid.UUID) -> None:
    async def by_doi(db: object, doi: str) -> None:
        return None

    async def by_id(db: object, requested: uuid.UUID) -> dict[str, Any] | None:
        return stored_row(paper_id) if requested == paper_id else None

    monkeypatch.setattr(repository, "get_paper_by_doi", by_doi)
    monkeypatch.setattr(repository, "get_paper_by_id", by_id)


async def test_unknown_doi_is_stored_then_returned_with_its_database_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper_id = uuid.uuid4()
    empty_library(monkeypatch, paper_id)

    async def fetch(db: object, identifier: str) -> str:
        assert identifier == DOI
        return str(paper_id)

    monkeypatch.setattr(service, "fetch_and_store_by_id", fetch)

    result = await service.get_paper(object(), DOI)  # type: ignore[arg-type]

    assert result.id == str(paper_id)
    assert result.title == "Live Paper"


@pytest.mark.parametrize(
    ("failure", "expected_status"),
    [(OSError("database down"), 503), (ProviderError("openalex", "HTTP 500"), 502)],
)
async def test_failures_are_reported_and_no_id_is_invented(
    monkeypatch: pytest.MonkeyPatch, failure: Exception, expected_status: int
) -> None:
    empty_library(monkeypatch, uuid.uuid4())

    async def fetch(db: object, identifier: str) -> str:
        raise failure

    monkeypatch.setattr(service, "fetch_and_store_by_id", fetch)

    with pytest.raises(HTTPException) as caught:
        await service.get_paper(object(), DOI)  # type: ignore[arg-type]

    assert caught.value.status_code == expected_status


async def test_unknown_uuid_is_not_found_without_calling_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_library(monkeypatch, uuid.uuid4())

    async def fetch(db: object, identifier: str) -> str:
        raise AssertionError("a UUID cannot be fetched from a provider")

    monkeypatch.setattr(service, "fetch_and_store_by_id", fetch)

    with pytest.raises(HTTPException) as caught:
        await service.get_paper(object(), str(uuid.uuid4()))  # type: ignore[arg-type]

    assert caught.value.status_code == 404
