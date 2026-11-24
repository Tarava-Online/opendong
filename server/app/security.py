"""Pure-ASGI security-headers middleware."""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
}
CSP = "default-src 'none'; frame-ancestors 'none'"


class SecurityHeadersMiddleware:
    """Adds security headers to every HTTP response, including unhandled-error 500s.

    It must wrap the whole application stack (outside Starlette's ServerErrorMiddleware),
    see ``app.main.create_app``. ``csp=False`` is for debug mode, where Swagger UI loads
    scripts that a ``default-src 'none'`` policy would block.
    """

    def __init__(self, app: ASGIApp, *, csp: bool = True) -> None:
        self.app = app
        self.headers = dict(BASE_HEADERS)
        if csp:
            self.headers["Content-Security-Policy"] = CSP

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.headers.items():
                    headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)
