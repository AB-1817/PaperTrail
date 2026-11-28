"""Workspace tables. Every statement that touches user data is bound to a user id."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import affected_rows

Owned = Literal["collections", "notes", "tags"]


async def paper_exists(db: AsyncSession, paper_id: uuid.UUID) -> bool:
    row = await db.execute(text("SELECT 1 FROM papers WHERE id = :pid"), {"pid": str(paper_id)})
    return row.scalar() is not None


async def owner_of(db: AsyncSession, table: Owned, row_id: uuid.UUID) -> uuid.UUID | None:
    # `table` is limited to the three literal names above.
    row = await db.execute(
        text(f"SELECT user_id FROM {table} WHERE id = :id"),  # noqa: S608
        {"id": str(row_id)},
    )
    value = row.scalar()
    return uuid.UUID(str(value)) if value else None


async def _all(db: AsyncSession, sql: str, **params: Any) -> list[dict[str, Any]]:
    rows = await db.execute(text(sql), params)
    return [dict(r) for r in rows.mappings()]


async def _count(db: AsyncSession, sql: str, **params: Any) -> int:
    return int((await db.execute(text(sql), params)).scalar_one())


async def _change(db: AsyncSession, sql: str, **params: Any) -> int:
    result = await db.execute(text(sql), params)
    await db.commit()
    return affected_rows(result)


# ── Collections ─────────────────────────────────────────────────────────────

_COLLECTION = """
    SELECT c.*, count(cp.paper_id) AS paper_count
    FROM collections c
    LEFT JOIN collection_papers cp ON cp.collection_id = c.id
