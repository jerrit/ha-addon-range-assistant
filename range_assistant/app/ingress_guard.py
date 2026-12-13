"""Only answer Home Assistant's ingress proxy.

The add-on listens on the internal hassio network, where every other add-on
container can reach it directly and skip Home Assistant's login. With
INGRESS_ONLY=1 (set by run.sh in the add-on image) a request whose socket peer
is not the ingress proxy gets a 403 before it reaches the app.

The check uses the real socket peer, so uvicorn's own proxy-header handling
must be off (run.sh passes --no-proxy-headers). X-Forwarded-* headers are then
applied here, and only for requests that came from the proxy.
"""

from __future__ import annotations

import os

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

INGRESS_PROXY = "172.30.32.2"


class IngressOnly:
    def __init__(self, app, allowed: set[str]):
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            if not client or client[0] not in self.allowed:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await send({
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"cache-control", b"no-store")],
                })
                await send({"type": "http.response.body", "body": b"Open Range Assistant from the Home Assistant sidebar."})
                return
        await self.app(scope, receive, send)


def enabled() -> bool:
    return os.environ.get("INGRESS_ONLY", "").strip().lower() in {"1", "true", "yes", "on"}


def wrap(app):
    """Proxy headers are trusted only from the ingress proxy; everything else is refused."""
    allowed = {INGRESS_PROXY}
    return IngressOnly(ProxyHeadersMiddleware(app, trusted_hosts=INGRESS_PROXY), allowed)
