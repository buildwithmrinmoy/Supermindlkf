import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.dependencies import SESSION_COOKIE_NAME
from app.security import decode_session_token, is_pin_unlocked
from app.services.scheduler import bot_scheduler

router = APIRouter(tags=["websocket"])


@router.websocket("/ws")
async def websocket_stream(websocket: WebSocket):
    token = websocket.cookies.get(SESSION_COOKIE_NAME)
    payload = decode_session_token(token) if token else None
    if not payload or not is_pin_unlocked(payload):
        await websocket.close(code=4401)
        return

    await websocket.accept()
    queue = bot_scheduler.subscribe_ws()
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=20.0)
                await websocket.send_json(event)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "heartbeat"})
    except WebSocketDisconnect:
        pass
    finally:
        bot_scheduler.unsubscribe_ws(queue)
