"""WebSocket hub: forwards a tenant's Redis pub/sub events to Control Center clients.

Protocol (token never goes in the URL, so it can't leak into proxy/access logs):
  client -> {"type": "auth", "token": "<bearer>"}     within WS_AUTH_TIMEOUT_SECONDS
  server -> {"type": "ready", "tenant_id": "..."}
  server -> {"type": "workflow.updated", "data": {...}, ...}   (UiEvent JSON)
Closes with 4401 on auth failure and 4403 if no account; closes 4401 when the token expires.
"""

import asyncio
import contextlib
import json
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.asyncio import Redis

from aboa_api.auth.identity import resolve_principal
from aboa_api.auth.tokens import InvalidToken, TokenVerifier
from aboa_api.config import ApiSettings
from aboa_common.bus.events import tenant_channel

router = APIRouter(tags=["realtime"])
log = logging.getLogger(__name__)

CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN = 4403


async def _receive_auth(ws: WebSocket, wait_s: float) -> str | None:
    try:
        async with asyncio.timeout(wait_s):
            msg = json.loads(await ws.receive_text())
    except (TimeoutError, ValueError):
        return None
    token = msg.get("token") if isinstance(msg, dict) and msg.get("type") == "auth" else None
    return token if isinstance(token, str) else None


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    settings: ApiSettings = ws.app.state.settings
    verifier: TokenVerifier = ws.app.state.verifier
    redis: Redis = ws.app.state.redis
    await ws.accept()

    token = await _receive_auth(ws, settings.ws_auth_timeout_seconds)
    try:
        claims = verifier.verify(token) if token else None
    except InvalidToken:
        claims = None
    if claims is None:
        await ws.close(CLOSE_UNAUTHORIZED, "authentication required")
        return
    principal = await resolve_principal(ws.app.state.sessionmaker, claims)
    if principal is None:
        await ws.close(CLOSE_FORBIDDEN, "no account")
        return

    expires_at = float(claims["exp"])
    pubsub = redis.pubsub()
    await pubsub.subscribe(tenant_channel(principal.tenant_id))
    await ws.send_json({"type": "ready", "tenant_id": str(principal.tenant_id)})

    async def forward() -> None:
        while True:
            if time.time() >= expires_at:
                await ws.close(CLOSE_UNAUTHORIZED, "token expired")
                return
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if msg and msg.get("type") == "message":
                data = msg["data"]
                await ws.send_text(data.decode() if isinstance(data, bytes) else str(data))

    async def drain_client() -> None:
        while True:  # client messages are ignored; this detects disconnects
            await ws.receive_text()

    tasks = [asyncio.create_task(forward()), asyncio.create_task(drain_client())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                await t
        with contextlib.suppress(Exception):
            await pubsub.unsubscribe()
            await pubsub.aclose()
