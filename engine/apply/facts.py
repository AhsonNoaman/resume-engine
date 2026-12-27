"""What the posting and the experience file say, for the answers that must rest on something written down:

    posted_pay(text)       the pay range a posting gives, for a salary question that insists ("the midpoint")
    skill_answer(label)    whether a question about a skill is settled by bank.yaml: True, False or None (it is not)
    dates_in(label)        the months a question names ("between December 2027 and June 2028")

Nothing here guesses: when the text does not say, the answer is None and the form waits for you.
"""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .forms import norm

ROOT = Path(__file__).resolve().parent.parent.parent

# ------------------------------------------------------------------ pay
PER_YEAR = {"hour": 2080, "week": 52, "month": 12, "year": 1}
PLAUSIBLE = {"hour": (7, 300), "week": (300, 9000), "month": (1000, 40000), "year": (15000, 900000)}
_UNIT_WORDS = {"hour": r"hour(?:ly)?|hr|hrs", "week": r"week(?:ly)?|wk", "month": r"month(?:ly)?|mo", "year": r"year(?:ly)?|yr|annum|annual(?:ly)?|p\.?a"}
_ANY_UNIT = "|".join(_UNIT_WORDS.values())
_FIG_RX = re.compile(r"(?P<cur>(?:US|CA|CAD|USD|C|A)?\s?\$|\bUSD\b|\bCAD\b)?\s?(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)(?P<k>\s?[kK]\b)?")
_BETWEEN_RX = re.compile(rf"^\s*(?:USD|CAD)?\s*(?:(?:/|per|an?)\s*(?P<u>{_ANY_UNIT})\b\.?)?\s*(?:-|\u2013|\u2014|to|and|through)\s*$", re.I)
_AFTER_RX = re.compile(rf"^\s*(?:USD|CAD)?\s*[(\[]?\s*(?:/|per|an?|each)?\s*(?P<u>{_ANY_UNIT})\b", re.I)
_PAY_WORD_RX = re.compile(r"salar|\bpay\b|\bpaid\b|compensat|\bwages?\b|\brates?\b|\brange\b|\bbase\b|\bearn", re.I)
_BIG_RX = re.compile(r"^\s?(?:million|billion|trillion|mm?\b|bn?\b|t\b|\+? ?(?:million|billion))", re.I)
_NOT_PAY_BEFORE_RX = re.compile(r"(?:sign[- ]?(?:on|ing)|relocation|housing|bonus|equity|stipend|reimburs\w*|401\(?k|per diem|allowance|scholarship|raised|"
                                r"funding|assets|revenue|valuation|\barr\b|series [a-k]|prize|budget|grants?|credits?|invest\w*|savings)\b[^.\n]{0,28}$", re.I)
_NOT_PAY_AFTER_RX = re.compile(r"^\s*(?:USD|CAD)?\s*(?:in |as |for )?(?:an? |the )?(?:sign[- ]?(?:on|ing)|relocation|housing|equity|bonus|stipend|scholarship|"
                               r"annual bonus|funding|in assets)", re.I)


@dataclass(frozen=True)
class Pay:
    low: float
    high: float
    unit: str = ""     # hour | week | month | year | "" when the posting does not say

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2

    def per(self, unit: str) -> float:
        """The midpoint for another period ("annual" asked, hourly posted: 2,080 hours)."""
        if not unit or not self.unit or unit == self.unit:
            return self.mid
        return self.mid * PER_YEAR[self.unit] / PER_YEAR[unit]

    def text(self) -> str:
        cents = self.unit == "hour" and abs(self.mid - round(self.mid)) > 0.004
        return f"${self.mid:,.2f}" + (f" per {self.unit}" if self.unit else "") if cents else \
            f"${self.mid:,.0f}" + (f" per {self.unit}" if self.unit else "")


def unit_of(text: str) -> str:
    """The pay period a few words name: 'hour', 'year'..., '' when none or more than one."""
    found = [u for u, rx in _UNIT_WORDS.items() if re.search(rf"\b(?:{rx})\b", text or "", re.I)]
    return found[0] if len(found) == 1 else ""


