from __future__ import annotations

import io
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.core.logging import configure_logging

BACKEND = Path(__file__).parents[3]


def test_sql_statements_are_not_echoed_in_development() -> None:
    # Echo ignores the logger levels and would print every query with its data.
    # A fresh interpreter, because the engine is built when the module is imported.
    result = subprocess.run(
        [sys.executable, "-c", "from app.core.db import engine; print(bool(engine.echo))"],
        cwd=BACKEND,
        env={**os.environ, "ENVIRONMENT": "development"},
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "False"


def test_non_ascii_text_can_be_logged_on_a_legacy_code_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    # The development renderer writes text as is; the JSON renderer escapes it.
    monkeypatch.setattr(get_settings(), "environment", "development")
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers)
    level = root.level
    try:
        configure_logging()
        logging.getLogger("test.logging").error("author Lončarić")
        stream.flush()
    finally:
        root.setLevel(level)
        monkeypatch.undo()
        configure_logging()

    assert "Lončarić" in raw.getvalue().decode("utf-8")
