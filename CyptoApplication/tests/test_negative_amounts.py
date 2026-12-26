"""Negative amounts must reach the page as negatives, with the minus before the currency sign."""

import re
from pathlib import Path

from app.services.assistant import _signed_inr

APP = Path(__file__).parents[1] / "app"


def test_signed_amounts_put_the_minus_first():
    assert _signed_inr(-1234.5) == "-₹1,234.50"
    assert _signed_inr(20) == "+₹20.00"
    assert _signed_inr(-0.001) == _signed_inr(0) == "₹0.00"


def test_loss_red_beats_other_styles():
    css = (APP / "static/css/zerodha.css").read_text(encoding="utf-8")
    assert re.search(r"\.text-red \{ color: [^;]+ !important; \}", css)


def test_pages_use_the_shared_colour_rule():
    """A page with its own ">= 0 ? green : red" rule would drift from the shared one."""
    own_rule = re.compile(r'>=? 0 \? "text-(green|red)"')
    for path in [*APP.glob("templates/*.html"), *APP.glob("static/js/*.js")]:
        if path.name != "marketwatch.js" and path.name != "app.js":
            assert not own_rule.search(path.read_text(encoding="utf-8")), path.name