def _by_size(low: float, high: float) -> str:
    return "hour" if high <= 250 else "year" if low >= 15000 else ""


def posted_pay(text: str, near: str = "") -> Pay | None:
    """The pay a posting states: a range, else one figure with its period ("$25 per hour"). With several (one per city),
    the one next to `near`, else the first. None when it states none: sums that are not pay are left out."""
    t = re.sub(r"[ \t\u00a0]+", " ", text or "")
    figs = []
    for m in _FIG_RX.finditer(t):
        if _BIG_RX.match(t[m.end():m.end() + 12]):
            continue
        v = float(m.group("n").replace(",", "")) * (1000 if m.group("k") else 1)
        figs.append((v, bool(m.group("cur")), bool(m.group("k")), m.start(), m.end()))
    found: list[tuple[int, int, Pay]] = []

    def add(low: float, high: float, between: str, start: int, end: int, ranged: bool) -> None:
        before, after = t[max(0, start - 160):start], t[end:end + 60]
        if _NOT_PAY_BEFORE_RX.search(before[-60:]) or _NOT_PAY_AFTER_RX.match(after):
            return
        m = _AFTER_RX.match(after)
        unit = unit_of(m.group("u")) if m else unit_of(between)
        explicit = bool(unit)
        if not unit:
            unit = unit_of(before[-90:]) or unit_of(after[:40]) or _by_size(low, high)
        if not explicit and not _PAY_WORD_RX.search(before + " " + after):
            return
        if not ranged and not explicit and not re.search(r"(salar|pay|compensation|wage)\w*[^.\n]{0,20}$", before, re.I):
            return
        if unit:
            lo, hi = PLAUSIBLE[unit]
            if not (lo <= low and high <= hi):
                unit = _by_size(low, high)
                if not unit or not (PLAUSIBLE[unit][0] <= low and high <= PLAUSIBLE[unit][1]):
                    return
        elif low < 500:
            return
        found.append((start, end, Pay(low, high, unit)))

    i = 0
    while i < len(figs):
        v, cur, k, s, e = figs[i]
        if i + 1 < len(figs):
            v2, cur2, k2, s2, e2 = figs[i + 1]
            m = _BETWEEN_RX.match(t[e:s2])
            if m and (cur or cur2):
                if k2 and not k and v < 1000:   # "$120-150K"
                    v *= 1000
                if v <= v2 <= v * 4:
                    add(v, v2, m.group("u") or "", s, e2, True)
                    i += 2
                    continue
        if cur:
            add(v, v, "", s, e, False)
        i += 1
    if not found:
        return None
    ranges = [x for x in found if x[2].low != x[2].high] or found
    place = [w for w in re.split(r",\s*", near or "") if len(w) > 2]
    for start, end, pay in ranges:
        if place and len(ranges) > 1 and re.search(re.escape(place[0]), t[max(0, start - 120):end + 60], re.I):
            return pay
    return ranges[0][2]


def option_range(option: str) -> tuple[float, float] | None:
    """The money an option covers: '$50,000 - $60,000' -> (50000, 60000), 'Under $40k' -> (0, 40000), '$100k+' -> (100000, inf)."""
    nums = [float(m.group("n").replace(",", "")) * (1000 if m.group("k") else 1) for m in _FIG_RX.finditer(option or "")]
    if not nums:
        return None
    if len(nums) >= 2:
        low, high = nums[0], nums[1]
        if low < 1000 <= high and re.search(r"k\b", option, re.I):
            low *= 1000
        return (low, high)
    if re.search(r"under|less than|below|up to|fewer", option, re.I):
        return (0, nums[0])
    if re.search(r"\+|over|more than|above|or more|and up|at least", option, re.I):
        return (nums[0], float("inf"))
    return (nums[0], nums[0])


