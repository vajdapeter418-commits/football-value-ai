"""Offline AsianOdds alert quality filter. No fetching, credentials, or betting actions."""
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
import unicodedata

VERSION = "fake-drop-v1"
MAX_AGE = timedelta(minutes=10)
CROSS_SKEW = timedelta(minutes=5)
REVERSAL_WINDOW = timedelta(minutes=90)
MIN_DROP = 0.05
MIN_PROB_SHIFT = 0.04
SOURCES = ("TotalCorner", "OddsPortal", "TippmixPro")
MONTHS = dict(zip("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), range(1, 13)))


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Időbélyeghez időzóna kell (ISO 8601).")
    return value.astimezone(timezone.utc)


def key(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def clean(value):
    # Only remove leading message icons; never fuzzy-match teams or swap home/away.
    value = value.strip()
    while value and not value[0].isalnum():
        value = value[1:].lstrip()
    return value


@dataclass(frozen=True)
class Quote:
    line: float
    over: float
    under: float

    def __post_init__(self):
        if not (math.isfinite(self.line) and 0 <= self.line <= 15
                and self.line * 4 == round(self.line * 4)):
            raise ValueError("Érvénytelen gólvonal.")
        if not all(math.isfinite(x) and 1 < x <= 100 for x in (self.over, self.under)):
            raise ValueError("Érvénytelen decimális odds.")

    @property
    def p_over(self):
        # Only an unambiguous binary 2.5 market (no refund/half settlement).
        if self.line != 2.5:
            raise ValueError("Csak azonos, 2,5-ös bináris piacra érvényes.")
        return (1 / self.over) / (1 / self.over + 1 / self.under)


@dataclass(frozen=True)
class Alert:
    home: str
    away: str
    league: str
    kickoff: datetime
    observed: datetime
    minutes: int
    before: Quote
    after: Quote
    full_time_confirmed: bool = False
    source_reference: str = ""

    @property
    def fixture(self):
        return (key(self.home), key(self.away), key(self.league), utc(self.kickoff).isoformat())

    @property
    def previous_time(self):
        return utc(self.observed) - timedelta(minutes=self.minutes)

    @property
    def fingerprint(self):
        payload = [self.fixture, utc(self.observed).isoformat(), self.minutes,
                   asdict(self.before), asdict(self.after)]
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Comparison:
    # Manually transcribed observation pair, NOT a provider connection.
    source: str
    reference: str
    bookmaker: str
    fixture: tuple
    before_at: datetime
    after_at: datetime
    before: Quote
    after: Quote
    verified: bool


NUMBER = r"\d+(?:[.,]\d+)?"
MARK = r"[🔴🔵🟢⚪🟡🔻🔺⬆⬇↑↓️]*"
ROW = re.compile(r"^(Was|Now)\s+(" + NUMBER + ")" + MARK + r"\s+("
                 + NUMBER + ")" + MARK + r"\s+(" + NUMBER + ")" + MARK + r"$", re.I)
HEADER = re.compile(r"^Line\s+O\s+U$", re.I)
DATE = re.compile(r"^(\d{1,2})\s+([A-Za-z]{3})\s+(\d{2}):(\d{2})\s+UTC$", re.I)
MATCH = re.compile(r"^(.+?)\s+vs\.?\s+(.+)$", re.I)


def parse_alert(raw, observed, *, full_time_confirmed=False, source_reference=""):
    """Read one Telegram text, with the original post time (not paste time).
    User attestation is required for the period; no headline percentages are trusted.
    """
    observed = utc(observed)
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 16000:
        raise ValueError("Egy teljes, legfeljebb 16 000 karakteres üzenet szükséges.")
    lines = [clean(x) for x in raw.splitlines() if x.strip()]
    matches = [(i, MATCH.fullmatch(x)) for i, x in enumerate(lines) if MATCH.fullmatch(x)]
    if len(matches) != 1:
        raise ValueError("Pontosan egy azonosítható mérkőzés szükséges.")
    i, match = matches[0]
    home, away = (x.strip() for x in match.groups())
    if not home or not away or key(home) == key(away):
        raise ValueError("Érvénytelen csapatnevek.")
    if i + 2 >= len(lines) or not lines[i+1] or DATE.fullmatch(lines[i+1]):
        raise ValueError("Hiányzik a bajnokság.")
    league = lines[i+1]
    d = DATE.fullmatch(lines[i+2])
    if not d:
        raise ValueError("Hiányzó vagy nem UTC kezdési idő.")
    day, month, hour, minute = d.groups()
    if month.title() not in MONTHS:
        raise ValueError("Ismeretlen hónap.")
    possible = []
    for year in (observed.year - 1, observed.year, observed.year + 1):
        try:
            t = datetime(year, MONTHS[month.title()], int(day), int(hour), int(minute), tzinfo=timezone.utc)
            if timedelta(0) < t - observed <= timedelta(days=7):
                possible.append(t)
        except ValueError:
            pass
    if len(possible) != 1:
        raise ValueError("A kezdés nem egyértelmű, már elmúlt vagy több mint 7 napra van.")
    durations = [re.fullmatch(r"last\s+(\d+)\s+min(?:s|utes?)?", x, re.I) for x in lines]
    durations = [x for x in durations if x]
    if len(durations) != 1 or not 1 <= int(durations[0][1]) <= 60:
        raise ValueError("Hiányzó vagy nem támogatott (1–60 perces) változási időablak.")
    headers = [i for i, x in enumerate(lines) if HEADER.fullmatch(x)]
    if len(headers) != 1:
        raise ValueError("Nem található egyetlen teljes Line O U blokk.")
    rows = [x for x in lines[headers[0]+1:] if x]
    if len(rows) < 2:
        raise ValueError("Hiányzó Was/Now odds-pár.")
    parsed = [ROW.fullmatch(x) for x in rows[:2]]
    if not all(parsed) or [p[1].lower() for p in parsed] != ["was", "now"]:
        raise ValueError("A két teljes Was és Now sor szükséges.")
    quotes = [Quote(*(float(x.replace(",", ".")) for x in p.groups()[1:])) for p in parsed]
    if any(ROW.fullmatch(x) for x in rows[2:]):
        raise ValueError("Több oddsblokk, nem egyértelmű üzenet.")
    return Alert(home, away, league, possible[0], observed, int(durations[0][1]),
                 *quotes, full_time_confirmed=bool(full_time_confirmed),
                 source_reference=source_reference.strip())


def move(before, after):
    """Report exact 2.5 movements, not a goal forecast."""
    if before.line != 2.5 or after.line != 2.5:
        return None
    d = after.p_over - before.p_over
    return {"over_drop": (before.over-after.over)/before.over,
            "under_drop": (before.under-after.under)/before.under,
            "p_over_before": before.p_over, "p_over_after": after.p_over,
            "p_over_delta": d}


def directional(m):
    if m is None:
        return None
    if m["over_drop"] >= MIN_DROP and m["under_drop"] < 0 and m["p_over_delta"] >= MIN_PROB_SHIFT:
        return "over"
    if m["under_drop"] >= MIN_DROP and m["over_drop"] < 0 and m["p_over_delta"] <= -MIN_PROB_SHIFT:
        return "under"
    return None


def reverses(alert, history):
    for previous in history:
        if previous.fixture != alert.fixture:
            continue
        elapsed = utc(alert.observed) - utc(previous.observed)
        if not timedelta(0) < elapsed <= REVERSAL_WINDOW:
            continue
        if previous.before.line != previous.after.line:
            if alert.before.line == previous.after.line and alert.after.line == previous.before.line:
                return True
        pm, am = move(previous.before, previous.after), move(alert.before, alert.after)
        pd, ad = directional(pm), directional(am)
        if pd and ad and pd != ad and abs(am["p_over_after"] - pm["p_over_before"]) <= 0.02:
            return True
    return False


def compare(alert, comp, as_of, direction):
    """Return a reject reason or None; secondary provider may share upstream feeds."""
    if comp.source not in SOURCES or not comp.verified or not comp.reference.strip() or not comp.bookmaker.strip():
        return "Forrás, iroda vagy ellenőrzés hiányzik."
    if comp.fixture != alert.fixture:
        return "Nem pontosan ugyanaz a mérkőzés."
    try:
        start, end = utc(comp.before_at), utc(comp.after_at)
    except (ValueError,TypeError):
        return "Érvénytelen időbélyeg."
    if not start < end <= as_of or end >= utc(alert.kickoff):
        return "Időrendhiba, jövőbeli vagy élő adat."
    if abs(start-alert.previous_time) > CROSS_SKEW or abs(end-utc(alert.observed)) > CROSS_SKEW:
        return "Nem azonos időablak."
    if directional(move(comp.before, comp.after)) != direction:
        return "Nem azonos irányú, érdemi és összevethető 2,5-ös mozgás."
    return None


def evaluate(alert, *, as_of, history=(), comparisons=(), review_existing=False):
    as_of = utc(as_of)
    observed = utc(alert.observed)
    kickoff = utc(alert.kickoff)
    m = move(alert.before, alert.after)
    direction = directional(m)
    result = {"version": VERSION, "fixture": alert.fixture, "observed": observed.isoformat(),
              "fingerprint": alert.fingerprint, "before": asdict(alert.before),
              "after": asdict(alert.after), "movement": m, "direction": direction,
              "flags": [], "confirmed_sources": [], "comparison_errors": [],
              "status": "UNCONFIRMED", "api_credits": 0}
    flags = result["flags"]
    if observed > as_of or as_of >= kickoff:
        flags.append("INVALID_PREMATCH_TIME")
    if not alert.full_time_confirmed or not alert.source_reference:
        flags.append("MARKET_OR_SOURCE_UNVERIFIED")
    if as_of - observed > MAX_AGE:
        flags.append("STALE")
    if kickoff - observed > timedelta(hours=1):
        flags.append("OUTSIDE_LAST_HOUR")
    if alert.before.line != alert.after.line:
        flags.append("LINE_SHIFT")
        if abs(alert.after.line - alert.before.line) >= 0.75:
            flags.append("LARGE_LINE_SHIFT")
    elif m is None:
        flags.append("OTHER_LINE")
    elif m["over_drop"] > 0 and m["under_drop"] > 0:
        flags.append("BOTH_ODDS_SHORTEN")
    if reverses(alert, [x for x in history if utc(x.observed) <= as_of]):
        flags.append("REVERSAL")
    duplicate = any(x.fingerprint == alert.fingerprint for x in history)
    if duplicate:
        flags.append("REVIEW_EXISTING" if review_existing else "DUPLICATE")
    if "DUPLICATE" in flags:
        result["status"] = "DUPLICATE"
    elif "INVALID_PREMATCH_TIME" in flags or "MARKET_OR_SOURCE_UNVERIFIED" in flags:
        result["status"] = "INSUFFICIENT"
    elif "REVERSAL" in flags or "LARGE_LINE_SHIFT" in flags or "BOTH_ODDS_SHORTEN" in flags:
        result["status"] = "ANOMALY"
    elif m is None:
        result["status"] = "NON_COMPARABLE"
    elif "STALE" in flags or "OUTSIDE_LAST_HOUR" in flags:
        result["status"] = "OUT_OF_WINDOW"
    elif not direction:
        result["status"] = "NO_SIGNAL"
    else:
        for comp in comparisons:
            reason = compare(alert, comp, as_of, direction)
            if reason:
                result["comparison_errors"].append({"source": comp.source, "reason": reason})
            elif comp.source not in result["confirmed_sources"]:
                result["confirmed_sources"].append(comp.source)
        if result["confirmed_sources"]:
            result["status"] = "CROSS_SOURCE"
    return result
