"""System utility endpoints (outbound public IPv4 lookup with 1h Redis cache)."""

from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies import require_pin_unlocked
from app.models import User
from app.services.redis_cache import redis_cache

router = APIRouter(prefix="/api/system", tags=["system"])

OUTBOUND_IP_CACHE_KEY = "system:outbound_ipv4"
OUTBOUND_IP_TTL_SECONDS = 3600


async def fetch_outbound_ipv4() -> str:
    """Fetch the server's current outbound public IPv4 address."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=3.0)) as client:
        resp = await client.get("https://api.ipify.org?format=json")
        resp.raise_for_status()
        data = resp.json()
        ip = str(data.get("ip") or "").strip()
        if not ip:
            raise ValueError("Empty IP returned from ipify")
        return ip


@router.get("/outbound-ip")
async def get_outbound_ip(
    refresh: bool = Query(default=False),
    _: User = Depends(require_pin_unlocked),
):
    if not refresh:
        cached_val = await redis_cache.get_json(OUTBOUND_IP_CACHE_KEY)
        if isinstance(cached_val, dict) and cached_val.get("ip"):
            return {
                "ip": cached_val["ip"],
                "cached": True,
                "checked_at": cached_val["checked_at"],
            }

    try:
        ip = await fetch_outbound_ipv4()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to determine outbound public IP: {exc}",
        ) from exc

    checked_at = datetime.now(timezone.utc).isoformat()
    payload = {"ip": ip, "checked_at": checked_at}
    await redis_cache.set_json(
        OUTBOUND_IP_CACHE_KEY, payload, ttl_seconds=OUTBOUND_IP_TTL_SECONDS
    )
    return {"ip": ip, "cached": False, "checked_at": checked_at}