# ------------------------------------------------------------------ skills
# Other names for what bank.yaml lists, never a new skill.
_SAME = {"ms excel": "excel", "microsoft excel": "excel", "spreadsheets": "excel", "google sheets": "excel",
         "artificial intelligence": "ai", "generative ai": "ai", "gen ai": "ai", "ai tools": "ai", "llms": "ai", "large language models": "ai",
         "financial modelling": "financial modeling", "kpi reporting": "p and l and kpi reporting", "ab testing": "a b testing",
         "product requirements": "prds", "prd writing": "prds", "road mapping": "roadmaps", "roadmapping": "roadmaps",
         "product roadmaps": "roadmaps", "data analysis": "sql", "data analytics": "sql", "database queries": "sql"}
_FILLER = re.compile(r"\b(tools?|software|skills?|concepts?|programming|queries|language|languages|basic|advanced|intermediate|strong|the|your|any|"
                     r"related|similar|various|modern|using|use|of|for|with|in|platforms?|applications?|technolog(y|ies))\b")
_OBJECT_RX = re.compile(r"(?:experienced?|proficien(?:t|cy)|fluen(?:t|cy)|skilled|familiar(?:ity)?|knowledge(?:able)?|comfortable|expertise|background|worked|trained|"
                        r"skills?|confident|competent)(?: are you| do you feel| level)?(?: working| level)? (?:with|in|of|using|on|about)\s+(?P<o>.+)", re.I)
_BEFORE_RX = re.compile(r"\b(?:your|have|any|strong|some)\s+(?:overall |current |level of )?(?P<o>[A-Za-z0-9+#./&-]+(?: [A-Za-z0-9+#./&-]+){0,2})\s+"
                        r"(?:proficiency|skills?|skill level|knowledge|expertise|experience|abilit(?:y|ies))\b", re.I)
_CUT_RX = re.compile(r"[?.;:(]|\b(?:including|such as|e\.g|or similar|for this|to (?:perform|do|support)|and concepts?|concepts?|within|at a|during|gained|"
                     r"on a scale|through|from|that|which|where)\b", re.I)


@functools.lru_cache(maxsize=1)
def saved_skills() -> frozenset[str]:
    """Every skill bank.yaml lists, normalised: the skills lines (not the interests), the certifications and the tools
    named there. Sentences are left out: words inside them are not skills the applicant claims."""
    bank = yaml.safe_load((ROOT / "bank.yaml").read_text())
    out: set[str] = set()
    for name, line in (bank.get("skills") or {}).items():
        if name.lower() == "interests":
            continue
        for part in re.split(r"[,;()]", str(line)):
            p = norm(part)
            if p and len(p.split()) <= 5:
                out.add(p)
        if name.upper() == "AI":
            out |= {"ai", "llm", "claude", "claude code", "cursor"}
    for r in bank.get("roles") or []:   # the work itself: "Product Manager Intern" is product management
        t = norm(r.get("title") or "")
        if "product manager" in t:
            out |= {"product management", "product"}
        if "strategy" in t and "operations" in t:
            out |= {"strategy", "operations", "strategy and operations", "business operations"}
        if "finance" in t:
            out |= {"finance"}
    return frozenset(out)


@functools.lru_cache(maxsize=1)
def ai_line() -> str:
    """bank.yaml's AI skills line ("... daily for analysis and reporting; built an LLM research tool ...")."""
    skills = yaml.safe_load((ROOT / "bank.yaml").read_text()).get("skills") or {}
    return str(next((v for k, v in skills.items() if str(k).upper() == "AI"), "") or "")


def known_skill(item: str) -> bool:
    n = norm(item)
    n = _SAME.get(n, n)
    core = " ".join(_FILLER.sub(" ", n).split())
    core = _SAME.get(core, core)
    skills = saved_skills()
    if not core:
        return False
    return core in skills or n in skills or any(re.search(rf"\b{re.escape(core)}\b", s) for s in skills if len(s.split()) <= 3 and len(core) >= 3)


