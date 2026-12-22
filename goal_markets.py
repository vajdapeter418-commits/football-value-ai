"""Regulation-time goal probabilities from the unchanged independent Poisson model."""
import math

LINES = (1.5, 2.5, 3.5, 4.5)
MARKETS = tuple(f"{line:g} gól felett" for line in LINES) + ("Mindkét csapat szerez gólt",)


def probabilities(home, away):
    if not all(math.isfinite(x) and 0 < x <= 20 for x in (home, away)):
        raise ValueError("Érvénytelen gólátlag.")
    total = home + away
    term = math.exp(-total)
    cdf = term
    result = {}
    for k in range(1, int(max(LINES)) + 1):
        term *= total / k
        cdf += term
        if k + .5 in LINES:
            result[f"{k + .5:g} gól felett"] = max(0., min(1., 1 - cdf))
    result[MARKETS[-1]] = (-math.expm1(-home)) * (-math.expm1(-away))
    return result


def outcomes(home, away):
    return {**{f"{line:g} gól felett": int(home + away > line) for line in LINES},
            MARKETS[-1]: int(home > 0 and away > 0)}


def display_rows(home, away):
    probs = probabilities(home, away)
    return [{"Piac": f"{line:g} gól", "Felett (%)": round(100 * probs[f"{line:g} gól felett"], 1),
             "Alatt (%)": round(100 * (1 - probs[f"{line:g} gól felett"]), 1)}
            for line in LINES]


def chronological_backtest(matches, estimate):
    """Same date cutoff and sample gate as the legacy backtest; no odds required."""
    rows = []
    skipped = 0
    for day in sorted({m[4] for m in matches}):
        past = [m for m in matches if m[4] < day]
        today = [m for m in matches if m[4] == day]
        if len(past) < 60:
            skipped += len(today)
            continue
        past_labels = [outcomes(m[2], m[3]) for m in past]
        baseline = {key: (1 + sum(y[key] for y in past_labels)) / (len(past) + 2) for key in MARKETS}
        for match in today:
            h, a, hg, ag, _ = match
            if sum(m[0] == h for m in past) < 3 or sum(m[1] == a for m in past) < 3:
                skipped += 1
                continue
            try:
                _, lh, la, *_ = estimate(past, h, a)
                probs = probabilities(lh, la)
            except ValueError:
                skipped += 1
                continue
            rows.append({"date": day, "home": h, "away": a, "probs": probs,
                         "baseline": baseline.copy(), "actual": outcomes(hg, ag)})
    return rows, skipped


def summarize(rows):
    if not rows:
        return []
    return [{"Piac": key, "Átlagos becslés (%)": round(100 * sum(r["probs"][key] for r in rows) / len(rows), 1),
             "Tényleges gyakoriság (%)": round(100 * sum(r["actual"][key] for r in rows) / len(rows), 1),
             "Modell Brier": round(sum((r["probs"][key] - r["actual"][key])**2 for r in rows) / len(rows), 4),
             "Liga Brier": round(sum((r["baseline"][key] - r["actual"][key])**2 for r in rows) / len(rows), 4)}
            for key in MARKETS]
