"""Checks applied to every URL a PDF is fetched from, including each redirect."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# Returns every address a hostname resolves to.
Resolver = Callable[[str], Awaitable[list[str]]]


class SSRFError(Exception):
    pass


def is_public_address(value: str) -> bool:
    """Only globally routable unicast addresses may be contacted."""
    address = ipaddress.ip_address(value.split("%", 1)[0])
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


def validate_pdf_url(url: str, *, require_allowlist: bool = True) -> str:
    """
    Validate a URL before fetching a PDF.

    `require_allowlist` is off only for open-access locations reported by Unpaywall,
    which are on arbitrary publisher domains. Every other rule always applies.
    Raises SSRFError, or returns the URL unchanged.
    """
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError as exc:
        raise SSRFError("URL cannot be parsed") from exc

    if parsed.scheme != "https":
        raise SSRFError(f"URL must use HTTPS, got scheme '{parsed.scheme}'")
    if parsed.username or parsed.password:
        raise SSRFError("URL must not contain credentials")
    if port not in (None, 443):
        raise SSRFError(f"URL must use port 443, got {port}")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFError("URL has no hostname")

    # Raw IP addresses are never permitted, whatever the allowlist says.
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not is_public_address(hostname):
            raise SSRFError(f"IP address {hostname} is in a private range")
        raise SSRFError(f"Raw IP addresses are not permitted: {hostname}")

    if require_allowlist:
        allowed = get_settings().pdf_allowed_domains_list
        if not any(hostname == d or hostname.endswith(f".{d}") for d in allowed):
            raise SSRFError(
                f"Hostname '{hostname}' is not in the PDF fetch allowlist. Allowed: {allowed}"
            )

    return url


async def system_resolver(hostname: str) -> list[str]:
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    return [str(record[4][0]) for record in records]


async def resolve_public_address(hostname: str, resolver: Resolver = system_resolver) -> str:
    """The address to connect to. Rejects a hostname with any non-public address."""
    try:
        addresses = await resolver(hostname)
    except OSError as exc:
        raise SSRFError(f"Hostname '{hostname}' cannot be resolved") from exc
    if not addresses:
        raise SSRFError(f"Hostname '{hostname}' cannot be resolved")
    for address in addresses:
        if not is_public_address(address):
            raise SSRFError(f"Hostname '{hostname}' resolves to blocked address {address}")
    ipv4 = [a for a in addresses if ":" not in a]
    return (ipv4 or addresses)[0]