def asked_skills(label: str) -> tuple[list[str], bool]:
    """(the skills a question names, whether one of them is enough): 'experience with SQL or Python?' -> (['SQL', 'Python'], True)."""
    text = " ".join((label or "").split())
    m = _OBJECT_RX.search(text) or _BEFORE_RX.search(text)
    if not m:
        return [], False
    obj = _CUT_RX.split(m.group("o"), maxsplit=1)[0]
    items = [x.strip(" ,/-") for x in re.split(r",|/|;|&|\band\b|\bor\b", obj)]
    return [x for x in items if x and " ".join(_FILLER.sub(" ", norm(x)).split())], bool(re.search(r"\bor\b|/", obj))


def skill_answer(label: str, years: float = 0.0) -> bool | None:
    """Whether what is saved settles a question about experience or a skill: True (every skill it names is in bank.yaml),
    False (it wants more years than are saved), None (nothing saved says so: never a guess)."""
    low = " ".join((label or "").lower().split())
    if not re.search(r"experience|proficien|fluen|skill|familiar|knowledge|comfortable|expertise|worked with|confident|competent|background", low):
        return None
    n = re.search(r"(\d+(?:\.\d+)?)\s*(?:\+|or more|plus)?\s*(?:-|to)?\s*\d*\s*\+?\s*years?", low)
    if n and float(n.group(1)) > years:
        return False
    items, one = asked_skills(label)
    if not items:
        # "Do you have any previous internship experience?" names no skill: the past employers settle it
        return True if re.search(r"\b(?:intern(?:ship)?|work|professional) experience\b", low) else None
    hits = [known_skill(x) for x in items]
    return True if (any(hits) if one else all(hits)) else None


# ------------------------------------------------------------------ dates in a question
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_SEASON = {"spring": (1, 6), "summer": (5, 8), "fall": (8, 12), "autumn": (8, 12), "winter": (1, 12)}
_WHEN = rf"(?:{_MON}|spring|summer|fall|autumn|winter)"
_DATE_RX = re.compile(rf"\b(?P<a>{_WHEN})\.?(?:\s*(?:/|-|\u2013|or|and|to)\s*(?P<b>{_WHEN})\.?)?,?\s*(?:of\s+)?(?P<y>20\d\d)\b|\b(?P<y2>20\d\d)\b", re.I)


def _months(word: str) -> tuple[int, int]:
    w = word.lower()
    if w in _SEASON:
        return _SEASON[w]
    i = _MONTHS.index(w[:3]) + 1
    return i, i


def dates_in(label: str) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Every date a question names, as ((year, first month), (year, last month)), in order."""
    out = []
    for m in _DATE_RX.finditer(label or ""):
        if m.group("y2"):
            y = int(m.group("y2"))
            out.append(((y, 1), (y, 12)))
            continue
        y, first = int(m.group("y")), _months(m.group("a"))
        last = _months(m.group("b")) if m.group("b") else first
        out.append(((y, first[0]), (y, last[1])))
    return out


def date_fits(label: str, when: tuple[int, int]) -> bool | None:
    """Whether (year, month) is what the question describes: 'between December 2027 and June 2028', 'by June 2028',
    'in Spring 2028'. None when it names no date."""
    spans = dates_in(label)
    if not spans:
        return None
    low = (label or "").lower()
    if len(spans) == 1:
        (first, last) = spans[0]
        if re.search(r"or later|on or after|in or after|no earlier than|onwards?|and beyond|or after", low):
            return when >= first
        if re.search(r"\bafter\b|later than", low) and not re.search(r"no later than", low):
            return when > last
        if re.search(r"\bbefore\b|prior to", low) and not re.search(r"on or before", low):
            return when < first
        if re.search(r"\bby\b|no later than|on or before|or earlier|or sooner", low):
            return when <= last
        return first <= when <= last
    if len(spans) == 2 and re.search(r"between|from|through|\bto\b|\s-\s|\u2013|\u2014|\d-|\d\s?-", low):
        return spans[0][0] <= when <= spans[1][1]
    return any(first <= when <= last for first, last in spans)
