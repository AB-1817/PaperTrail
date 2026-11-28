"""Document processing and access control on a real database.

The network is replaced: PDF downloads, storage and GROBID are served by test handlers.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Callable
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.documents import router as documents_router
from app.documents.grobid_parser import GROBIDParser
from app.documents.pipeline import PipelineServices, process_document
from app.documents.router import get_resolver, get_unpaywall
from app.ingestion.persist import persist_batch
from app.providers.unpaywall import UnpaywallAdapter
from app.storage.supabase_storage_client import SupabaseStorageClient
from tests.integration.factories import count, paper
from tests.integration.pdf_factory import sample_pdf
from tests.integration.search_support import Sessions
from tests.integration.users import api_client, make_user

ARXIV_URL = "https://arxiv.org/pdf/2401.00001"


async def resolver(hostname: str) -> list[str]:
    return ["93.184.216.34"]


class Network:
    """What the pipeline talks to. Downloads replay `responses`, then the sample PDF."""

    def __init__(self) -> None:
        self.pdf = sample_pdf()
        self.responses: list[httpx.Response] = []
        self.downloads = 0
        self.uploads: list[httpx.Request] = []
        self.storage_status = 200
        self.grobid: httpx.Response = httpx.Response(503)

    def services(self) -> PipelineServices:
        def download(request: httpx.Request) -> httpx.Response:
            self.downloads += 1
            if self.responses:
                return self.responses.pop(0)
            return httpx.Response(
                200, content=self.pdf, headers={"content-type": "application/pdf"}
            )

        def storage(request: httpx.Request) -> httpx.Response:
            self.uploads.append(request)
            return httpx.Response(self.storage_status, json={})

        return PipelineServices(
            storage=SupabaseStorageClient(httpx.MockTransport(storage)),
            grobid=GROBIDParser("http://grobid.test", httpx.MockTransport(lambda r: self.grobid)),
            resolver=resolver,
            transport=httpx.MockTransport(download),
            retry_delays=(0, 0, 0),
        )


@pytest.fixture
def network() -> Network:
    return Network()


async def add_paper(db: AsyncSession, arxiv_id: str = "2401.00001") -> str:
    outcome = await persist_batch(
        db, [paper(arxiv_id, "arxiv", title=f"Paper {arxiv_id}", reference_ids=[])]
    )
    return outcome.stored[0][1].paper_id


async def add_document(
    db: AsyncSession,
    paper_id: str,
    user_id: uuid.UUID,
    access_type: str = "arxiv_oa",
    url: str = ARXIV_URL,
) -> uuid.UUID:
    document_id = uuid.uuid4()
    await db.execute(
        text(
            "INSERT INTO documents (id, paper_id, source_url, access_type, user_id) "
            "VALUES (:id, :paper, :url, :type, :user)"
        ),
        {
            "id": str(document_id),
            "paper": paper_id,
            "url": url,
            "type": access_type,
            "user": str(user_id),
        },
    )
    await db.commit()
    return document_id


async def document_row(db: AsyncSession, document_id: uuid.UUID) -> Any:
    row = await db.execute(text("SELECT * FROM documents WHERE id = :id"), {"id": str(document_id)})
    result = row.mappings().one()
    await db.commit()
    return result


async def test_a_document_is_stored_parsed_chunked_and_queued(
    db: AsyncSession, sessions: Sessions, network: Network
) -> None:
    user = await make_user(db)
    paper_id = await add_paper(db)
    document_id = await add_document(db, paper_id, user.user_id)

    await process_document(document_id, network.services(), sessions)

    row = await document_row(db, document_id)
    assert (row["parse_status"], row["parser_used"], row["page_count"]) == ("complete", "pypdf", 2)
    sha = row["file_checksum"]
    assert row["storage_path"] == f"research-pdfs/papers/{paper_id}/{sha}.pdf"
    upload = network.uploads[0]
    assert upload.url.path == f"/storage/v1/object/research-pdfs/papers/{paper_id}/{sha}.pdf"
    assert upload.headers["apikey"] and upload.content == network.pdf
    chunks = (
        await db.execute(
            text("SELECT page_number, char_offset, text FROM document_chunks ORDER BY chunk_index")
        )
    ).all()
    assert [c.page_number for c in chunks] == [1, 2]
    assert chunks[1].char_offset > 0 and "alpha page 2" in chunks[1].text
    queued = await db.execute(
        text("SELECT count(*) FROM qdrant_indexing_queue WHERE entity_type = 'chunk'")
    )
    assert queued.scalar_one() == 2


async def test_grobid_output_is_used_and_recorded_when_available(
    db: AsyncSession, sessions: Sessions, network: Network
) -> None:
    sentence = " ".join(["Measured results are reported here."] * 12)
    network.grobid = httpx.Response(
        200,
        text=(
            '<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body><div><head>Findings</head>'
            f'<p><s coords="2,1,1,1,1">{sentence}</s></p></div></body></text></TEI>'
        ),
    )
    user = await make_user(db)
    document_id = await add_document(db, await add_paper(db), user.user_id)

    await process_document(document_id, network.services(), sessions)

    assert (await document_row(db, document_id))["parser_used"] == "grobid"
    chunk = (await db.execute(text("SELECT section, page_number FROM document_chunks"))).one()
    assert tuple(chunk) == ("Findings", 2)


async def test_transient_failures_are_retried(
    db: AsyncSession, sessions: Sessions, network: Network
) -> None:
    network.responses = [httpx.Response(503), httpx.Response(503)]
    user = await make_user(db)
    document_id = await add_document(db, await add_paper(db), user.user_id)

    await process_document(document_id, network.services(), sessions)

    assert network.downloads == 3
    assert (await document_row(db, document_id))["parse_status"] == "complete"


@pytest.mark.parametrize(
    ("response", "downloads", "message"),
    [
        (httpx.Response(404), 1, "HTTP 404"),
        (httpx.Response(503), 4, "HTTP 503"),
        (httpx.Response(302, headers={"location": "https://127.0.0.1/x"}), 1, "private"),
    ],
)
async def test_a_failure_is_recorded_with_its_reason(
    db: AsyncSession,
    sessions: Sessions,
    network: Network,
    response: httpx.Response,
    downloads: int,
    message: str,
) -> None:
    network.responses = [response] * 4
    user = await make_user(db)
    document_id = await add_document(db, await add_paper(db), user.user_id)

    await process_document(document_id, network.services(), sessions)

    row = await document_row(db, document_id)
    assert network.downloads == downloads
    assert row["parse_status"] == "failed" and message in row["error_message"]
    assert row["file_checksum"] is None


async def test_a_storage_failure_fails_the_document(
    db: AsyncSession, sessions: Sessions, network: Network
) -> None:
    network.storage_status = 403
    user = await make_user(db)
    document_id = await add_document(db, await add_paper(db), user.user_id)

    await process_document(document_id, network.services(), sessions)

    row = await document_row(db, document_id)
    assert row["parse_status"] == "failed" and "storage" in row["error_message"]
    assert await count(db, "document_chunks") == 0


async def test_the_same_open_access_file_is_processed_once(
    db: AsyncSession, sessions: Sessions, network: Network
) -> None:
    first_user, second_user = await make_user(db), await make_user(db)
    paper_id = await add_paper(db)
    first = await add_document(db, paper_id, first_user.user_id)
    second = await add_document(db, paper_id, second_user.user_id)

    await process_document(first, network.services(), sessions)
    await process_document(second, network.services(), sessions)

    row = await document_row(db, second)
    assert row["parse_status"] == "complete" and row["duplicate_of"] == first
    assert await count(db, "document_chunks") == 2
    assert len(network.uploads) == 1


async def test_another_users_private_copy_is_not_revealed(
    db: AsyncSession, sessions: Sessions, network: Network
) -> None:
    owner, other = await make_user(db), await make_user(db)
    paper_id = await add_paper(db)
    private = await add_document(db, paper_id, owner.user_id, "user_upload")
    again = await add_document(db, paper_id, other.user_id, "user_upload")

    await process_document(private, network.services(), sessions)
    await process_document(again, network.services(), sessions)

    row = await document_row(db, again)
    assert row["parse_status"] == "complete" and row["duplicate_of"] is None
    assert row["storage_path"].startswith("user-documents/")
    assert await count(db, "document_chunks") == 4


@pytest_asyncio.fixture
async def api(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[tuple[AsyncClient, Callable[..., None], list[uuid.UUID]], None]:
    processed: list[uuid.UUID] = []

    async def record(document_id: uuid.UUID) -> None:
        processed.append(document_id)

    class NoUnpaywall(UnpaywallAdapter):
        @staticmethod
        def configured() -> bool:
            return False

    monkeypatch.setattr(documents_router, "process_document", record)
    overrides = {get_resolver: lambda: resolver, get_unpaywall: lambda: NoUnpaywall()}
    async with api_client(sessions, overrides) as (client, sign_in):
        yield client, sign_in, processed


@pytest.mark.parametrize(
    ("url", "access_type", "status", "code"),
    [
        ("https://evil.example.com/a.pdf", "arxiv_oa", 400, "PDF_URL_REJECTED"),
        ("http://arxiv.org/pdf/2401.00001", "arxiv_oa", 400, "PDF_URL_REJECTED"),
        ("https://arxiv.org/pdf/2999.99999", "arxiv_oa", 400, "ACCESS_TYPE_MISMATCH"),
        ("https://europepmc.org/a.pdf", "arxiv_oa", 400, "ACCESS_TYPE_MISMATCH"),
        ("https://publisher.example.org/a.pdf", "unpaywall_oa", 400, "ACCESS_TYPE_MISMATCH"),
    ],
)
async def test_unacceptable_submissions_are_rejected(
    db: AsyncSession, api: Any, url: str, access_type: str, status: int, code: str
) -> None:
    client, sign_in, processed = api
    sign_in(await make_user(db))
    paper_id = await add_paper(db)

    response = await client.post(
        "/api/v1/documents/ingest",
        json={"paper_id": paper_id, "source_url": url, "access_type": access_type},
    )

    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert processed == [] and await count(db, "documents") == 0


async def test_submission_requires_an_existing_paper(db: AsyncSession, api: Any) -> None:
    client, sign_in, _ = api
    sign_in(await make_user(db))

    response = await client.post(
        "/api/v1/documents/ingest",
        json={"paper_id": str(uuid.uuid4()), "source_url": ARXIV_URL, "access_type": "arxiv_oa"},
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    ("url", "access_type"),
    [(ARXIV_URL + "v2.pdf", "arxiv_oa"), ("https://publisher.example.org/a.pdf", "unpaywall_oa")],
)
async def test_an_accepted_submission_records_owner_and_justification(
    db: AsyncSession, api: Any, url: str, access_type: str
) -> None:
    client, sign_in, processed = api
    user = await make_user(db)
    sign_in(user)
    paper_id = await add_paper(db)
    await db.execute(
        text(
            "INSERT INTO paper_sources (paper_id, provider, provider_id, raw_metadata) "
            "VALUES (:id, 'unpaywall', '10.1/x', "
            '\'{"is_oa": true, "pdf_url": "https://publisher.example.org/a.pdf"}\')'
        ),
        {"id": paper_id},
    )
    await db.commit()

    response = await client.post(
        "/api/v1/documents/ingest",
        json={"paper_id": paper_id, "source_url": url, "access_type": access_type},
    )

    assert response.status_code == 202
    document_id = uuid.UUID(response.json()["data"]["document_id"])
    assert processed == [document_id]
    row = await document_row(db, document_id)
    assert row["user_id"] == user.user_id and row["access_justification"]


@pytest.mark.parametrize(("access_type", "other_status"), [("user_upload", 403), ("arxiv_oa", 200)])
async def test_private_documents_are_readable_only_by_their_owner(
    db: AsyncSession,
    sessions: Sessions,
    network: Network,
    api: Any,
    access_type: str,
    other_status: int,
) -> None:
    client, sign_in, _ = api
    owner, other = await make_user(db), await make_user(db)
    paper_id = await add_paper(db)
    document_id = await add_document(db, paper_id, owner.user_id, access_type)
    await process_document(document_id, network.services(), sessions)

    for user, expected in ((owner, 200), (other, other_status)):
        sign_in(user)
        status = await client.get(f"/api/v1/documents/status/{document_id}")
        chunks = await client.get(f"/api/v1/documents/chunks/{paper_id}")
        assert (status.status_code, chunks.status_code) == (expected, expected)
        if expected == 200:
            assert chunks.json()["meta"]["total"] == 2
            assert "user_id" not in status.json()["data"]


async def test_document_routes_require_a_signed_in_user(api: Any) -> None:
    client, _, _ = api

    for path in (f"status/{uuid.uuid4()}", f"chunks/{uuid.uuid4()}"):
        assert (await client.get(f"/api/v1/documents/{path}")).status_code == 401
