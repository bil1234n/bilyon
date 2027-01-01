"""Outgoing HTTP to addresses other people gave us (webhooks, callbacks, profile pages).

A name can point at our own network, or change between the check and the connection (DNS rebinding). So we resolve it
once, refuse anything that isn't a public address, and connect to exactly the address we checked; the certificate is
still verified against the original name. Redirects are never followed.
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

import httpx

from apps.core.errors import BilyonError

MAX_BYTES = 512 * 1024


class BlockedAddress(BilyonError):
    code = "ADDRESS_NOT_ALLOWED"


def is_public(ip_text: str) -> bool:
    ip = ipaddress.ip_address(ip_text.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if inner is not None:
            ip = inner
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def resolve_public(host: str, port: int) -> str:
    """The first public address of `host`; refuses the name outright if any of its addresses is internal."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except (socket.gaierror, UnicodeError) as exc:
        raise BlockedAddress(f"{host} could not be found") from exc
    if not found or not all(is_public(str(a)) for a in found):
        raise BlockedAddress("destination resolves to a non-public address")
    return str(sorted(found, key=lambda a: ":" in str(a))[0])  # prefer IPv4


def fetch(method: str, url: str, *, headers: dict[str, str] | None = None, body: bytes | None = None,
          timeout: float = 10.0, allow_private: bool = False) -> tuple[int, bytes]:
    u = urlsplit(url)
    if u.scheme not in ("https", "http") or not u.hostname or (u.scheme == "http" and not allow_private):
        raise BlockedAddress("only https addresses are allowed")
    head, extensions, target = dict(headers or {}), {}, url
    if not allow_private:
        port = u.port or 443
        addr = resolve_public(u.hostname, port)
        literal = f"[{addr}]" if ":" in addr else addr
        target = urlunsplit((u.scheme, f"{literal}:{port}", u.path or "/", u.query, ""))
        head["Host"] = u.hostname if port == 443 else f"{u.hostname}:{port}"
        extensions = {"sni_hostname": u.hostname}
    # trust_env=False: a proxy setting in the environment would resolve the name again on our behalf
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as c, \
            c.stream(method, target, headers=head, content=body, extensions=extensions) as r:
        got = b""
        for chunk in r.iter_bytes():
            got += chunk
            if len(got) >= MAX_BYTES:
                break
        return r.status_code, got[:MAX_BYTES]