"""


async def create_collection(
    db: AsyncSession, user_id: uuid.UUID, name: str, description: str | None
) -> uuid.UUID:
    collection_id = uuid.uuid4()
    await _change(
        db,
        "INSERT INTO collections (id, user_id, name, description) "
        "VALUES (:id, :user, :name, :description)",
        id=str(collection_id),
        user=str(user_id),
        name=name,
        description=description,
    )
    return collection_id


async def get_collection(db: AsyncSession, collection_id: uuid.UUID) -> dict[str, Any]:
    rows = await _all(db, _COLLECTION + " WHERE c.id = :id GROUP BY c.id", id=str(collection_id))
    return rows[0]


async def list_collections(
    db: AsyncSession, user_id: uuid.UUID, page: int, per_page: int
) -> tuple[list[dict[str, Any]], int]:
    items = await _all(
        db,
        _COLLECTION + " WHERE c.user_id = :user GROUP BY c.id ORDER BY c.created_at DESC, c.id "
        "LIMIT :limit OFFSET :offset",
        user=str(user_id),
        limit=per_page,
        offset=(page - 1) * per_page,
    )
    total = await _count(
        db, "SELECT count(*) FROM collections WHERE user_id = :user", user=str(user_id)
    )
    return items, total


async def update_collection(
    db: AsyncSession, collection_id: uuid.UUID, name: str | None, description: str | None
) -> None:
    await _change(
        db,
        "UPDATE collections SET name = COALESCE(:name, name), "
        "description = COALESCE(:description, description), updated_at = now() "
        "WHERE id = :id",
        id=str(collection_id),
        name=name,
        description=description,
    )


async def delete_collection(db: AsyncSession, collection_id: uuid.UUID) -> None:
    await _change(db, "DELETE FROM collections WHERE id = :id", id=str(collection_id))


async def collection_papers(db: AsyncSession, collection_id: uuid.UUID) -> list[dict[str, Any]]:
    return await _all(
        db,
        "SELECT p.id AS paper_id, p.title, p.year, cp.added_at FROM collection_papers cp "
        "JOIN papers p ON p.id = cp.paper_id WHERE cp.collection_id = :id "
        "ORDER BY cp.added_at DESC, p.id",
        id=str(collection_id),
    )


async def add_paper_to_collection(
    db: AsyncSession, collection_id: uuid.UUID, paper_id: uuid.UUID
) -> None:
    await _change(
        db,
        "INSERT INTO collection_papers (collection_id, paper_id) VALUES (:c, :p) "
        "ON CONFLICT DO NOTHING",
        c=str(collection_id),
        p=str(paper_id),
    )


async def remove_paper_from_collection(
    db: AsyncSession, collection_id: uuid.UUID, paper_id: uuid.UUID
) -> bool:
    return bool(
        await _change(
            db,
            "DELETE FROM collection_papers WHERE collection_id = :c AND paper_id = :p",
            c=str(collection_id),
            p=str(paper_id),
        )
    )


# ── Saved papers and reading status ─────────────────────────────────────────


async def save_paper(db: AsyncSession, user_id: uuid.UUID, paper_id: uuid.UUID) -> dict[str, Any]:
    await _change(
        db,
        "INSERT INTO saved_papers (id, user_id, paper_id) VALUES (:id, :user, :paper) "
        "ON CONFLICT (user_id, paper_id) DO NOTHING",
        id=str(uuid.uuid4()),
        user=str(user_id),
        paper=str(paper_id),
    )
    rows = await _all(
        db,
        "SELECT id, user_id, paper_id FROM saved_papers "
        "WHERE user_id = :user AND paper_id = :paper",
        user=str(user_id),
        paper=str(paper_id),
    )
    return rows[0]


async def unsave_paper(db: AsyncSession, user_id: uuid.UUID, paper_id: uuid.UUID) -> bool:
    return bool(
        await _change(
            db,
            "DELETE FROM saved_papers WHERE user_id = :user AND paper_id = :paper",
            user=str(user_id),
            paper=str(paper_id),
        )
    )


async def list_saved_papers(
    db: AsyncSession, user_id: uuid.UUID, page: int, per_page: int
) -> tuple[list[dict[str, Any]], int]:
    items = await _all(
        db,
        """
        SELECT s.id, s.paper_id, s.saved_at, p.title AS paper_title, p.year AS paper_year,
               r.status,
               COALESCE((
                   SELECT jsonb_agg(jsonb_build_object('id', t.id, 'name', t.name)
                                    ORDER BY t.name)
                   FROM paper_tags pt JOIN tags t ON t.id = pt.tag_id
                   WHERE pt.paper_id = s.paper_id AND pt.user_id = s.user_id
               ), '[]'::jsonb) AS tags
        FROM saved_papers s
        JOIN papers p ON p.id = s.paper_id
        LEFT JOIN reading_progress r ON r.paper_id = s.paper_id AND r.user_id = s.user_id
        WHERE s.user_id = :user
        ORDER BY s.saved_at DESC, s.id
        LIMIT :limit OFFSET :offset
        """,
        user=str(user_id),
        limit=per_page,
        offset=(page - 1) * per_page,
    )
    total = await _count(
        db, "SELECT count(*) FROM saved_papers WHERE user_id = :user", user=str(user_id)
    )
    return items, total


async def set_reading_status(
    db: AsyncSession, user_id: uuid.UUID, paper_id: uuid.UUID, status: str
) -> None:
    await _change(
        db,
        "INSERT INTO reading_progress (id, user_id, paper_id, status, updated_at) "
        "VALUES (:id, :user, :paper, :status, now()) "
        "ON CONFLICT (user_id, paper_id) "
        "DO UPDATE SET status = EXCLUDED.status, updated_at = now()",
        id=str(uuid.uuid4()),
        user=str(user_id),
        paper=str(paper_id),
        status=status,
    )


async def list_reading_progress(db: AsyncSession, user_id: uuid.UUID) -> list[dict[str, Any]]:
    return await _all(
        db,
        "SELECT r.paper_id, r.status, r.updated_at, p.title AS paper_title "
        "FROM reading_progress r JOIN papers p ON p.id = r.paper_id "
        "WHERE r.user_id = :user ORDER BY r.updated_at DESC, r.paper_id",
        user=str(user_id),
    )


# ── Notes ───────────────────────────────────────────────────────────────────

_NOTE = (
    "SELECT n.id, n.paper_id, n.content, n.created_at, n.updated_at, p.title AS paper_title "
    "FROM notes n JOIN papers p ON p.id = n.paper_id "
)


async def create_note(
    db: AsyncSession, user_id: uuid.UUID, paper_id: uuid.UUID, content: str
) -> uuid.UUID:
    note_id = uuid.uuid4()
    await _change(
        db,
        "INSERT INTO notes (id, user_id, paper_id, content) "
        "VALUES (:id, :user, :paper, :content)",
        id=str(note_id),
        user=str(user_id),
        paper=str(paper_id),
        content=content,
    )
    return note_id


async def get_note(db: AsyncSession, note_id: uuid.UUID) -> dict[str, Any]:
    return (await _all(db, _NOTE + "WHERE n.id = :id", id=str(note_id)))[0]


async def update_note(db: AsyncSession, note_id: uuid.UUID, content: str) -> None:
    await _change(
        db,
        "UPDATE notes SET content = :content, updated_at = now() WHERE id = :id",
        id=str(note_id),
        content=content,
    )


async def delete_note(db: AsyncSession, note_id: uuid.UUID) -> None:
    await _change(db, "DELETE FROM notes WHERE id = :id", id=str(note_id))


async def list_notes(
    db: AsyncSession,
    user_id: uuid.UUID,
    paper_id: uuid.UUID | None,
    page: int,
    per_page: int,
) -> tuple[list[dict[str, Any]], int]:
    where = (
        "WHERE n.user_id = :user "
        "AND (CAST(:paper AS uuid) IS NULL OR n.paper_id = CAST(:paper AS uuid)) "
    )
    params = {"user": str(user_id), "paper": str(paper_id) if paper_id else None}
    items = await _all(
        db,
        _NOTE + where + "ORDER BY n.updated_at DESC, n.id LIMIT :limit OFFSET :offset",
        **params,
        limit=per_page,
        offset=(page - 1) * per_page,
    )
    # `where` is a literal; every value is a bind parameter.
    total = await _count(db, "SELECT count(*) FROM notes n " + where, **params)  # noqa: S608
    return items, total


# ── Tags ────────────────────────────────────────────────────────────────────


async def create_tag(db: AsyncSession, user_id: uuid.UUID, name: str) -> uuid.UUID:
    tag_id = uuid.uuid4()
    await _change(
        db,
        "INSERT INTO tags (id, user_id, name) VALUES (:id, :user, :name)",
        id=str(tag_id),
        user=str(user_id),
        name=name,
    )
    return tag_id


async def list_tags(db: AsyncSession, user_id: uuid.UUID) -> list[dict[str, Any]]:
    return await _all(
        db, "SELECT id, name FROM tags WHERE user_id = :user ORDER BY name", user=str(user_id)
    )


async def delete_tag(db: AsyncSession, tag_id: uuid.UUID) -> None:
    await _change(db, "DELETE FROM tags WHERE id = :id", id=str(tag_id))


async def tag_paper(
    db: AsyncSession, user_id: uuid.UUID, paper_id: uuid.UUID, tag_id: uuid.UUID
) -> None:
    await _change(
        db,
        "INSERT INTO paper_tags (paper_id, tag_id, user_id) VALUES (:paper, :tag, :user) "
        "ON CONFLICT DO NOTHING",
        paper=str(paper_id),
        tag=str(tag_id),
        user=str(user_id),
    )


async def untag_paper(
    db: AsyncSession, user_id: uuid.UUID, paper_id: uuid.UUID, tag_id: uuid.UUID
) -> bool:
    return bool(
        await _change(
            db,
            "DELETE FROM paper_tags "
            "WHERE paper_id = :paper AND tag_id = :tag AND user_id = :user",
            paper=str(paper_id),
            tag=str(tag_id),
            user=str(user_id),
        )
    )


# ── Overviews ───────────────────────────────────────────────────────────────


async def paper_state(db: AsyncSession, user_id: uuid.UUID, paper_id: uuid.UUID) -> dict[str, Any]:
    params = {"user": str(user_id), "paper": str(paper_id)}
    rows = await _all(
        db,
        """
        SELECT
            EXISTS (SELECT 1 FROM saved_papers
                    WHERE user_id = :user AND paper_id = :paper) AS saved,
            (SELECT status FROM reading_progress
             WHERE user_id = :user AND paper_id = :paper) AS status,
            ARRAY(SELECT c.id FROM collections c
                  JOIN collection_papers cp ON cp.collection_id = c.id
                  WHERE c.user_id = :user AND cp.paper_id = :paper) AS collection_ids
        """,
        **params,
    )
    tags = await _all(
        db,
        "SELECT t.id, t.name FROM paper_tags pt JOIN tags t ON t.id = pt.tag_id "
        "WHERE pt.user_id = :user AND pt.paper_id = :paper ORDER BY t.name",
        **params,
    )
    notes = await _all(
        db,
        _NOTE + "WHERE n.user_id = :user AND n.paper_id = :paper ORDER BY n.created_at, n.id",
        **params,
    )
    return {**rows[0], "tags": tags, "notes": notes}


async def summary(db: AsyncSession, user_id: uuid.UUID) -> dict[str, Any]:
    rows = await _all(
        db,
        """
        SELECT
            (SELECT count(*) FROM saved_papers WHERE user_id = :user) AS saved_papers,
            (SELECT count(*) FROM collections WHERE user_id = :user) AS collections,
            (SELECT count(*) FROM notes WHERE user_id = :user) AS notes,
            (SELECT count(*) FROM reading_progress
             WHERE user_id = :user AND status = 'to_read') AS reading_queue
        """,
        user=str(user_id),
    )
    return rows[0]
