"""Versioned news weights and route A calculations."""
import math

from .align import timestamp
from .extract import BODY_WEIGHT, SOURCE_WEIGHT

VERSION = "route-a-3"
PARAMETERS = {"a1": .65, "a2": 1.4, "beta": 1.6, "epsilon": 1e-8, "sigma0": .02}
IMPACT = {"contract": (.90, 24), "earnings": (.95, 36), "dividend": (.45, 72), "buyback": (.75, 24),
          "reduction": (.8, 24), "regulation": (.95, 18), "cost": (.65, 8), "notice": (.10, 4)}


def enrich(event, anchor_ts):
    _, half_life = IMPACT.get(event["type"], (.65, 48))
    intensity = event.get("impact_strength")
    if intensity is None:
        intensity = IMPACT.get(event["type"], (.65, 48))[0]
    age = max(0, (timestamp(anchor_ts) - timestamp(event["published_at"])).total_seconds() / 3600)
    relevance = event.get("relevance", 1.0)
    confidence = event.get("confidence", .75 if event["stage"] == "proposed" else .9)
    source = SOURCE_WEIGHT[event["source"]]
    body = BODY_WEIGHT[event["body_kind"]]
    quality = source * body * relevance * confidence
    decay = 2 ** (-age / half_life)
    return {**event, "source_weight": source, "body_weight": body, "relevance": relevance,
            "confidence": confidence, "intensity": intensity, "half_life_hours": half_life,
            "age_hours": age, "quality": quality, "decay": decay, "effective_weight": quality * intensity * decay}


def aggregate(events):
    total = sum(event["effective_weight"] for event in events)
    scored = [event for event in events if event["sentiment"] is not None]
    scored_total = sum(event["effective_weight"] for event in scored)
    net = sum(event["effective_weight"] * event["sentiment"] for event in scored)
    absolute = sum(event["effective_weight"] * abs(event["sentiment"]) for event in scored)
    return {"S": net / scored_total if scored_total else None, "I": -math.expm1(-total),
            "D": 1 - abs(net) / absolute if absolute else 0 if total else None,
            "total_weight": total, "net_weight": net, "absolute_weight": absolute,
            "positive_share": sum(event["sentiment"] > 0 for event in scored) / len(scored) if scored else None}


def sigmoid(value):
    return 1 / (1 + math.exp(-max(-709, min(709, value))))


def fuse(kit, news, horizon):
    a = PARAMETERS
    z_in = a["a1"] * kit["mu"] / (kit["sigma"] * math.sqrt(horizon) + a["epsilon"]) + a["a2"] * (kit["p_kit"] - .5)
    z_ext = a["beta"] * news["S"] * news["I"] / (1 + news["D"]) if news["S"] is not None else 0.0
    gate = 1 / (1 + kit["sigma"] / a["sigma0"])
    baseline, fused = sigmoid(gate * z_in), sigmoid(gate * (z_in + z_ext))
    quadrant = ("no_news" if news["S"] is None else "neutral" if not news["S"] or not z_in
                else ("market_up" if z_in > 0 else "market_down") + ("_news_up" if news["S"] > 0 else "_news_down"))
    return {**news, "z_in": z_in, "z_ext": z_ext, "gate": gate, "p0": baseline, "p": fused,
            "news_pp": 100 * (fused - baseline), "sentiment": 100 * (2 * fused - 1),
            "quadrant": quadrant, "parameters": dict(a), "version": VERSION, "calibrated": False}
