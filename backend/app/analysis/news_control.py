"""Bounded ODE velocity correction for the offline KiT research route."""
import math


def matrix(events, horizon, strength):
    if not 0 <= strength <= 1:
        raise ValueError("control strength must be between 0 and 1")
    rows = []
    for step in range(horizon):
        gap = body = up = down = volume = 0.0
        for event in events:
            weight = event["effective_weight"] * 2 ** (-24 * step / event["half_life_hours"])
            direction = event["sentiment"] * weight
            gap += direction if step == 0 and event.get("affects_next_session") else 0
            body += direction
            up += max(0, direction)
            down += max(0, -direction)
            volume += weight
        overlap = min(up, down)
        rows.append([strength * math.tanh(value) for value in (gap, body, overlap, overlap, volume)])
    return rows


def compare(baseline, controlled, anchor_close):
    from .kit_adapter import summarize

    def metrics(paths):
        summary = summarize(paths, anchor_close)
        q = summary["terminal_returns"]
        return {"up_share": summary["p_kit"],
                "first_gap": sum(path[0][0] / anchor_close - 1 for path in paths) / len(paths),
                "terminal_width": q["q95"] - q["q05"]}

    return {"baseline": metrics(baseline), "controlled": metrics(controlled),
            "max_abs_difference": max(abs(x - y) for p, q in zip(baseline, controlled)
                                      for a, b in zip(p, q) for x, y in zip(a, b))}
