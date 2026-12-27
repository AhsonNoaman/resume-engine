"""Helpers shared by the adapters: option matching and generic filling."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

DECLINE_WORDS = ("decline", "prefer not", "do not wish", "don't wish", "not to answer", "not wish", "rather not",
                 "choose not", "self-identify", "self identify", "i don't want", "not specified", "prefer to self")
YES_WORDS = ("yes", "true", "i am", "i do")
NO_WORDS = ("no", "false", "i am not", "i do not", "i don't")


def norm(s: str) -> str:
    s = re.sub(r"\(.*?\)", " ", (s or "").lower())
    s = s.replace("&", " and ").replace("/", " ")
    return re.sub(r"[^a-z0-9+]+", " ", s).strip()


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


def is_yes(v) -> bool:
    return str(v).strip().lower() in ("yes", "y", "true")


def is_no(v) -> bool:
    return str(v).strip().lower() in ("no", "n", "false")


NEG_RX = re.compile(r"^(no\b|nope\b|not\b|never\b|none\b|neither\b|n$|false$|do not\b|don't\b|does not\b|cannot\b|can't\b|will not\b|won't\b)|"
                    r"\b(i (do not|don't|have not|haven't|am not|did not|didn't|was not|wasn't|would not|wouldn't|will not|won't|"
                    r"cannot|can't|have never|never|am no longer|no longer)|never (been|worked|held|had|applied)|"
                    r"not (currently|a|an|been|yet|interested|applicable|at all)\b|do not (accept|agree|consent|wish|want|require|need)|"
                    r"opt[- ]out|decline|disagree|unsubscribe|n/a|none of the above|no longer)\b", re.I)
POS_RX = re.compile(r"^(yes\b|y$|true$|yep\b|yeah\b)|"
                    r"\b(i (do|have|am|did|was|would|will|can|agree|consent|accept|acknowledge|confirm|understand|certify|currently)\b(?! not)|"
                    r"opt[- ]in|agree|accept|acknowledge|consent|confirm|certify|currently\b|i'?m (a |an |currently))", re.I)


def polarity(option: str) -> str | None:
    """'yes' or 'no' for an option worded as a sentence ("I have never worked at...", "Yes, I am"), None when unclear.
    Negation wins: "I have never" is a no although it starts with "I have"."""
    o = (option or "").strip()
    if not o:
        return None
    if NEG_RX.search(o):
        return "no"
    if POS_RX.search(o):
        return "yes"
    return None


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]

# The two countries the answers name, as lists spell them, plainest first.
US_NAMES = ["united states", "united states of america", "the united states", "the united states of america", "usa", "us",
            "u s", "u s a", "united states usa", "united states us"]
CANADA_NAMES = ["canada", "ca", "can"]
# Territories that sit next to "United States" in an alphabetical list ("United States Minor Outlying Islands" even comes
# before "United States of America"). A plain United States answer never lands on one.
TERRITORY_RX = re.compile(r"outlying|virgin islands|american samoa|mariana islands|\bguam\b|puerto rico", re.I)


def country_option(names: list[str], options: list[str]) -> str | None:
    """The option that is this country: its exact name wherever it sits in the list, else the shortest longer form of it
    ("United States of America (USA)", "United States +1"). Never a territory, never "outside the United States"."""
    normed = [(o, norm(o)) for o in options]
    for n in names:
        for o, no in normed:
            if no == n:
                return o
    near = [(o, no) for o, no in normed
            if any((len(n) > 3 and re.search(rf"\b{re.escape(n)}\b", no)) or no.startswith(n + " +") for n in names)
            and not TERRITORY_RX.search(o) and not re.search(r"\b(outside|not|non|other than|except|excluding)\b", no)]
    return min(near, key=lambda x: len(x[1]))[0] if near else None


def match_option(value, options: list[str]) -> str | None:
    """Pick the option that means `value`. Handles Yes/No, decline-to-answer,
    exact and fuzzy matches. Returns None when nothing is close enough."""
    if value is None or not options:
        return None
    if isinstance(value, bool):
        value = "Yes" if value else "No"
    v = str(value).strip()
    nv = norm(v)
    if not nv:
        return None
    # exact (normalised)
    for o in options:
        if norm(o) == nv:
            return o
    if nv in US_NAMES:   # plain United States, however the list spells it, and never one of its island territories
        o = country_option(US_NAMES, options)
        if o:
            return o
        options = [o for o in options if not TERRITORY_RX.search(o or "")]
        if not options:
            return None
    # month names against "Dec", "12", "12 - December"
    if nv in MONTHS:
        i = MONTHS.index(nv) + 1
        for o in options:
            no = norm(o)
            if no in (nv[:3], str(i), f"{i:02d}") or no.startswith((nv[:3] + " ", f"{i:02d} ", f"{i} ")):
                return o
    # yes / no families: the plain words first, then the same two answers worded as sentences ("I have not", "Never",
    # "Opt out", "I do not agree" / "I have", "Opt in", "I agree"). A Yes/No value is never matched by containment or
    # fuzziness against sentence options: that is how "No" once picked "I am currently working or have worked at...".
    if nv in ("yes", "y", "true", "no", "n", "false"):
        want = "no" if nv in ("no", "n", "false") else "yes"
        for o in options:
            no = norm(o)
            if want == "yes" and (no.startswith("yes") or no in ("y", "true")):
                return o
            if want == "no" and (no == "no" or no.startswith("no ") or no.startswith("no,") or no in ("n", "false")):
                return o
        pol = [(o, polarity(o)) for o in options]
        hits = [o for o, pl in pol if pl == want]
        if hits:
            return hits[0]
        others = [o for o, pl in pol if pl and pl != want]
        if len(options) == 2 and len(others) == 1:   # two answers, one clearly the opposite: the other one
            return next(o for o in options if o != others[0])
        return None
    # decline / prefer not to say
    if any(w in v.lower() for w in DECLINE_WORDS):
        hits = [o for o in options if any(w in o.lower() for w in DECLINE_WORDS)]
        hits = [o for o in hits if "describe" not in o.lower() or re.search(r"\b(not|decline)\b", o, re.I)]   # "I prefer to self-describe" is an answer
        if hits:
            return hits[0]
    # containment either way (long option names like "Bachelor's Degree (BA, BS)")
    cands = [o for o in options if nv in norm(o) or (norm(o) and norm(o) in nv and len(norm(o)) >= 4)]
    if len(cands) == 1:
        return cands[0]
    if cands:
        cands.sort(key=lambda o: -similarity(o, v))
        if similarity(cands[0], v) >= 0.5:
            return cands[0]
    # fuzzy
    best = max(options, key=lambda o: similarity(o, v))
    return best if similarity(best, v) >= 0.82 else None


REGION_NAMES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
                "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
                "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
                "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
                "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
                "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
                "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
                "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
                "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
                "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia", "ON": "Ontario", "BC": "British Columbia",
                "QC": "Quebec", "AB": "Alberta", "MB": "Manitoba", "SK": "Saskatchewan", "NS": "Nova Scotia",
                "NB": "New Brunswick", "NL": "Newfoundland and Labrador", "PE": "Prince Edward Island"}
CANADA_CODES = {"ON", "BC", "QC", "AB", "MB", "SK", "NS", "NB", "NL", "PE"}


def split_place(text: str) -> tuple[str, str, str]:
    """'Waterloo, Ontario, Canada' or 'New York, NY' -> (city, region in full, country in full)."""
    parts = [p.strip() for p in (text or "").split(",") if p.strip()]
    city = parts[0] if parts else ""
    region = parts[1] if len(parts) > 1 else ""
    country = parts[2] if len(parts) > 2 else ""
    code = region_code(region)
    if code:
        region = REGION_NAMES[code]
        country = country or ("Canada" if code in CANADA_CODES else "United States")
    elif len(parts) == 2:   # "Paris, France"
        region, country = "", region
    if norm(country) in US_NAMES:
        country = "United States"
    elif norm(country) in CANADA_NAMES:
        country = "Canada"
    return city, region, country


def region_code(region: str) -> str:
    """'Ontario' or 'ON' -> 'ON'; '' when it is no state or province."""
    r = (region or "").strip()
    if r.upper() in REGION_NAMES:
        return r.upper()
    return next((k for k, v in REGION_NAMES.items() if v.lower() == r.lower()), "")


def match_place(value: str, options: list[str]) -> str | None:
    """'Austin, TX' against a geocoder's suggestions ('Austin, Texas, United States', 'Austin, Minnesota, ...'):
    the suggestion for that city in that state, else that city in the US or Canada, else the first with that city."""
    m = re.match(r"^\s*([^,]+?)\s*(?:,\s*([A-Za-z .]+?))?\s*(?:,\s*(.+))?$", value or "")
    if not m or not options:
        return None
    city, region = m.group(1).strip(), (m.group(2) or "").strip()
    region_full = REGION_NAMES.get(region.upper(), region)
    nc, code = norm(city), region_code(region).lower()
    cands = [o for o in options if norm(o) == nc or norm(o).startswith(nc + " ")]
    if not cands:
        return None
    if region_full:   # the state or province in full, else its two letters ("Waterloo, ON, Canada")
        exact = [o for o in cands if norm(region_full) in norm(o)]
        if not exact and code:
            exact = [o for o in cands if re.search(rf"\b{code}\b", norm(o)[len(nc):])]
        if exact:
            return exact[0]
    here = [o for o in cands if re.search(r"united states|canada", o, re.I)]
    return (here or cands)[0]


def pick_country(country: str, options: list[str]) -> str | None:
    """The option for a country. United States is always the plain country, never its outlying islands."""
    key = norm(country)
    for names in (US_NAMES, CANADA_NAMES):
        if key in names:
            return country_option(names, options)
    return match_option(country, options)


def pick_shown(value, options: list[str]) -> str | None:
    """The option to press in a list a search has just narrowed: the one that means `value`, else the only one left. An
    island territory left alone by a search for "United States" is not the United States."""
    pick = match_option(value, options)
    if pick is None and len(options) == 1 and not (norm(str(value)) in US_NAMES and TERRITORY_RX.search(options[0])):
        pick = options[0]
    return pick


def month_name(m: int) -> str:
    return ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
            "November", "December"][m - 1]


def parse_month_year(text: str) -> tuple[int, int] | None:
    """'Dec 2027' / 'December 2027' / '2027-12' -> (12, 2027)."""
    t = (text or "").strip()
    m = re.match(r"^([A-Za-z]+)\.?\s+(\d{4})$", t)
    if m:
        for i in range(12):
            if month_name(i + 1).lower().startswith(m.group(1).lower()[:3]):
                return i + 1, int(m.group(2))
    m = re.match(r"^(\d{4})-(\d{1,2})", t)
    if m:
        return int(m.group(2)), int(m.group(1))
    return None


def phone_digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")


def strip_prose(value) -> str:
    """answers.yaml may hold prose notes; only short plain values are typed into forms."""
    if value is None:
        return ""
    v = str(value).strip()
    return "" if v == "SET_ME" else v
