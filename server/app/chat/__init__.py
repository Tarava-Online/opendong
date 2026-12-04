"""Chat as a reusable module (ADR-0010).

This package imports nothing else from ``app``: the host supplies the two seams of
``app.chat.seams`` (access per kind, identity), a rate limiter and a Redis client at
construction, and maps ``ChatError`` to its error body.
"""
