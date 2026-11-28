"""The research workspace: persistence, conflicts and ownership."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from typing import Any

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.persist import persist_batch
from tests.integration.factories import count, paper
from tests.integration.search_support import Sessions
from tests.integration.users import api_client, make_user

WORKSPACE = "/api/v1/workspace"
COLLECTIONS = "/api/v1/collections"


@pytest_asyncio.fixture
async def space(db: AsyncSession, sessions: Sessions) -> AsyncGenerator[dict[str, Any], None]:
    owner, other = await make_user(db), await make_user(db)
    outcome = await persist_batch(db, [paper("W1"), paper("W2", title="Second paper")])
    papers = [result.paper_id for _, result in outcome.stored]
    async with api_client(sessions) as (client, sign_in):
        sign_in(owner)
        yield {
            "client": client,
            "sign_in": sign_in,
            "owner": owner,
            "other": other,
            "paper": papers[0],
            "second": papers[1],
        }


async def test_a_saved_paper_keeps_its_status_and_tags(space: dict[str, Any]) -> None:
    client, key = space["client"], space["paper"]
    for _ in range(2):
        saved = await client.post(f"{WORKSPACE}/saved-papers", json={"paper_id": key})
        assert saved.status_code == 201
    await client.put(f"{WORKSPACE}/reading-progress/{key}", json={"status": "to_read"})
    tag = (await client.post(f"{WORKSPACE}/tags", json={"name": "graphs"})).json()
    tagged = await client.put(f"{WORKSPACE}/papers/{key}/tags/{tag['id']}")

    listed = (await client.get(f"{WORKSPACE}/saved-papers")).json()
    state = (await client.get(f"{WORKSPACE}/papers/{key}")).json()["data"]
    summary = (await client.get(f"{WORKSPACE}/summary")).json()["data"]

    assert tagged.status_code == 204 and listed["meta"]["total"] == 1
    assert listed["data"][0]["status"] == "to_read"
    assert listed["data"][0]["tags"] == [tag]
    assert (state["saved"], state["status"], state["tags"]) == (True, "to_read", [tag])
    assert summary == {"saved_papers": 1, "collections": 0, "notes": 0, "reading_queue": 1}
    assert (await client.delete(f"{WORKSPACE}/papers/{key}/tags/{tag['id']}")).status_code == 204
    assert (await client.delete(f"{WORKSPACE}/saved-papers/{key}")).status_code == 204
    assert (await client.delete(f"{WORKSPACE}/saved-papers/{key}")).status_code == 404


async def test_notes_can_be_edited(space: dict[str, Any]) -> None:
    client, key = space["client"], space["paper"]
    note = (
        await client.post(f"{WORKSPACE}/notes", json={"paper_id": key, "content": "first"})
    ).json()

    updated = await client.put(f"{WORKSPACE}/notes/{note['id']}", json={"content": "second"})
    empty = await client.put(f"{WORKSPACE}/notes/{note['id']}", json={"content": ""})
    listed = (await client.get(f"{WORKSPACE}/notes", params={"paper_id": key})).json()

    assert updated.status_code == 200 and updated.json()["updated_at"] > note["updated_at"]
    assert empty.status_code == 422
    assert [n["content"] for n in listed["data"]] == ["second"]
    assert listed["data"][0]["paper_title"]


async def test_collections_hold_papers(space: dict[str, Any]) -> None:
    client, key = space["client"], space["paper"]
    created = (await client.post(COLLECTIONS, json={"name": "Reading"})).json()
    url = f"{COLLECTIONS}/{created['id']}"
    for _ in range(2):
        await client.post(f"{url}/papers", json={"paper_id": key})

    members = (await client.get(f"{url}/papers")).json()["data"]
    count_after = (await client.get(url)).json()["paper_count"]
    removed = await client.delete(f"{url}/papers/{key}")
    again = await client.delete(f"{url}/papers/{key}")

    assert [m["paper_id"] for m in members] == [key] and count_after == 1
    assert (removed.status_code, again.status_code) == (200, 404)


async def test_a_paper_can_be_in_several_collections(space: dict[str, Any]) -> None:
    client, key = space["client"], space["paper"]
    urls = []
    for name in ("Reading", "Cited"):
        created = (await client.post(COLLECTIONS, json={"name": name})).json()
        urls.append(f"{COLLECTIONS}/{created['id']}")
        await client.post(f"{urls[-1]}/papers", json={"paper_id": key})

    members = [(await client.get(f"{url}/papers")).json()["data"] for url in urls]

    assert [[m["paper_id"] for m in found] for found in members] == [[key], [key]]


async def test_duplicate_names_are_conflicts(space: dict[str, Any]) -> None:
    client = space["client"]
    await client.post(COLLECTIONS, json={"name": "Reading"})
    second = (await client.post(COLLECTIONS, json={"name": "Other"})).json()
    await client.post(f"{WORKSPACE}/tags", json={"name": "graphs"})

    responses = [
        await client.post(COLLECTIONS, json={"name": "Reading"}),
        await client.put(f"{COLLECTIONS}/{second['id']}", json={"name": "Reading"}),
        await client.post(f"{WORKSPACE}/tags", json={"name": "graphs"}),
    ]

    assert [r.status_code for r in responses] == [409] * 3
    assert {r.json()["error"]["code"] for r in responses} == {"DUPLICATE_NAME"}
    # The same names are free for another user.
    space["sign_in"](space["other"])
    assert (await client.post(COLLECTIONS, json={"name": "Reading"})).status_code == 201


async def test_another_user_cannot_read_or_change_anything(
    db: AsyncSession, space: dict[str, Any]
) -> None:
    client, key = space["client"], space["paper"]
    collection = (await client.post(COLLECTIONS, json={"name": "Mine"})).json()["id"]
    await client.post(f"{COLLECTIONS}/{collection}/papers", json={"paper_id": key})
    note = (
        await client.post(f"{WORKSPACE}/notes", json={"paper_id": key, "content": "secret"})
    ).json()["id"]
    tag = (await client.post(f"{WORKSPACE}/tags", json={"name": "mine"})).json()["id"]
    await client.post(f"{WORKSPACE}/saved-papers", json={"paper_id": key})
    space["sign_in"](space["other"])
    url = f"{COLLECTIONS}/{collection}"

    forbidden = [
        await client.get(url),
        await client.get(f"{url}/papers"),
        await client.put(url, json={"name": "theirs"}),
        await client.post(f"{url}/papers", json={"paper_id": space["second"]}),
        await client.delete(f"{url}/papers/{key}"),
        await client.delete(url),
        await client.put(f"{WORKSPACE}/notes/{note}", json={"content": "changed"}),
        await client.delete(f"{WORKSPACE}/notes/{note}"),
        await client.put(f"{WORKSPACE}/papers/{key}/tags/{tag}"),
        await client.delete(f"{WORKSPACE}/papers/{key}/tags/{tag}"),
        await client.delete(f"{WORKSPACE}/tags/{tag}"),
    ]
    theirs = [
        (await client.get(path)).json()["data"]
        for path in (
            f"{WORKSPACE}/saved-papers",
            f"{WORKSPACE}/notes",
            f"{WORKSPACE}/tags",
            f"{WORKSPACE}/reading-progress",
            COLLECTIONS,
        )
    ]
    state = (await client.get(f"{WORKSPACE}/papers/{key}")).json()["data"]
    removal = await client.delete(f"{WORKSPACE}/saved-papers/{key}")

    assert [r.status_code for r in forbidden] == [403] * len(forbidden)
    assert theirs == [[]] * 5 and removal.status_code == 404
    assert state == {
        "saved": False,
        "status": None,
        "collection_ids": [],
        "tags": [],
        "notes": [],
    }
    for table in ("collections", "collection_papers", "notes", "tags", "saved_papers"):
        assert await count(db, table) == 1, table


async def test_the_owner_comes_from_the_token_not_the_body(
    db: AsyncSession, space: dict[str, Any]
) -> None:
    client = space["client"]
    claimed = str(space["other"].user_id)

    created = await client.post(COLLECTIONS, json={"name": "x", "user_id": claimed})
    saved = await client.post(
        f"{WORKSPACE}/saved-papers", json={"paper_id": space["paper"], "user_id": claimed}
    )

    mine = str(space["owner"].user_id)
    assert created.json()["user_id"] == mine and saved.json()["user_id"] == mine


async def test_missing_things_are_404(space: dict[str, Any]) -> None:
    client, missing = space["client"], uuid.uuid4()

    responses = [
        await client.get(f"{COLLECTIONS}/{missing}"),
        await client.put(f"{WORKSPACE}/notes/{missing}", json={"content": "x"}),
        await client.delete(f"{WORKSPACE}/tags/{missing}"),
        await client.post(f"{WORKSPACE}/saved-papers", json={"paper_id": str(missing)}),
        await client.get(f"{WORKSPACE}/papers/{missing}"),
    ]

    assert [r.status_code for r in responses] == [404] * 5
