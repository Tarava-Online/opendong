"""Client address: the peer, an X-Forwarded-For entry counted from the right, or a CDN's
client-address header when the request comes from one of the CDN's addresses."""

import ipaddress
from dataclasses import dataclass

from starlette.requests import Request

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class ClientIpHeader:
    """A header that carries the client address, honoured only when the address the proxy
    chain reports is inside ``sources``."""

    name: str
    sources: tuple[Network, ...]


def client_ip(request: Request, trusted_hops: int, header: ClientIpHeader | None = None) -> str:
    """The address rate limits use. With ``header`` set and the proxy-reported address
    inside its sources, the header's value wins. It must appear exactly once and be a single
    IP address; otherwise the proxy-reported address is kept."""
    address = _proxy_address(request, trusted_hops)
    if header is None or not _inside(address, header.sources):
        return address
    values = request.headers.getlist(header.name)
    if len(values) != 1:
        return address
    try:
        return str(ipaddress.ip_address(values[0].strip()))
    except ValueError:
        return address


def _inside(address: str, networks: tuple[Network, ...]) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in network for network in networks)


def _proxy_address(request: Request, trusted_hops: int) -> str:
    """The peer address; with ``trusted_hops`` = N the Nth entry from the right of
    X-Forwarded-For (what the N-th trusted proxy appended). The left-most entry is whatever
    the client sent and is never used. A missing, short or malformed header falls back to the
    peer address."""
    peer = request.client.host if request.client else "unknown"
    if trusted_hops <= 0:
        return peer
    entries = [
        part.strip()
        for value in request.headers.getlist("x-forwarded-for")
        for part in value.split(",")
    ]
    if len(entries) < trusted_hops:
        return peer
    try:
        return str(ipaddress.ip_address(entries[-trusted_hops]))
    except ValueError:
        return peer
