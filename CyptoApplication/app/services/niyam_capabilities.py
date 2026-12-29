"""Only verified integration capabilities. No inferred website login or wallet endpoints."""
CAPABILITIES = {
    "provider": "Niyam Exchange", "connection_method": "api_key", "password_login": False,
    "provider_pin": False, "provider_oauth": False, "provider_identity": False,
    "live_balance": False, "live_entry_ready": False, "private_positions": True,
    "trade_history": True, "market_data": True,
    "api_key_sign_in": True,
    "detail": "Connect directly with a Niyam-verified API key and secret. Official third-party password/PIN login and balance APIs have not been verified; live entries remain unavailable until authoritative balance integration is verified.",
}
