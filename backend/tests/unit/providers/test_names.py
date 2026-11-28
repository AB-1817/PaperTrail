from __future__ import annotations

import pytest

from app.providers.base import family_name_from


@pytest.mark.parametrize(
    ("name", "family"),
    [
        ("Edward Fish", "Fish"),
        ("Fish, Edward", "Fish"),
        ("van der Berg, Jan", "Berg"),
        ("Jan van der Berg", "Berg"),
        ("John Smith Jr.", "Smith"),
        ("John Smith, Jr.", "Smith"),
        ("Smith, John, III", "Smith"),
        ("Plato", "Plato"),
        ("  ", None),
    ],
)
def test_family_name_is_read_from_either_name_order(name: str, family: str | None) -> None:
    assert family_name_from(name) == family
