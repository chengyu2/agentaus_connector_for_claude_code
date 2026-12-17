"""A pass-through to the Agentaus API, under the bridge's one adaptive limit.

`throttle.py` bounds every call the bridge makes. Other programs on this machine call Agentaus
too - GovBot's direct Agentaus lane and its Doc Hub client - each with a limit of its own, so the
total against one key was the sum of several limits (measured 18 Dec 2026: the bridge's 10 beside
GovBot's 12). Pointed here instead (`http://127.0.0.1:8787/agentaus/api/v1`), they share the
bridge's slots: AGENTAUS_UPSTREAM_CONCURRENCY is then the number of Agentaus calls in flight from
this machine, whatever the caller and whatever the call - chat completions, streamed or not, and
the Doc Hub REST API.

Requests go upstream unchanged: method, path, query, body, and the caller's own `Authorization`
(the bridge's key only when the caller sent none). The reply streams back as it arrives and holds
its slot until it ends. Only local, non-browser callers: a request with an `Origin` header is
refused, so a web page cannot spend the key.
"""

from __future__ import annotations

import logging
import time

import httpx
from fastapi import Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from .config import settings

log = logging.getLogger("agentaus-bridge")

PREFIX = "/agentaus/api/v1"
_FORWARD = ("authorization", "content-type", "accept", "accept-encoding", "x-request-id")
_BACK = ("content-type", "content-encoding", "cache-control", "x-request-id")


def upstream_url(path: str, query: str) -> str:
    url = f"{settings.agentaus_base_url.rstrip('/')}/api/v1/{path.lstrip('/')}"
    return f"{url}?{query}" if query else url


async def forward(request: Request, path: str, client: httpx.AsyncClient) -> Response:
    if request.headers.get("origin"):
        return JSONResponse({"error": {"message": "the Agentaus pass-through serves local "
                                                  "programs only"}}, status_code=403)
    headers = {k: v for k, v in request.headers.items() if k.lower() in _FORWARD}
    # The caller's own encoding, or none: httpx would otherwise ask for gzip, and the raw
    # bytes go back as they came, to a caller that never asked for gzip.
    headers.setdefault("accept-encoding", "identity")
    if not any(k.lower() == "authorization" for k in headers) and settings.agentaus_api_key:
        headers["Authorization"] = f"Bearer {settings.agentaus_api_key}"
    started = time.monotonic()
    upstream = client.build_request(request.method, upstream_url(path, request.url.query),
                                    headers=headers, content=await request.body())
    try:
        reply = await client.send(upstream, stream=True)
    except httpx.HTTPError as exc:
        log.warning("gateway: %s /%s failed (%s)", request.method, path, exc)
        return JSONResponse({"error": {"message": f"Agentaus unreachable through the bridge: "
                                                  f"{exc}"}}, status_code=502)
    read = getattr(reply, "_content", None) is not None  # a transport that read it already
    back = {k: v for k, v in reply.headers.items()
            if k.lower() in _BACK and not (read and k.lower() == "content-encoding")}

    async def body():
        try:
            if read:
                yield reply.content
                return
            async for chunk in reply.aiter_raw():
                yield chunk
        finally:
            await reply.aclose()  # frees the slot
            log.info("gateway: %s /%s -> %d in %.1fs", request.method, path.split("?")[0][:80],
                     reply.status_code, time.monotonic() - started)

    return StreamingResponse(body(), status_code=reply.status_code, headers=back)
