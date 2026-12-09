"""Written answers without Claude.

A short, specific paragraph from bank.yaml for the common free-text questions (why this company, tell us about
yourself, an achievement, why you, your goals, your experience). Every sentence is bank text or a fixed frame, so
the fact check passes by construction. Claude's draft (engine/apply/brain.py) is better and is used whenever a Claude
backend is configured; this runs when it is not, or when Claude gave no answer.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent

KINDS = [
    ("why", re.compile(r"why (do|would|are|did) you|what (interests?|interested|excites|draws|attracted|motivat)|interest in|"
                       r"why .*\b(company|us|role|position|team|here|opportunity)\b|motivat|reason for applying|what made you apply|"
                       r"why this (role|job|internship)", re.I)),
    ("achievement", re.compile(r"accomplishment|achievement|proud|time (when |you |that |where )|example of|made an? (meaningful |significant )?impact|"
                               r"challenge|overcame|initiative|describe a (situation|project|time)|solved|led a|most meaningful|"
                               r"went above|exceptional", re.I)),
    ("about", re.compile(r"tell us about yourself|about you(rself)?\b|^summary|introduce yourself|your background|headline|^profile|"
                         r"who are you|\bbio\b|describe yourself", re.I)),
    ("fit", re.compile(r"why should we|what (makes you|sets you|would you bring|do you bring)|strengths|qualif|unique|bring to|good fit|"
                       r"right (person|candidate)|stand out|value (you|would)", re.I)),
    ("goals", re.compile(r"career goals|where do you see|aspiration|hope to (gain|learn|get|achieve)|learn from|\bgrow\b|"
                         r"what do you want (to|from|out)|objective|looking for in", re.I)),
    ("experience", re.compile(r"experience with|describe your experience|relevant experience|your skills|familiar|background in|"
                              r"worked with|how would you rate|proficien|knowledge of", re.I)),
]

# the stories, by the family of the posting (bullet ids in bank.yaml, strongest first)
STORIES = {
    "strategy_ops": ["u_capstone", "u_model", "g_lead"],
    "product": ["g_lead", "g_size", "u_llm"],
    "gtm": ["u_courier", "u_llm", "u_capstone"],
    "risk": ["g_size", "g_lead", "g_metrics"],
    "markets": ["l_alloc", "g_size", "g_lead"],
    "finance": ["g_size", "l_alloc", "u_model"],
    "venture": ["l_alloc", "u_capstone", "g_lead"],
    "analytics": ["u_model", "g_size", "g_metrics"],
    "consulting": ["u_capstone", "u_model", "g_lead"],
}
DEFAULT_STORIES = ["g_lead", "u_capstone", "u_model"]
THEME = {"strategy_ops": "strategy and operations work", "product": "product work", "gtm": "go-to-market work",
         "risk": "risk work", "markets": "markets work", "finance": "finance work", "venture": "investing work",
         "analytics": "analytics work", "consulting": "consulting work", "product_marketing": "product marketing work",
         "partnerships": "partnerships work", "supply_chain": "operations work", "general_business": "work"}


def _bank() -> dict:
    return yaml.safe_load((ROOT / "bank.yaml").read_text())


def _bullets(bank: dict) -> dict:
    out = {}
    for r in bank["roles"]:
        for b in r.get("bullets", []):
            out[b["id"]] = (r["company"], b["text"].strip().rstrip("."))
    return out


def _first_person(company: str, text: str, again: bool = False) -> str:
    """'Led product for ...' -> 'At Gemini I led product for ...' (bank wording, first letter lowered);
    a second story from the same company starts 'There I also ...'."""
    t = text[0].lower() + text[1:] if text and text[0].isupper() and not text[:2].isupper() else text
    t = re.sub(rf"^{re.escape(company)}'s ", "its ", t)
    return f"There I also {t}." if again else f"At {company} I {t}."


def _role(title: str) -> str:
    """'Intern - Business Strategy - Summer 2027' -> 'Business Strategy Intern'."""
    t = re.sub(r"\s*[\(\[].*?[\)\]]", "", title or "this role")
    t = re.sub(r"\b(summer|winter|spring|fall|autumn)\s*'?\d{2,4}\b|\b20\d\d\b", "", t, flags=re.I)
    parts = [x.strip(" ,-|:") for x in re.split(r"\s+[-|:]\s+", t) if x.strip(" ,-|:")]
    parts = [x for x in parts if not re.fullmatch(r"[A-Za-z .]+,\s*[A-Z]{2}|remote|hybrid|onsite", x, re.I)]   # "Austin, TX"
    if len(parts) >= 2 and re.fullmatch(r"(intern(ship)?|co-?op|summer analyst)", parts[0], re.I):
        parts = parts[1:] + [parts[0]]
    return " ".join(parts).strip() or "this role"


def _limit(label: str, default: int = 150) -> int:
    m = re.search(r"(\d{2,4})\s*(words?|-word)", label, re.I)
    if m:
        return max(40, min(int(m.group(1)), 400))
    m = re.search(r"(\d{3,4})\s*characters", label, re.I)
    if m:
        return max(40, int(m.group(1)) // 6)
    return default


def _cut(text: str, max_words: int) -> str:
    """Whole sentences under the limit."""
    out, n = [], 0
    for sent in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        w = len(sent.split())
        if n + w > max_words:
            break
        out.append(sent)
        n += w
    return " ".join(out) if out else " ".join(text.split()[:max_words]).rstrip(",;:") + "."


def kind_of(label: str) -> str | None:
    for name, rx in KINDS:
        if rx.search(label or ""):
            return name
    return None


def draft(label: str, row: dict, answers: dict | None = None, bank: dict | None = None, posting: str = "", force: bool = False) -> str:
    """A written answer for a free-text question, or '' when the question is not one the frames fit
    (with force=True the general frame is used for any question: a required box must not stay empty)."""
    bank = bank or _bank()
    answers = answers or {}
    kind = kind_of(label) or ("other" if (len(label) > 25 and ("?" in label or re.search(r"tell us|describe|explain|share", label, re.I))) else None)
    if not kind and force:
        kind = "other"
    if not kind:
        return ""
    company = (row.get("company") or "your company").strip()
    title = _role(row.get("title") or "")
    family = row.get("family") or "strategy_ops"
    theme = THEME.get(family, "work")
    grad = row.get("graduation") or (answers.get("education") or {}).get("graduation_default") or "Dec 2027"
    terms = (answers.get("availability") or {}).get("terms") or ["Summer 2027"]
    term = terms[0]
    bl = _bullets(bank)
    ids = [i for i in STORIES.get(family, DEFAULT_STORIES) if i in bl] or [i for i in DEFAULT_STORIES if i in bl]
    stories, last = [], None
    for i in ids:
        stories.append(_first_person(bl[i][0], bl[i][1], again=(bl[i][0] == last)))
        last = bl[i][0]
    s1, s2, s3 = (stories + ["", "", ""])[:3]
    school = (answers.get("education") or {}).get("school") or bank["education"]["school"]
    intro = f"I am a BBA student at {school}, graduating {grad}, and I have spent the last year inside product and strategy teams."
    close = f"I am available {term}, open to {row.get('city') or 'any location'}, and I would bring the same approach to {company}: own the question end to end, get the numbers right, and ship a recommendation people act on."
    if kind == "why":
        text = (f"The {theme} at {company} is where I want to spend {term}: the {title} role asks for exactly the kind of work I have "
                f"done and want more of. {s1} {s2} {intro} {close}")
    elif kind == "achievement":
        text = (f"{s1} {s2} {s3} What I am proudest of is that the work held up with the people who had to act on it: it was specific, "
                f"it was checked, and it shipped.")
    elif kind == "about":
        text = f"{intro} {s1} {s2} I am applying to {company} because the {theme} there is where I want to spend {term}."
    elif kind == "fit":
        text = (f"Three things. I get the numbers right: {s1} I ship: {s2} And I work across teams: {s3} "
                f"The {title} role at {company} needs all three, and I would bring them from day one.")
    elif kind == "goals":
        text = (f"I want to become an operator who can take a problem from a question to a shipped result, and the {title} role at "
                f"{company} is a direct step toward that. {s1} {s2} Over the next few years I want to keep working on {theme} with "
                f"teams that measure what they ship, and to keep learning from people who have done it at scale.")
    elif kind == "experience":
        text = f"My experience is in {theme}. {s1} {s2} {s3} {intro}"
    else:
        text = f"{intro} {s1} {s2} {close}"
    return _cut(" ".join(text.split()), _limit(label))
