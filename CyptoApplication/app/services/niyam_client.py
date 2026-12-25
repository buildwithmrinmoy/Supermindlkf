"""Niyam Exchange asynchronous HTTP client and HMAC-SHA256 request signer."""

import hashlib
import hmac
import json
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import httpx

from app.config import get_settings


def sign_request(
    secret: str,
    method: str,
    query_string: str = "",
    body: Optional[Dict[str, Any]] = None,
) -> str:
    """Compute HMAC-SHA256 hex digest according to Niyam Exchange spec.

    - GET requests sign the raw query string.
    - POST requests sign the compact JSON body with no extra whitespace.
    """
    if method.upper() == "GET":
        payload = query_string
    else:
        payload = json.dumps(body or {}, separators=(",", ":"))
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


class NiyamAPIError(Exception):
    def __init__(self, status_code: int, message: str, payload: Any = None):
        self.status_code = status_code
        self.message = message
        self.payload = payload
        self.error_type = classify_niyam_error(status_code, message, payload)
        super().__init__(f"Niyam API Error ({status_code}): {message}")


def classify_niyam_error(
    status_code: int, message: str = "", payload: Any = None
) -> str:
    """Classify a Niyam API error into IP_NOT_WHITELISTED, INVALID_KEYS, or NETWORK_ERROR."""
    details = ""
    err_code = ""
    if isinstance(payload, dict):
        details = str(payload.get("details") or "")
        err_code = str(payload.get("error") or payload.get("code") or "")
    combined = f"{message} {details} {err_code}".lower()

    if (
        "not whitelisted" in combined
        or "whitelist" in combined
        or err_code == "4009"
        or (status_code == 403 and "access denied" in combined)
    ):
        return "IP_NOT_WHITELISTED"
    if status_code in (401, 403) or any(
        tok in combined
        for tok in ("invalid api", "invalid key", "signature", "unauthorized", "api-key")
    ):
        return "INVALID_KEYS"
    return "NETWORK_ERROR"


class NiyamClient:
    """Async client for Niyam Exchange REST API (https://api.niyam.exchange)."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        settings = get_settings()
        configured_url = settings.NIYAM_API_BASE_URL or settings.NIYAM_BASE_URL
        self.base_url = (base_url or configured_url).rstrip("/")
        self.timeout = timeout or settings.NIYAM_HTTP_TIMEOUT_SECONDS
        self._client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout, connect=5.0),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=25),
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    @staticmethod
    def epoch_ms() -> int:
        return int(time.time() * 1000)

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
    ) -> Any:
        client = await self._get_client()
        method_up = method.upper()
        headers: Dict[str, str] = {"Accept": "application/json"}

        query_string = urlencode(params) if params else ""
        url = f"{path}?{query_string}" if query_string else path

        if api_key and api_secret:
            headers["api-key"] = api_key
            headers["signature"] = sign_request(
                secret=api_secret,
                method=method_up,
                query_string=query_string,
                body=body,
            )

        if method_up == "GET":
            resp = await client.get(url, headers=headers)
        else:
            compact_body = json.dumps(body or {}, separators=(",", ":"))
            headers["Content-Type"] = "application/json"
            resp = await client.post(url, headers=headers, content=compact_body)

        try:
            data = resp.json()
        except Exception:
            data = {"raw_text": resp.text}

        if resp.status_code >= 400:
            msg = data.get("details") or data.get("message") or data.get("error") or resp.text
            raise NiyamAPIError(resp.status_code, str(msg), payload=data)

        return data

    # -------- Public Market Endpoints (Unsigned, Cached in Redis) --------

    async def get_ticker_24hr(self, symbol: str) -> Dict[str, Any]:
        return await self._request("GET", f"/v1/market/ticker24Hr/{symbol}")

    async def get_klines(
        self,
        symbol: str,
        interval: str = "1m",
        limit: int = 100,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
    ) -> Any:
        body: Dict[str, Any] = {
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
        }
        if start_time is not None:
            body["startTime"] = start_time
        if end_time is not None:
            body["endTime"] = end_time
        return await self._request("POST", "/v1/market/klines", body=body)

    # -------- Signed Account & Trading Endpoints --------

    async def get_open_positions(
        self, api_key: str, api_secret: str
    ) -> List[Dict[str, Any]]:
        params = {"timestamp": self.epoch_ms()}
        data = await self._request(
            "GET",
            "/v1/positions/OPEN",
            params=params,
            api_key=api_key,
            api_secret=api_secret,
        )
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("data") or data.get("positions") or []
        return []

    async def update_leverage_preference(
        self,
        api_key: str,
        api_secret: str,
        symbol: str,
        leverage: int,
    ) -> Dict[str, Any]:
        body = {
            "symbol": symbol,
            "leverage": leverage,
            "timestamp": self.epoch_ms(),
        }
        return await self._request(
            "POST",
            "/v1/exchange/update/preference",
            body=body,
            api_key=api_key,
            api_secret=api_secret,
        )

    async def place_order(
        self,
        api_key: str,
        api_secret: str,
        symbol: str,
        side: str,
        quantity: float,
        order_type: str = "MARKET",
        reduce_only: bool = False,
        price: Optional[float] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "symbol": symbol,
            "side": side.upper(),
            "type": order_type.upper(),
            "quantity": quantity,
            "reduceOnly": reduce_only,
            "timestamp": self.epoch_ms(),
        }
        if price is not None and order_type.upper() == "LIMIT":
            body["price"] = price
        return await self._request(
            "POST",
            "/v1/order/place-order",
            body=body,
            api_key=api_key,
            api_secret=api_secret,
        )

    async def get_trade_history(
        self,
        api_key: str,
        api_secret: str,
        symbol: str,
        page_size: int = 100,
        sort_order: str = "desc",
    ) -> List[Dict[str, Any]]:
        params = {
            "sortOrder": sort_order,
            "pageSize": page_size,
            "symbol": symbol,
            "timestamp": self.epoch_ms(),
        }
        data = await self._request(
            "GET",
            "/v1/user-data/trade-history",
            params=params,
            api_key=api_key,
            api_secret=api_secret,
        )
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("data") or data.get("trades") or data.get("rows") or []
        return []
