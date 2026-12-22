# Generated copy of boston-flu-outlook/core/recommend.py. Edit it there and run vendor_bphc.py; changes made here are overwritten.
"""What to consider doing in each neighborhood this week: fixed rules on the
forecast, for health-department staff.

Nothing here is fitted. Each neighborhood gets a tier from where its latest week
sits against the severity lines and where the graph model expects it to go. The
tier is worked out twice, against the citywide lines (where the burden is high)
and against the neighborhood's own lines (where the season is unusual for that
place), and the higher of the two is kept, so the tier does not change with the
page's "Severity lines" switch. The draft actions (general categories from CDC's
seasonal-flu guidance, worded as things to consider) are in recommendations/*.txt
and stay hidden until SHOW_ACTIONS is turned on.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .data import PRIMARY, CityData

TIERS = ("Monitor", "Prepare", "Act", "Surge")
TIER_STATUS = {"Monitor": "good", "Prepare": "warning", "Act": "serious", "Surge": "critical"}
TIER_MEANING = {
    "Monitor": "Low and not heading up.",
    "Prepare": "Still low but forecast to rise, with a real chance of reaching moderate; or "
               "moderate and falling.",
    "Act": "Moderate now, or at least an even chance of reaching high in the next four weeks.",
    "Surge": "High or very high now, or at least an even chance of reaching very high.",
}

# The action text lives in recommendations/<tier>.txt, one action per line (blank
# lines skipped), so it can be read and edited without touching code. Each file
# holds only what is new at that tier; a card lists its tier's actions and then
# every tier below it. Until BPHC signs off on the wording, SHOW_ACTIONS stays False
# and every card shows PLACEHOLDER instead.
ACTIONS_DIR = Path(__file__).resolve().parent.parent / "recommendations"
SHOW_ACTIONS = False
PLACEHOLDER = ("Recommended actions are being worked out with the Boston Public Health "
               "Commission and will appear here once agreed.")


def load_actions(folder: Path = ACTIONS_DIR) -> dict[str, list[str]]:
    """Each tier's own actions from its text file; a missing file means none."""
    out = {}
    for tier in TIERS:
        f = folder / f"{tier.lower()}.txt"
        lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
        out[tier] = [line.strip() for line in lines if line.strip()]
    return out


RISE, FALL = 1.10, 0.90  # forecast vs latest week: more than 10% up / down
PREPARE_P, ACT_P = 0.25, 0.50


def _tier(level: str, p: dict[str, float], rising: bool, falling: bool) -> tuple[str, str]:
    """(tier, the reason in words) for one set of lines."""
    if level in ("High", "Very high"):
        return "Surge", f"{level.lower()} now"
    if p["IT98"] >= ACT_P:
        return "Surge", f"{p['IT98']:.0%} chance of reaching very high"
    if p["IT90"] >= ACT_P:
        return "Act", f"{p['IT90']:.0%} chance of reaching high"
    if level == "Moderate":
        return ("Prepare", "moderate but falling") if falling else ("Act", "moderate now")
    if p["IT50"] >= PREPARE_P and (rising or p["IT50"] >= ACT_P):
        return "Prepare", f"forecast to rise, {p['IT50']:.0%} chance of reaching moderate"
    return "Monitor", "low and not heading up"


def assess(city: CityData, area: str, model: str = PRIMARY) -> dict:
    """One neighborhood's tier, why, and the numbers behind it."""
    now = float(city.latest()[area])
    f = city.rows(model, area).set_index("horizon")
    h_mid = 2 if 2 in f.index else int(f.index.min())
    h_max = int(f.index.max())
    mid, ahead = float(f.at[h_mid, "predicted"]), float(f.at[h_max, "predicted"])
    rising = now > 0 and mid > now * RISE
    falling = now > 0 and mid < now * FALL
    per_basis = {}
    for basis in ("city", "own"):
        its = city.severity_thresholds(area, basis)["its"]
        # The chance for the most likely forecast week. The chance of any week being
        # above is at least this; the model gives no joint forecast to say how much more.
        p = {k: float(city.exceed_prob(v, model=model, area=area).max()) for k, v in its.items()}
        level = city.level(area, now, basis) or "Low"
        tier, why = _tier(level, p, rising, falling)
        per_basis[basis] = {"tier": tier, "why": why, "level": level, "p": p, "its": its}
    pick = max(per_basis, key=lambda b: (TIERS.index(per_basis[b]["tier"]), b == "city"))
    tier = per_basis[pick]["tier"]
    return {"area": area, "tier": tier, "status": TIER_STATUS[tier], "basis": pick,
            "why": per_basis[pick]["why"], "now": now, "mid": mid, "h_mid": h_mid,
            "ahead": ahead, "h_max": h_max,
            "target_mid": pd.Timestamp(f.at[h_mid, "target_date"]),
            "change": (mid / now - 1) if now > 0 else np.nan,
            "bases": per_basis}


def actions(tier: str) -> list[tuple[str, bool]]:
    """Every action up to `tier`, highest tier first; True marks this tier's own.
    Read fresh each time, so an edited file shows on the next page build."""
    text = load_actions()
    upto = TIERS[:TIERS.index(tier) + 1]
    return [(a, t == tier) for t in reversed(upto) for a in text[t]]


def assess_all(city: CityData, model: str = PRIMARY) -> list[dict]:
    """Every neighborhood, most urgent first (ties: highest latest week)."""
    out = [assess(city, a, model) for a in city.areas]
    return sorted(out, key=lambda r: (-TIERS.index(r["tier"]), -r["now"]))


def live_check(city: CityData, model: str = PRIMARY) -> dict | None:
    """How the live forecasts have done this season: share of outcomes inside the
    95% range and average miss (forecast minus actual), per horizon."""
    s = city.live_scores
    if s is None or s.empty:
        return None
    s = s[(s["model"] == model) & s["actual"].notna()]
    if s.empty:
        return None
    g = s.assign(bias=s["predicted"] - s["actual"]).groupby("horizon")
    return {"weeks": int(s["origin_date"].nunique()),
            "covered95": g["covered95"].mean().to_dict(),
            "bias": g["bias"].mean().to_dict()}

