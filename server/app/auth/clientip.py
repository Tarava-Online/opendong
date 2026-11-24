"""Client address: the peer, or an X-Forwarded-For entry counted from the right."""

import ipaddress

from starlette.requests import Request


def client_ip(request: Request, trusted_hops: int) -> str:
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
