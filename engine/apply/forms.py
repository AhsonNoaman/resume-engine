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


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]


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
    # month names against "Dec", "12", "12 - December"
    if nv in MONTHS:
        i = MONTHS.index(nv) + 1
        for o in options:
            no = norm(o)
            if no in (nv[:3], str(i), f"{i:02d}") or no.startswith((nv[:3] + " ", f"{i:02d} ", f"{i} ")):
                return o
    # yes / no families
    if nv in ("yes", "y", "true"):
        for o in options:
            if norm(o).startswith("yes") or norm(o) in ("y", "true"):
                return o
    if nv in ("no", "n", "false"):
        for o in options:
            if norm(o) == "no" or norm(o).startswith("no ") or norm(o).startswith("no,") or norm(o) in ("n", "false"):
                return o
    # the same two answers worded as sentences: "I have not", "Never", "Opt out", "I do not agree" / "I have", "Opt in", "I agree"
    if nv in ("yes", "y", "true", "no", "n", "false"):
        want_no = nv in ("no", "n", "false")
        NO_RX = re.compile(r"^(no\b|not\b|never\b|none\b|neither\b|i (do not|don't|have not|haven't|am not|did not|was not|would not|wouldn't)\b|"
                           r"opt out|decline|disagree|i do not (agree|consent|wish)|unsubscribe|not applicable|n/a$)", re.I)
        YES_RX = re.compile(r"^(yes\b|y$|true$|i (do|have|am|did|was|would|agree|consent|accept|acknowledge|confirm)\b(?! not)|"
                            r"opt in|agree|accept|acknowledge|consent|confirm|currently\b|i'?m (a |an |currently))", re.I)
        rx = NO_RX if want_no else YES_RX
        hits = [o for o in options if rx.search(o.strip())]
        if len(hits) == 1 or (hits and len(options) == 2):
            return hits[0]
    # decline / prefer not to say
    if any(w in v.lower() for w in DECLINE_WORDS):
        for o in options:
            if any(w in o.lower() for w in DECLINE_WORDS):
                return o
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


def pick_country(country: str, options: list[str]) -> str | None:
    aliases = {"united states": ["united states", "united states of america", "usa", "us"],
               "canada": ["canada", "ca"]}
    key = norm(country)
    for canon, names in aliases.items():
        if key in names:
            for o in options:
                if norm(o) in names or norm(o).startswith(canon):
                    return o
    return match_option(country, options)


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
