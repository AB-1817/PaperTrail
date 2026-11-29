from __future__ import annotations

import json
from collections.abc import Iterator

import httpx
import pytest
import respx

from app.core.config import get_settings
from app.core.errors import AppError
from app.rag.generation import REMINDER, generate
from app.rag.llm_provider import get_llm_provider

GROQ = "https://api.groq.com/openai/v1/chat/completions"


@pytest.fixture
def groq(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    monkeypatch.setenv("PAPERTRAIL_LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def _reply(content: str | None, finish_reason: str) -> httpx.Response:
    choice = {"message": {"content": content}, "finish_reason": finish_reason}
    return httpx.Response(200, json={"choices": [choice]})


async def test_a_reasoning_model_is_asked_to_keep_its_thinking_short(
    groq: pytest.MonkeyPatch,
) -> None:
    with respx.mock:
        route = respx.post(GROQ).mock(return_value=_reply("An answer.", "stop"))
        response = await generate(get_llm_provider(), "task", "evidence")
    assert response.content == "An answer."
    sent = json.loads(route.calls.last.request.content)
    assert sent["reasoning_effort"] == "low"
    # The citation rule is repeated after the task.
    assert sent["messages"][-1]["content"].endswith(f"Task: task\n\n{REMINDER}")


async def test_other_models_are_not_sent_the_reasoning_setting(
    groq: pytest.MonkeyPatch,
) -> None:
    groq.setenv("GROQ_MODEL", "some-other-model")
    get_settings.cache_clear()
    with respx.mock:
        route = respx.post(GROQ).mock(return_value=_reply("An answer.", "stop"))
        await generate(get_llm_provider(), "task", "evidence")
    assert "reasoning_effort" not in json.loads(route.calls.last.request.content)


@pytest.mark.parametrize("content", ["", "  \n", None])
async def test_an_empty_reply_is_an_error_not_a_lack_of_evidence(
    groq: pytest.MonkeyPatch, content: str | None
) -> None:
    with respx.mock:
        respx.post(GROQ).mock(return_value=_reply(content, "length"))
        with pytest.raises(AppError) as raised:
            await generate(get_llm_provider(), "task", "evidence")
    assert raised.value.code == "LLM_EMPTY_ANSWER"
    assert "length" in raised.value.message
