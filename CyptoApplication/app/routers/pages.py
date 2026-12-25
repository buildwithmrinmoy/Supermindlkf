from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Cookie, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.dependencies import SESSION_COOKIE_NAME
from app.security import decode_session_token, is_pin_unlocked

templates = Jinja2Templates(directory="app/templates")
router = APIRouter(tags=["pages"])


def _check_page_auth(niyam_session: Optional[str]) -> str:
    """Return 'unlocked', 'pin_required', or 'login_required'."""
    if not niyam_session:
        return "login_required"
    payload = decode_session_token(niyam_session)
    if not payload:
        return "login_required"
    return "unlocked" if is_pin_unlocked(payload) else "pin_required"


def _render_protected(
    request: Request, template_name: str, active_tab: str, niyam_session: Optional[str]
):
    auth_state = _check_page_auth(niyam_session)
    if auth_state != "unlocked":
        mode = "pin" if auth_state == "pin_required" else "login"
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(
            url=f"/login?step={mode}&next={quote(target, safe='')}", status_code=302
        )
    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context={
            "active_tab": active_tab,
            "pin_idle_seconds": get_settings().PIN_IDLE_TIMEOUT_MINUTES * 60,
        },
    )


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request,
    step: str = "login",
    niyam_session: Optional[str] = Cookie(default=None),
):
    auth_state = _check_page_auth(niyam_session)
    if auth_state == "unlocked":
        return RedirectResponse(url="/", status_code=302)
    effective_step = "pin" if auth_state == "pin_required" else step
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"step": effective_step},
    )


@router.get("/", response_class=HTMLResponse)
async def dashboard_page(
    request: Request, niyam_session: Optional[str] = Cookie(default=None)
):
    return _render_protected(request, "dashboard.html", "dashboard", niyam_session)


@router.get("/analytics", response_class=HTMLResponse)
async def analytics_page(
    request: Request, niyam_session: Optional[str] = Cookie(default=None)
):
    return _render_protected(request, "analytics.html", "analytics", niyam_session)


@router.get("/accounts", response_class=HTMLResponse)
async def accounts_page(
    request: Request, niyam_session: Optional[str] = Cookie(default=None)
):
    return _render_protected(request, "accounts.html", "accounts", niyam_session)


@router.get("/strategy", response_class=HTMLResponse)
async def strategy_page(
    request: Request, niyam_session: Optional[str] = Cookie(default=None)
):
    return _render_protected(request, "strategy.html", "strategy", niyam_session)


@router.get("/positions", response_class=HTMLResponse)
async def positions_page(
    request: Request, niyam_session: Optional[str] = Cookie(default=None)
):
    return _render_protected(request, "positions.html", "positions", niyam_session)


@router.get("/history", response_class=HTMLResponse)
async def history_page(
    request: Request, niyam_session: Optional[str] = Cookie(default=None)
):
    return _render_protected(request, "history.html", "history", niyam_session)
