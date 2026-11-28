"""Who may read a document: open-access files are shared, uploads belong to one user."""

from __future__ import annotations

import uuid

PUBLIC_ACCESS_TYPES = ("arxiv_oa", "unpaywall_oa")

# SQL condition on a `documents` row aliased `d`; bind `:user_id`.
VISIBLE_DOCUMENT_SQL = (
    "(d.access_type IN ('arxiv_oa', 'unpaywall_oa') " "OR d.user_id = CAST(:user_id AS uuid))"
)


def can_read(access_type: str, owner_id: object, user_id: uuid.UUID | str) -> bool:
    return access_type in PUBLIC_ACCESS_TYPES or (
        owner_id is not None and str(owner_id) == str(user_id)
    )
