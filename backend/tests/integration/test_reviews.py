"""Literature reviews: ownership, limits, grounded sections, matrix and export."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.persist import persist_batch
from app.outbox.worker import Indexer
from app.rag.llm_provider import LLMResponse, Message
from app.rag.orchestrator import RagServices
from app.rag.router import get_rag_services
from app.reviews.matrix_builder import NOT_AVAILABLE
from app.reviews.synthesis_generator import SECTION_TYPES
from app.search.index import VectorIndex
from tests.integration.factories import count, paper
from tests.integration.search_support import Sessions, StubModelProvider, build_index
from tests.integration.test_rag import add_chunk
from tests.integration.users import api_client, make_user

METHOD = "We train a message passing network on molecular graphs with early stopping."


class SectionLLM:
    """One supported claim per passage shown, then one claim without a citation."""

    provider_name = "stub"
    model_id = "stub-llm"

    def __init__(self) -> None:
        self.context = ""

    async def complete(
        self, messages: list[Message], max_tokens: int = 2000, temperature: float = 0.0
    ) -> LLMResponse:
        self.context = messages[-1].content
        blocks = re.findall(
            r"\[CITATION:([^\]]+)\][^\n]*\n(.*?)\n\[/CITATION\]", self.context, re.S
        )
        lines = [
            f'{body.rstrip(".")} [CITATION:{key} | "{" ".join(body.split()[:8])}"].'
            for key, body in blocks
        ]
        lines.append("These works will transform the entire field.")
        return LLMResponse("\n".join(lines), self.model_id, 10, 10, "stop")


@pytest_asyncio.fixture
async def studio(
    db: AsyncSession, sessions: Sessions, index: VectorIndex, indexer: Indexer
) -> AsyncGenerator[dict[str, Any], None]:
    owner, other = await make_user(db), await make_user(db)
    outcome = await persist_batch(
        db,
        [
            paper(f"W{n}", title=f"Study {n}", abstract=f"Abstract {n} about molecule models.")
            for n in range(1, 23)
        ],
    )
    papers = [result.paper_id for _, result in outcome.stored]
    chunk = await add_chunk(db, papers[0], METHOD, "arxiv_oa", None)
    await db.execute(
        text("UPDATE document_chunks SET section = 'Methods' WHERE id = :id"), {"id": chunk}
    )
    await db.commit()
    await build_index(indexer)
    llm = SectionLLM()
    services = RagServices(index, StubModelProvider(index.settings), lambda: llm)
    async with api_client(sessions, {get_rag_services: lambda: services}) as (client, sign_in):
        sign_in(owner)
        created = await client.post("/api/v1/reviews", json={"title": "Molecules"})
        yield {
            "client": client,
            "sign_in": sign_in,
            "owner": owner,
            "other": other,
            "papers": papers,
            "chunk": chunk,
            "llm": llm,
            "url": f"/api/v1/reviews/{created.json()['id']}",
        }


async def add(studio: dict[str, Any], *numbers: int) -> list[int]:
    codes = []
    for n in numbers:
        response = await studio["client"].post(
            f"{studio['url']}/papers", json={"paper_id": studio["papers"][n]}
        )
        codes.append(response.status_code)
    return codes


async def test_a_section_needs_at_least_two_papers(studio: dict[str, Any]) -> None:
    await add(studio, 0)

    response = await studio["client"].post(f"{studio['url']}/sections/overview/generate")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PAPER_COUNT"


async def test_a_review_holds_at_most_twenty_papers(studio: dict[str, Any]) -> None:
    codes = await add(studio, *range(21))

    assert codes == [200] * 20 + [422]
    # Adding one that is already there is not a new paper.
    assert await add(studio, 0) == [200]


async def test_every_paper_is_represented_and_claims_are_checked(
    db: AsyncSession, studio: dict[str, Any]
) -> None:
    await add(studio, 0, 1, 2)

    response = await studio["client"].post(f"{studio['url']}/sections/methodologies/generate")

    data = response.json()["data"]
    assert response.status_code == 200
    # One paper has full text; the other two contribute their abstracts.
    assert data["is_abstract_only"] is False
    assert data["generation_info"]["papers_with_full_text"] == 1
    assert data["generation_info"]["papers_without_evidence"] == []
    assert METHOD in studio["llm"].context and "Abstract 2" in studio["llm"].context
    assert [c["grounded"] for c in data["claims"]] == [True, True, True, False]
    assert data["grounded_claim_fraction"] == 0.75
    assert await count(db, "evidence_citations") == 4


async def test_all_nine_section_types_generate_for_three_papers(
    db: AsyncSession, studio: dict[str, Any]
) -> None:
    client, url = studio["client"], studio["url"]
    await add(studio, 0, 1, 2)

    responses = [
        await client.post(f"{url}/sections/{section}/generate") for section in SECTION_TYPES
    ]
    stored = (await client.get(f"{url}/sections")).json()["data"]

    assert len(SECTION_TYPES) == 9
    assert [r.status_code for r in responses] == [200] * 9
    assert [s["section_type"] for s in stored] == SECTION_TYPES
    # One stored evidence record for every claim, cited or not.
    claims = sum(len(r.json()["data"]["claims"]) for r in responses)
    assert claims == await count(db, "evidence_citations") > 0


async def test_abstract_only_is_recalculated_on_every_generation(
    db: AsyncSession, studio: dict[str, Any]
) -> None:
    client, url = studio["client"], studio["url"]
    await add(studio, 1, 2)
    first = (await client.post(f"{url}/sections/overview/generate")).json()["data"]
    await add(studio, 0)

    second = (await client.post(f"{url}/sections/overview/generate")).json()["data"]

    assert (first["is_abstract_only"], second["is_abstract_only"]) == (True, False)
    assert first["id"] == second["id"]
    stored = await db.execute(text("SELECT is_abstract_only FROM synthesis_sections"))
    assert stored.scalars().all() == [False]
    # The earlier generation's evidence is replaced.
    assert await count(db, "evidence_citations") == len(second["claims"])


async def test_sections_return_claims_with_their_source_passages(
    studio: dict[str, Any],
) -> None:
    await add(studio, 0, 1)
    await studio["client"].post(f"{studio['url']}/sections/methodologies/generate")

    response = await studio["client"].get(f"{studio['url']}/sections")

    section = response.json()["data"][0]
    assert [c["grounded"] for c in section["claims"]] == [True, True, False]
    by_source = {
        c["citations"][0]["evidence_source"]: c["citations"][0]
        for c in section["claims"]
        if c["citations"]
    }
    full = by_source["full_text"]
    assert full["evidence_text"] == METHOD and full["page_number"] == 4
    assert full["chunk_id"] == studio["chunk"] and full["structural_valid"]
    assert by_source["abstract"]["evidence_text"].startswith("Abstract 2")
    assert section["claims"][-1]["citations"] == []


async def test_the_matrix_copies_from_sections_or_says_not_available(
    studio: dict[str, Any],
) -> None:
    await add(studio, 0, 1)

    rows = (await studio["client"].get(f"{studio['url']}/matrix")).json()["data"]

    full = next(r for r in rows if r["paper_id"] == studio["papers"][0])
    assert full["methodology"]["value"] == METHOD
    assert full["methodology"]["source"] == {
        "kind": "full_text",
        "chunk_id": studio["chunk"],
        "section": "Methods",
        "page_number": 4,
    }
    abstract_only = next(r for r in rows if r["paper_id"] == studio["papers"][1])
    assert abstract_only["research_problem"]["source"]["kind"] == "abstract"
    for name in ("methodology", "dataset", "key_findings", "limitations"):
        assert abstract_only[name] == {"value": NOT_AVAILABLE, "source": None}


async def test_export_numbers_verified_citations_and_marks_the_rest(
    studio: dict[str, Any],
) -> None:
    await add(studio, 0, 1)
    await studio["client"].post(f"{studio['url']}/sections/methodologies/generate")

    response = await studio["client"].get(f"{studio['url']}/export")

    markdown = response.text
    assert response.headers["content-type"].startswith("text/markdown")
    assert "[1]" in markdown and "## References" in markdown and ", p. 4." in markdown
    assert "These works will transform the entire field. **[unverified]**" in markdown
    assert "[CITATION:" not in markdown and NOT_AVAILABLE in markdown


async def test_another_user_gets_403_on_every_route(studio: dict[str, Any]) -> None:
    client, url = studio["client"], studio["url"]
    await add(studio, 0, 1)
    studio["sign_in"](studio["other"])

    responses = [
        await client.get(url),
        await client.get(f"{url}/papers"),
        await client.post(f"{url}/papers", json={"paper_id": studio["papers"][3]}),
        await client.delete(f"{url}/papers/{studio['papers'][0]}"),
        await client.post(f"{url}/sections/overview/generate"),
        await client.get(f"{url}/sections"),
        await client.get(f"{url}/matrix"),
        await client.get(f"{url}/export"),
    ]
    missing = await client.get(f"/api/v1/reviews/{uuid.uuid4()}")

    assert [r.status_code for r in responses] == [403] * 8
    assert missing.status_code == 404
    assert (await client.get("/api/v1/reviews")).json()["data"] == []
