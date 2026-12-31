"""All outbound HTTP goes through here: allowlist, SSRF checks and address pinning."""

from __future__ import annotations

import ipaddress
import socket
import ssl
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

import httpx

from .config import settings
from .errors import invalid


def _allowed_hosts() -> set[str]:
    return {h.strip().lower() for h in settings.outbound_allowlist.split(",") if h.strip()}


@lru_cache(maxsize=1)
def tls() -> ssl.SSLContext:
    """Public authorities, plus the organization's own ones when SIGNET_CA_FILE is set."""
    context = httpx.create_ssl_context(trust_env=False)
    if settings.ca_file:
        context.load_verify_locations(cafile=settings.ca_file)
    return context


def _public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    mapped = getattr(addr, "ipv4_mapped", None)
    return (mapped or addr).is_global and not addr.is_multicast


def resolve(url: str, *, trusted: bool = False, schemes: tuple[str, ...] = ("https",)) -> str:
    """Check ``url`` and return the one address to connect to.

    ``trusted`` marks URLs set by the operator in the environment. They may be private, but the
    allowlist still applies to them.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in schemes or not host or parts.username or parts.password:
        raise invalid("url_not_allowed", f"Use a URL that starts with {' or '.join(schemes)}://.")
    allowed = _allowed_hosts()
    if allowed and host not in allowed:
        raise invalid("outbound_blocked", f"Outbound connections to {host} are not allowed.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError) as exc:
        raise invalid("url_unresolvable", f"{host} could not be resolved.") from exc
    ips = [str(i[4][0]) for i in infos]
    if not (trusted or settings.allow_private_webhooks) and not all(_public(ip) for ip in ips):
        raise invalid("url_private", f"{host} resolves to a private address.")
    return ips[0]


def request(
    method: str, url: str, *, trusted: bool = False,
    schemes: tuple[str, ...] = ("https",), timeout: float = 20, max_bytes: int = 50_000_000,
    **kw: Any,
) -> httpx.Response:  # fmt: skip
    """Send one request to the pinned address. Redirects are never followed."""
    ip = resolve(url, trusted=trusted, schemes=schemes)
    target = httpx.URL(url)
    headers = {**kw.pop("headers", {}), "Host": target.netloc.decode()}
    pinned = target.copy_with(host=ip)
    with (
        httpx.Client(
            timeout=timeout, follow_redirects=False, trust_env=False, verify=tls()
        ) as client,
        client.stream(
            method, pinned, headers=headers, extensions={"sni_hostname": target.host}, **kw
        ) as response,
    ):
        body = bytearray()
        for piece in response.iter_bytes():
            body += piece
            if len(body) > max_bytes:
                raise invalid("response_too_large", "The remote server sent too much data.")
        skip = {"content-encoding", "content-length", "transfer-encoding"}
        kept = [(k, v) for k, v in response.headers.items() if k.lower() not in skip]
        return httpx.Response(
            response.status_code, headers=kept, content=bytes(body), request=response.request
        )
