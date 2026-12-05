"""Count /v1/messages requests currently being served.

GovBot restarts the bridge only when in_flight == 0, so /healthz reports the
count. Starlette awaits a streamed body inside the app call, so a `finally`
covers normal ends, errors and client disconnects alike.
"""

from __future__ import annotations

COUNT = 0


class InFlight:
    """ASGI middleware that counts in-flight /v1/messages requests.

    asyncio is single-threaded, so a plain module-level int needs no lock.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/v1/messages"):
            global COUNT
            COUNT += 1
            try:
                await self.app(scope, receive, send)
            finally:
                COUNT -= 1
        else:
            await self.app(scope, receive, send)
