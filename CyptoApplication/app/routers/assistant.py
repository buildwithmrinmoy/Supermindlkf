from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.models import User
from app.schemas import AssistantQueryRequest
from app.services.assistant import answer_status_query

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


@router.post("/query")
async def query_assistant(
    payload: AssistantQueryRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    reply = await answer_status_query(
        db=db,
        user_id=user.id,
        query=payload.query,
        account_id=payload.account_id,
    )
    return {"reply": reply}
