from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class EventCreate(BaseModel):
    paper_id: uuid.UUID
    # The values the database accepts.
    event_type: str = Field(..., pattern="^(view|save|dismiss|click|not_relevant)$")
    source: str | None = Field(default=None, max_length=100)
