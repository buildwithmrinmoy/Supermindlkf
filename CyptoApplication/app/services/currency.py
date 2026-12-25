"""INR is the portal currency. USDT amounts are converted, never added as if they were rupees."""

from typing import Optional


class CurrencyRateUnavailable(Exception):
    def __init__(self) -> None:
        super().__init__("Live USD/INR rate is unavailable right now. Try again shortly.")


def quote_currency(symbol: str) -> str:
    return "USDT" if symbol.upper().endswith("USDT") else "INR"


def quote_to_inr(symbol: str, usd_inr: Optional[float]) -> Optional[float]:
    """Multiplier from the symbol's quote currency to INR, or None if it is unknown."""
    if quote_currency(symbol) == "INR":
        return 1.0
    return usd_inr if usd_inr and usd_inr > 0 else None
