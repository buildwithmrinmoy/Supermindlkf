import random
import re
from pathlib import Path

from app.engine.strategy import evaluate_stage1
from app.services.signal_explainer import REASON_TEXT, explain_stage1


def _run(prices, high=None, low=None, funding=0.0):
    return evaluate_stage1("BTCINR", prices, high, low, funding, 0)


def test_factor_points_always_add_up_to_the_engine_score():
    rng = random.Random(7)
    seen = set()
    for _ in range(3000):
        price, prices = 100.0, []
        drift = rng.uniform(-0.4, 0.4)
        for _ in range(rng.choice([10, 21, 40, 60])):
            price *= 1 + (drift + rng.uniform(-0.6, 0.6)) / 100
            prices.append(price)
        r = _run(prices, max(prices) * rng.uniform(1, 1.05), min(prices) * rng.uniform(0.95, 1),
                 rng.choice([-0.0005, 0.0, 0.0005]))
        out = explain_stage1(r)
        assert sum(f["long"] for f in out["factors"]) == r.s_long
        assert sum(f["short"] for f in out["factors"]) == r.s_short
        assert sum(f["max"] for f in out["factors"]) == out["max"] == 5
        assert "_" not in out["reason_text"]
        seen.add(r.reason)
    # Every main outcome was exercised, not just HOLD.
    assert {"SIGNAL_CONFIRMED_LONG", "SIGNAL_CONFIRMED_SHORT", "WARMUP_INSUFFICIENT",
            "DEAD_ZONE_EMA_SPREAD", "RSI_EXHAUSTION_BLOCK"} <= seen


def test_missing_funding_is_not_shown_as_zero():
    r = _run([100.0 + i % 2 for i in range(30)], 110, 90, None)
    funding = explain_stage1(r, funding_known=False)["factors"][-1]
    assert "Not available" in funding["note"]


def test_every_reason_code_has_plain_words():
    engine = Path(__file__).parents[1] / "app" / "engine"
    code = "".join((engine / f).read_text(encoding="utf-8") for f in ("strategy.py", "risk_guards.py"))
    used = set(re.findall(r'(?:reason\s*=\s*|_blocked\(\s*|Result\(True, )"([A-Z0-9_]+)"', code))
    assert len(used) >= 15
    assert used <= set(REASON_TEXT)
