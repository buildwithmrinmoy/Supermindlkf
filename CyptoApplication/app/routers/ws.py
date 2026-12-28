import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.dependencies import SESSION_COOKIE_NAME
from app.security import decode_session_token, is_pin_unlocked
from app.services.scheduler import bot_scheduler
from app.dependencies import resolve_session
from app import database
from app.models import TradingAccount
from sqlalchemy import select
from fastapi import HTTPException

router = APIRouter(tags=["websocket"])


@router.websocket("/ws")
async def websocket_stream(websocket: WebSocket):
    token = websocket.cookies.get(SESSION_COOKIE_NAME)
    async def authorize():
        async with database.AsyncSessionLocal() as db:
            user, payload = await resolve_session(token, db)
            if not is_pin_unlocked(payload):
                raise HTTPException(423, "Session locked")
            return set((await db.execute(select(TradingAccount.id).where(TradingAccount.user_id == user.id))).scalars())
    try:
        await authorize()
    except HTTPException:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    queue = bot_scheduler.subscribe_ws()
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=20.0)
                owned = await authorize()
                if event.get("type") == "bot_tick":
                    updates = [u for u in event.get("updates", []) if u.get("account_id") in owned]
                    if updates:
                        await websocket.send_json({**event, "updates": updates})
                else:
                    await websocket.send_json({"type": "heartbeat"})
            except asyncio.TimeoutError:
                await authorize()
                await websocket.send_json({"type": "heartbeat"})
    except HTTPException:
        await websocket.close(code=4401)
    except WebSocketDisconnect:
        pass
    finally:
        bot_scheduler.unsubscribe_ws(queue)
