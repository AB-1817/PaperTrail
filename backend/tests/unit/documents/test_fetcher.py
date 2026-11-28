"""PDF downloads: every hop is checked, and the checked address is the one contacted."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx
import pytest

from app.core.security import SSRFError, is_public_address
from app.documents.fetcher import DownloadError, download_pdf

PUBLIC = "93.184.216.34"
PDF = b"%PDF-1.4 test body"
Handler = Callable[[httpx.Request], httpx.Response]


async def resolver(hostname: str) -> list[str]:
    return [PUBLIC]


def pdf(content: bytes = PDF, content_type: str = "application/pdf") -> httpx.Response:
    return httpx.Response(200, content=content, headers={"content-type": content_type})


def redirect(location: str) -> httpx.Response:
    return httpx.Response(302, headers={"location": location})


async def fetch(handler: Handler, tmp_path: Path, **kwargs: object):  # type: ignore[no-untyped-def]
    kwargs.setdefault("resolver", resolver)
    return await download_pdf(
        "https://arxiv.org/pdf/1706.03762",
        tmp_path,
        transport=httpx.MockTransport(handler),
        **kwargs,  # type: ignore[arg-type]
    )


async def test_connects_to_the_checked_address_and_verifies_the_hostname(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return pdf()

    result = await fetch(handler, tmp_path)

    assert seen[0].url.host == PUBLIC
    assert seen[0].headers["host"] == "arxiv.org"
    assert seen[0].extensions["sni_hostname"] == "arxiv.org"
    assert result.sha256 == hashlib.sha256(PDF).hexdigest()
    assert result.path.read_bytes() == PDF


async def test_follows_a_redirect_after_checking_it(tmp_path: Path) -> None:
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.headers["host"])
        if len(hosts) == 1:
            return redirect("https://export.arxiv.org/pdf/1706.03762")
        return pdf()

    result = await fetch(handler, tmp_path)

    assert hosts == ["arxiv.org", "export.arxiv.org"]
    assert result.final_url == "https://export.arxiv.org/pdf/1706.03762"


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example.com/a.pdf",
        "http://arxiv.org/a.pdf",
        "https://127.0.0.1/a.pdf",
        "https://user:secret@arxiv.org/a.pdf",
        "https://arxiv.org:8443/a.pdf",
        "file:///etc/passwd",
    ],
)
async def test_rejects_a_redirect_to_a_forbidden_target(tmp_path: Path, location: str) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return redirect(location)

    with pytest.raises(SSRFError):
        await fetch(handler, tmp_path)

    assert len(requests) == 1, "the forbidden target must never be contacted"


@pytest.mark.parametrize("addresses", [["10.0.0.5"], [PUBLIC, "169.254.169.254"], []])
async def test_rejects_a_hostname_resolving_to_a_private_address(
    tmp_path: Path, addresses: list[str]
) -> None:
    async def private(hostname: str) -> list[str]:
        return addresses

    with pytest.raises(SSRFError):
        await fetch(lambda request: pdf(), tmp_path, resolver=private)


async def test_rechecks_the_address_on_every_hop(tmp_path: Path) -> None:
    async def rebinding(hostname: str) -> list[str]:
        return [PUBLIC] if hostname == "arxiv.org" else ["192.168.1.10"]

    with pytest.raises(SSRFError, match="blocked address"):
        await fetch(
            lambda request: redirect("https://export.arxiv.org/x"), tmp_path, resolver=rebinding
        )


async def test_stops_after_three_redirects(tmp_path: Path) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return redirect("https://arxiv.org/next")

    with pytest.raises(DownloadError, match="redirects"):
        await fetch(handler, tmp_path)

    assert len(calls) == 4


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (pdf(content_type="text/html"), "content type"),
        (pdf(content=b"<html>not a pdf</html>"), "not a PDF"),
        (pdf(content=b"%PD"), "not a PDF"),
    ],
)
async def test_rejects_anything_that_is_not_a_pdf(
    tmp_path: Path, response: httpx.Response, message: str
) -> None:
    with pytest.raises(DownloadError, match=message):
        await fetch(lambda request: response, tmp_path)

    assert list(tmp_path.iterdir()) == []


async def test_stops_reading_at_the_size_limit(tmp_path: Path) -> None:
    sent: list[int] = []

    class Endless(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"%PDF-"
            while len(sent) < 10_000:
                sent.append(1)
                yield b"x" * 1024

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=Endless(), headers={"content-type": "application/pdf"})

    with pytest.raises(DownloadError, match="size limit"):
        await fetch(handler, tmp_path, max_bytes=10_000)

    assert len(sent) < 20
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("status", "retryable"), [(503, True), (429, True), (404, False)])
async def test_marks_which_failures_are_worth_retrying(
    tmp_path: Path, status: int, retryable: bool
) -> None:
    with pytest.raises(DownloadError) as caught:
        await fetch(lambda request: httpx.Response(status), tmp_path)

    assert caught.value.retryable is retryable


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("8.8.8.8", True),
        ("2606:4700:4700::1111", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.0.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1%eth0", False),
        ("fc00::1", False),
        ("::ffff:10.0.0.1", False),
    ],
)
def test_only_public_addresses_are_allowed(address: str, public: bool) -> None:
    assert is_public_address(address) is public
