"""Unit tests for Niyam Exchange HMAC-SHA256 request signing."""

import hashlib
import hmac

from app.services.niyam_client import sign_request


def test_sign_get_request_uses_raw_query_string():
    secret = "my_niyam_secret_123"
    qs = "sortOrder=desc&pageSize=100&symbol=BTCUSDT&timestamp=1766564000000"
    expected = hmac.new(secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
    assert sign_request(secret, "GET", query_string=qs) == expected


def test_sign_post_request_uses_compact_json():
    secret = "my_niyam_secret_123"
    body = {"symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": 0.01}
    compact = '{"symbol":"BTCUSDT","side":"BUY","type":"MARKET","quantity":0.01}'
    expected = hmac.new(secret.encode(), compact.encode(), hashlib.sha256).hexdigest()
    assert sign_request(secret, "POST", body=body) == expected
