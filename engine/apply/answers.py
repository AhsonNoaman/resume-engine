"""Decide what to type into each field, from apply/answers.yaml and the queue row.

answer(field, ctx) -> Answer(value, source, note)
    value   what to fill (None = leave blank / unknown)
    source  "rule" (from answers.yaml), "row" (from the queue row), "skip" (optional, left blank),
            "set_me" (answers.yaml still says SET_ME), "unknown" (needs the brain or a human)
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path

import os
import yaml

from . import writer
from .adapters.base import Field
from .facts import _WHEN, ai_line, asked_skills, date_fits, dates_in, known_skill, option_range, posted_pay, skill_answer, unit_of
from .forms import (REGION_NAMES, TERRITORY_RX, is_yes, match_option, match_place, month_name, norm, parse_month_year, pick_country, region_code,
                    polarity, split_place, strip_prose)

ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass
class Answer:
    value: object = None
    source: str = "unknown"
    note: str = ""


_ENV_RX = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")


def from_env(obj, missing: list):
    """Personal details live in secrets, not in this public repository: a value written as ${NAME} is read from the
    environment (GitHub Actions secrets in the cloud, .env on your Mac). A missing one is collected in `missing`."""
    if isinstance(obj, dict):
        return {k: from_env(v, missing) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_env(v, missing) for v in obj]
    if isinstance(obj, str) and "${" in obj:
        def sub(m):
            v = os.environ.get(m.group(1), "").strip()
            if not v:
                missing.append(m.group(1))
                return "SET_ME"
            return v
        return _ENV_RX.sub(sub, obj)
    return obj


def load_answers(path: Path | None = None) -> dict:
    """answers.yaml with its ${NAME} values read from the environment. A missing secret becomes SET_ME, so any form
    that needs it stops with that key named in Telegram: nothing is ever typed blank or made up."""
    missing: list = []
    out = from_env(yaml.safe_load((path or ROOT / "apply" / "answers.yaml").read_text()), missing)
    if missing:
        print(f"::warning::answers.yaml: no value for {', '.join(sorted(set(missing)))} (add them as repository secrets, "
              "or to .env on your Mac); forms that need them stop for you", flush=True)
    return out


def _g(d: dict, *keys, default=None):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


class Context:
    """Everything the rules need: answers.yaml, the queue row, the posting country."""

    def __init__(self, answers: dict, row: dict, today: dt.date | None = None):
        self.a, self.row = answers, row
        self.today = today or dt.date.today()
        self.country = self._country()
        self.set_me_hits: list[str] = []
        self.address_block = False   # set by plan(): the form asks for a mailing address, so City/State/Zip belong to it
        self._posting: str | None = None
        self.posting_source = None   # a function that reads the whole posting (run.apply_one sets it), called once, when a question needs it
        self.block: dict[int, tuple[str, int]] = {}   # set by plan(): field -> ("school" or "job", row number) in a history section
        self.heard = ""              # what the form's "how did you hear" question got, for the "please specify" after it

    @property
    def posting(self) -> str:
        """The posting's text: where a required salary finds its range, and a job code its number."""
        if self._posting is None:
            self._posting = (self.posting_source() if self.posting_source else self.row.get("jd")) or ""
        return self._posting

    @posting.setter
    def posting(self, text: str) -> None:
        self._posting = text

    def _country(self) -> str:
        c = (self.row.get("country") or "").upper()
        if c in ("US", "USA"):
            return "US"
        if c in ("CA", "CAN"):
            return "CA"
        city = self.row.get("city") or ""
        m = re.search(r",\s*([A-Z]{2})$", city)
        if m:
            return "CA" if m.group(1) in {"ON", "BC", "QC", "AB", "MB", "SK", "NS", "NB", "NL", "PE"} else "US"
        geo = (self.row.get("geo") or "").upper()
        return geo if geo in ("US", "CA") else ""

    def val(self, *keys) -> str:
        v = _g(self.a, *keys)
        if isinstance(v, str) and v.strip() == "SET_ME":
            self.set_me_hits.append(".".join(keys))
            return "SET_ME"
        return strip_prose(v)

    def posting_city(self) -> str:
        """The posting's city as printed on the resume header ("San Jose, CA"), else the posting's location text."""
        return (self.row.get("city") or self.row.get("location") or "").split("|")[0].strip()

    def city(self) -> str:
        """location.current_city, where POSTING means the posting's city (open to relocating anywhere)."""
        v = self.val("location", "current_city")
        if v == "POSTING":
            return self.posting_city() or self.val("location", "address_city") or "SET_ME"
        return v

    def home(self) -> tuple[str, str, str]:
        """(city, state or province, country) of location.current_city: where the applicant lives now."""
        v = self.city()
        return ("", "", "") if v in ("", "SET_ME") else split_place(v)

    def jobs(self) -> list[dict]:
        """Past employers from answers.yaml (experience), newest first."""
        return [j for j in (_g(self.a, "experience", default=[]) or []) if isinstance(j, dict) and j.get("company")]

    def country_name(self) -> str:
        """location.country, where POSTING means the posting's country."""
        v = self.val("location", "country")
        if v == "POSTING":
            return {"US": "United States", "CA": "Canada"}.get(self.country) or self.val("location", "address_country") or "SET_ME"
        return v

    def graduation(self) -> str:
        g = self.row.get("graduation") or ""
        if not g:
            g = _g(self.a, "education", "graduation_default", default="")
        return g

    def current_company(self) -> str:
        cur = _g(self.a, "standard", "current", default={}) or {}
        for item in cur.get("timeline", []):
            until = item.get("until")
            if not until or self.today <= dt.date.fromisoformat(str(until)):
                return item.get("company", "")
        return cur.get("default_company", "")

    def current_title(self) -> str:
        cur = _g(self.a, "standard", "current", default={}) or {}
        for item in cur.get("timeline", []):
            until = item.get("until")
            if not until or self.today <= dt.date.fromisoformat(str(until)):
                return item.get("title", "")
        return cur.get("default_title", "")


# ------------------------------------------------------------------ rules
# Each rule: (regex on the normalised label, function(ctx, field) -> Answer)
# First match wins; order matters (specific before general).

def _text(v, source="rule"):
    return Answer(v, source) if v not in (None, "") else Answer(None, "unknown")


def _yesno(ctx: Context, f: Field, v: str) -> Answer:
    if v == "SET_ME":
        return Answer(None, "set_me")
    if not v:
        return Answer(None, "unknown")
    if f.options:
        o = match_option(v, f.options)
        return Answer(o, "rule") if o else Answer(None, "unknown", f"no option for {v!r}")
    return Answer(v, "rule")


PASS = "pass"   # a rule that recognised the words but not the question: the next rule may answer
ONLY_YOU = "only you answer this one"


def _yn(f: Field) -> bool:
    """The field offers a yes and a no: plainly, or as two or three sentences ("I have never...", "I am...")."""
    opts = f.options or []
    if any(re.match(r"\s*yes\b", o, re.I) for o in opts) and any(re.match(r"\s*no\b", o, re.I) for o in opts):
        return True
    return bool(0 < len(opts) <= 3 and match_option("Yes", opts) and match_option("No", opts))


_WORDS_RX = re.compile(r"^(?:(?:and|so|also|if (?:so|yes|no|applicable)),? )?(?:who|whom|whose|when|where|which|what|why|how|"
                       r"(?:in|at|to|on|for|from|with) (?:which|what|whom)|(?:please )?(?:list|describe|provide|specify|share|tell|explain|"
                       r"enter|indicate|state|name|give|select|choose))\b(?! (?:whether|if)\b)", re.I)


def the_question(label: str) -> str:
    """The sentence that asks, without the introduction before it ("This role is based in NYC. Can you work there?")."""
    parts = [x.strip() for x in re.split(r"(?<=[.!?:])\s+|(?<=\))\s+(?=(?:Which|What|When|Where|Who|How|Are|Do|Did|Will|Would|Can|Is|Have)\b)", label or "") if x.strip()]
    return next((x for x in parts if x.endswith("?")), parts[0] if parts else "")


def asks_for_words(label: str) -> bool:
    """A question that wants words, not a yes or a no: "When could you start?", "Please list..."."""
    return bool(_WORDS_RX.match(the_question(label)))


def _private(ctx: Context, f: Field) -> Answer:
    """A box for a private number. "I understand the background check may ask for my social security number" is not one."""
    return Answer(None, PASS) if f.options or f.kind in ("checkbox", "file") or len(f.label) > 200 else Answer(None, "protected", ONLY_YOU)


def _ai_help(ctx: Context, f: Field) -> Answer:
    """Whether AI helped with the application. A notice that the company itself uses AI is an ordinary acknowledgement."""
    if re.search(r"(may|might|will|can) (also )?(use|be using|leverage|employ)\b|\bwe (also )?(use|leverage|employ)\b|\b(uses|leverages|employs)\b", f.label, re.I) \
            and not re.search(r"\b(did|have|do|are|were|will) you\b|\bi (did|have|will|am)\b|do not use|don.t use|without", f.label, re.I):
        return Answer(None, PASS)
    return Answer(None, "protected", ONLY_YOU)


def _only_you(ctx: Context, f: Field) -> Answer:
    """A statement about how the application was made (AI help, automation, "I am human"), or a private number: never
    answered by a machine. A form that insists stops, and Telegram names the question."""
    return Answer(None, "protected", ONLY_YOU)


def _if_saved(key: str, what: str):
    """A Yes/No fact that is answered only once it is saved in answers.yaml (standard.<key>); blank = the form stops."""
    def fn(ctx: Context, f: Field) -> Answer:
        v = str(_g(ctx.a, "standard", key) or "").strip()
        if not v:
            return Answer(None, "protected", f"not saved yet: {what} (standard.{key} in answers.yaml)")
        return _yesno(ctx, f, v)
    return fn


SANCTIONED_RX = (r"\b(cuba|iran|syria|crimea|donetsk|luhansk)\b|north korea|\bdprk\b|embargoed|"
                 r"sanctioned (countr|territor|jurisdiction|region|nation|part)|country group [de]\b")


def _sanctioned(ctx: Context, f: Field) -> Answer:
    """Living in, a citizen of or tied to a sanctioned country (standard.sanctioned_country_ties). "Are you a U.S. person?"
    with those countries in its explanation stays a citizenship question."""
    low = f.label.lower()
    if re.search(r"are you (currently )?(a|an|one of)\b[^?]{0,60}\b(u\.? ?s\.?|united states|american) (citizen|person|national)|"
                 r"are you a (citizen|national)( or national)? of the (united states|u\.? ?s)", low):
        return Answer(None, PASS)
    v = str(_g(ctx.a, "standard", "sanctioned_country_ties") or "").strip()
    if not v:
        return Answer(None, "protected", ONLY_YOU)
    if re.match(r"\s*if\b", low):   # "If yes, which country?"
        return Answer("N/A", "rule") if f.required and not f.options and not is_yes(v) else Answer(None, "skip" if not f.required else "unknown")
    denies = re.search(r"\b(confirm|certify|attest|represent|declare|acknowledge|agree|warrant)\b.{0,120}\b(not|neither|never|nor)\b|\bi am not\b", low)
    if denies:   # "I certify that I am not a resident of..."
        if f.kind == "checkbox" and not f.options:
            return Answer(not is_yes(v), "rule")
        return _yesno(ctx, f, "No" if is_yes(v) else "Yes")
    if f.kind == "checkbox" and not f.options:   # a box that says "I live in..."
        return Answer(None, "skip" if not f.required else "unknown")
    if f.options and not _yn(f):
        o = next((x for x in f.options if re.search(r"\bnone\b|neither|not applicable|^n/?a$|^no\b", x, re.I)), None)
        if o and not is_yes(v):
            return Answer(o, "rule")
        return Answer(None, "skip" if not f.required else "unknown", "no option for: none of these countries")
    return _yesno(ctx, f, v)


def _citizenship(ctx: Context, f: Field) -> Answer:
    """Citizenship, from identity.citizenship only (a list of countries). A US citizen is a US person for export-control
    questions; a question about another country's citizenship is No; a country picker gets the first country."""
    raw = _g(ctx.a, "identity", "citizenship")   # a list of countries (or one string); read raw, val() is for strings
    if raw == "SET_ME" or not raw:
        if raw == "SET_ME":
            ctx.set_me_hits.append("identity.citizenship")
        return Answer(None, "set_me" if raw == "SET_ME" else "unknown", "citizenship: set identity.citizenship")
    countries = [str(c).strip() for c in (raw if isinstance(raw, list) else str(raw).split(","))]
    low = f.label.lower()
    us = any(c.lower() in ("united states", "usa", "us", "american") for c in countries)
    ca = any(c.lower() in ("canada", "canadian") for c in countries)
    if f.options and not (match_option("Yes", f.options) and match_option("No", f.options)):
        for c in countries:   # "Country of citizenship": the first country that is offered
            o = pick_country(c, f.options)
            if o:
                return Answer(o, "rule")
        # "Citizenship Status": U.S. Citizen or National | U.S. Permanent Resident | Asylee or Refugee | Other
        want = (r"(u\.?s\.?|united states|american)\b.*\b(citizen|national)" if us else r"canad\w*\b.*\bcitizen" if ca else None)
        if want:
            for o in f.options:
                if re.search(want, o, re.I) and not re.search(r"\bnon-?(u\.?s|citizen)|\bnot\b|other than", o, re.I):
                    return Answer(o, "rule")
            for o in f.options:   # a plain "Citizen" option on a form for the posting's country
                if re.search(r"^citizen\b", o.strip(), re.I) and ((us and ctx.country == "US") or (ca and ctx.country == "CA")):
                    return Answer(o, "rule")
        for o in f.options:   # none of his countries: the "other" option, if the form has one
            if re.search(r"\bother\b|none of the above", o, re.I):
                return Answer(o, "rule")
        return Answer(None, "unknown", "no option for the citizenship")
    if re.search(r"\bu\.?s\.?\b|united states|america|u\.?s\.? person|export control|itar|green card", low):
        return _yesno(ctx, f, "Yes" if us else "No")
    if re.search(r"canad", low):
        return _yesno(ctx, f, "Yes" if ca else "No")
    if re.search(r"dual|other|another|second", low):
        return _yesno(ctx, f, "Yes" if len(countries) > 1 else "No")
    if f.options:   # a bare Yes/No citizenship question in the posting's country
        here = {"US": us, "CA": ca}.get(ctx.country)
        return _yesno(ctx, f, "Yes" if here else "No") if here is not None else Answer(None, "unknown", "citizenship: which country?")
    return Answer(", ".join(countries), "rule")


def _whole_label(label: str) -> str:
    """The label lowercased, on one line, with "U.S." as "us" and a required-field star or "(Required)" dropped."""
    t = re.sub(r"\bu\.s\.(?:a\.)?", "us", re.sub(r"\s+", " ", label or "").strip().lower())
    t = re.sub(r"\s*\((?:required|optional)\)\s*$", "", t.rstrip(" *"))
    return t.rstrip(" *").strip()


# Narrow corrections to the rule that took a work-status question. Each applies only when the WHOLE label is one of these
# wordings (a place, if any, is the US, Canada or "this country") and the options are a bare Yes and No, a box or a text field;
# anything else keeps the rules' answer. Six review rounds found that reading part of a label broke more forms than it fixed.
_PLACE = r"(?:in|within) (?:the )?(?:us|usa|united states(?: of america)?|canada|this country)"
# "To do this internship in the US, will you need university or other work authorization?" asks his need (super{set}, Dec 28)
_NEED_AUTH_LABEL_RX = re.compile(
    r"^\W*(?:(?:to (?:do|complete|accept|take) |for )this (?:internship|role|position|job|co-op|opportunity)(?: " + _PLACE + r")?,\s*)?"
    r"(?:will|would|do|does) you (?:now or in the future |ever |currently )?(?:need|require) "
    r"(?:any |additional |university or other |university |other )?(?:(?:work|employment) )?authori[sz]ation"
    r"(?: from (?:your|a|the) (?:university|school|college))?(?: to (?:work|be employed)(?: " + _PLACE + r")?| " + _PLACE + r")?"
    r"(?:,? (?:now or in the future|for this (?:role|position|internship|job|co-op|opportunity)))?\s*\??\s*$")
# "Are you legally authorized to work in the United States without requiring visa sponsorship, now or in the future?" asks his
# status (Vocca, Dec 14: the sponsorship rule answered No)
_STATUS_WITHOUT_LABEL_RX = re.compile(
    r"^\W*(?:(?:are|will|would) you(?: be)?(?: (?:currently|legally|presently|lawfully|now))* (?:authori[sz]ed|eligible|able|permitted|allowed) "
    r"to (?:legally |lawfully )?work|(?:can|could) you (?:legally |lawfully )?work|do you have the (?:legal )?right to work)"
    r"(?: " + _PLACE + r")?(?: (?:on a full-time basis|full-time|for any employer))?"
    r" without (?:(?:requiring|the need for|needing|any|company|employer|immigration|further) )*(?:visa )?sponsorship"
    r"(?:,? (?:now or in the future|either now or in the future|now or at any (?:time|point) in the future|at any (?:time|point)))?\s*\??\s*$")
# "I confirm that I will not require visa sponsorship" states his need in the negative: yes and no swap
_NEG_MOD = (r"to work|to be employed|for employment|" + _PLACE + r"|"
            r"(?:either )?now or (?:at any (?:time|point) )?in the future|at any (?:time|point)(?: during (?:my|the) employment)?|during (?:my|the) employment|"
            r"in the future|at this time|for (?:this|the) (?:role|position|job|internship|opportunity|co-op|program|term)|"
            r"\((?:(?:h-?1b|tn|e-?3|o-?1|l-?1|f-?1|j-?1|opt|cpt|stem opt|ead|green card|etc\.?)[\s,/.]*)+\)|"
            r"and i am (?:legally )?authori[sz]ed to work(?: for any employer)?(?: (?:in|within) (?:the )?(?:us|usa|united states(?: of america)?|canada))?")
_NEGATED_NEED_RX = re.compile(r"^\W*(?:(?:i|you)\s+(?:hereby\s+)?(?:confirm|certify|acknowledge|attest|agree|understand)\s+(?:that\s+)?|"
                              r"(?:can|could)\s+you\s+(?:please\s+)?confirm\s+(?:that\s+)?|please\s+confirm\s+(?:that\s+)?)?"
                              r"(?:i|you)\s+(?:will not|won't|do not|don't|am not going to|are not going to)(?:\s+(?:and|or)\s+(?:will not|won't|do not|don't))?\s+"
                              r"(?:now or in the future\s+|ever\s+|at any time\s+)?(?:need|require)\s+(?:any\s+)?"
                              r"(?:(?:(?:visa|employer|employment|immigration|company)\s+)?sponsorship|(?:visa|immigration)\s+support|(?:an?\s+)?(?:work\s+|employment\s+)?(?:visa|permit))"
                              rf"(?:,?\s+(?:{_NEG_MOD})){{0,4}}"
                              r"(?:,?\s+(?:correct|right|true|is (?:this|that) (?:right|correct|accurate)))?\s*[.!?]?"
                              r"(?:\s*\(?(?:(?:type|select|enter|answer|choose|pick|click) yes to confirm|(?:select|choose|answer|pick) yes if (?:this|that|it) is (?:accurate|correct|true)|"
                              r"(?:select|choose|answer|pick) no if (?:this|that|it) is (?:not (?:accurate|correct|true)|inaccurate|incorrect|untrue))\)?\s*[.!?]?)?\s*$")
# "Would you need CPT/OPT to work in the US?" is the sponsorship question in student-visa words
_CPT_NEED_LABEL_RX = re.compile(
    r"^\W*(?:if (?:selected|hired|offered (?:the|this) (?:role|position|internship)),\s*)?(?:will|would|do|does) you (?:now or in the future )?(?:need|require) "
    r"(?:an? )?(?:cpt|opt|cpt/opt|opt/cpt|cpt or opt|opt or cpt|ead|employment authori[sz]ation \(ead\)|university authori[sz]ation \(cpt\))"
    r"(?: authori[sz]ation)?(?: from (?:your|the) (?:university|school|college))?"
    r"(?: to (?:work|complete|accept|do|start)(?: (?:this|the) (?:internship|role|position|job|co-op))?(?: " + _PLACE + r")?)?"
    r"(?: for this (?:internship|role|position|job|co-op))?\s*\??\s*$")
_BARE_YN_RX = re.compile(r"^\W*(?:yes|no)\W*$", re.I)
_POLAR_RX = re.compile(r"^\W*(?:yes|no|true|false|agree|disagree|i agree|i disagree|i do not agree|i don't agree|correct|incorrect|confirm|confirmed|"
                       r"i confirm|i do not confirm|i don't confirm|accurate|inaccurate)\W*$", re.I)
# Sentence options. The rules' own pick is kept unless it claims a need or a doubt he doesn't have (or there is none); then the
# option that says what answers.yaml says, if exactly one does: one built only from these phrases for the country asked, with
# nothing else in it (no status, visa, employer, other country, time limit or condition). Eight review rounds: a looser reading
# picked "...for my current employer", "(OPT/CPT)", "No, I don't have work authorization" and the other country's option.
_CLAIMS_A_NEED_RX = re.compile(r"^\W*(?:(?:i|i'll|i\u2019ll)\s+)?(?:will\s+|would\s+)?(?:need|needs|require|requires)\b(?!\s+(?:no|none|not)\b)|"
                               r"^\W*(?:visa\s+|employer\s+|immigration\s+)?sponsorship\s+(?:is\s+)?(?:required|needed)\b", re.I)
_UNSURE_RX = re.compile(r"^\W*(?:not sure|unsure|i don'?t know|i do not know|don'?t know|unknown)\b", re.I)
# "no visa or employer sponsorship required", "neither immigration nor employer sponsorship is needed", "no visa, TN, or employer
# sponsorship required": a negated list, never "No, I will need..." (no verb may sit in the list)
_NO_NEED_PHRASE_RX = re.compile(r"\b(?:no|neither)\s+(?:(?:or|nor|and)\s+|(?!(?:i|am|will|would|need|needs|require|requires|but|however)\b)[a-z0-9][\w/-]*(?:\s*,)?\s+){0,8}?"
                                r"(?:[\w-]+/)?(?:sponsorship|visa|permit|authori[sz]ation|lmia)s?\s+(?:is\s+|are\s+)?(?:required|needed|necessary)\b", re.I)
_NEED_IN_PICK_RX = re.compile(
    r"\b(?:will|would|do|does)\s+(?:require|need)\s+(?:(?:a|an|any|future|new|employer|visa|immigration|employment-based|company|h-?1-?b|work|employment|"
    r"university|other)\s+)*(?:sponsorship|visa|authori[sz]ation|permit|cpt|opt)\b|"
    r"\bbut\s+will\s+(?:require|need|do)\b|"
    r"^\W*(?:yes\W+)?i\s+(?:require|need)\s+(?:(?:a|an|new|employer|visa|immigration|employment-based)\s+)*(?:sponsorship|visa)\b|"
    r"(?<!\bno )\b(?:new|employer|immigration|visa)\s+(?:visa\s+)?sponsorship\s+(?:is\s+)?(?:required|needed)\b", re.I)
_OPT_PLACE = (r"(?:in|within) (?:the )?(?:usa|us|united states(?: of america)?|america|canada|this country|"
              r"the country (?:where )?(?:the|this) (?:job|role|position) (?:was posted|is (?:located|based))|"
              r"the location where (?:the|this) (?:job|role|position) is (?:located|based))\b")
_OPT_TIME = r"(?:(?:either )?now or (?:at any (?:time|point) )?(?:in )?the future|at any (?:time|point)(?: in the future)?)"
# a bracket of examples after "sponsorship" ("(H-1B work visa, OPT, etc.)"), never a status ("(TN/E-3)")
_OPT_VISA_EG = (r"\((?:(?:e\.g\.,? |such as |including )(?:(?:h-?1-?b|opt|cpt|stem opt|tn|e-?3|l-?1|o-?1|j-?1|f-?1|ead|work visa|visa|etc\.?|and|or)[\s,/.]*)+|"
                r"(?:(?:h-?1-?b|opt|cpt|stem opt|tn|e-?3|l-?1|o-?1|j-?1|f-?1|ead|work visa|visa|and|or)[\s,/.]*)+etc\.?)\)")
_OPT_NO_NEED = re.compile(r"\b(?:i )?(?:do not|don't|will not|won't|does not|doesn't|do not and will not|will never|never)(?: (?:now or in the future|ever))* "
                          r"(?:require|need)(?: (?:now or in the future|any|future))*(?: (?:employer|visa|immigration|employment-based|company|work))*"
                          rf"(?: (?:sponsorship|a visa|authori[sz]ation))?(?: {_OPT_VISA_EG})?(?: from (?!(?:then|now|today|graduation)\b)[a-z][a-z0-9&.'-]*)?"
                          rf"(?: to (?:legally |lawfully )?work(?: {_OPT_PLACE})?)?(?:,? (?:{_OPT_TIME}|in the future))*")
_OPT_NO_NEED_PARTS = [
    re.compile(r"\b(?:i )?(?:will not|won't|do not|don't)(?: now or in the future)? require [a-z0-9&.'-]+ to provide (?:any )?(?:employment-based |immigration |visa )*sponsorship"),
    _OPT_NO_NEED,
    re.compile(r"\b(?:no|neither) (?:(?:us|usa|visa|employer|employment|immigration|work|company|new|current|future|continued|tn|h-?1-?b|opt|cpt|lmia|or|nor|and)"
               rf"(?:/|,)?\s+){{0,6}}(?:sponsorship|authori[sz]ation|visa|permit)s? (?:is |are )?(?:needed|required|necessary)(?: to (?:legally |lawfully )?work(?: {_OPT_PLACE})?)?"),
    re.compile(r"^\W*(?:none|not) (?:needed|required|necessary)\W*$"),
]
_OPT_STATUS_PARTS = [
    re.compile(rf"\b(?:i am |i'm |am )?(?:(?:currently|legally|lawfully|already|fully) )*(?:authori[sz]ed|eligible|permitted) to (?:legally |lawfully )?work"
               rf"(?: (?:legally|lawfully|full[- ]time))?(?: {_OPT_PLACE})?(?: for any (?:us )?employer)?(?: {_OPT_PLACE})?"
               r"(?: without (?:requiring |the need for |needing |any )?(?:employer |visa |immigration )?sponsorship)?(?: (?:with no|without(?: any)?) restrictions?)?"),
    re.compile(rf"\b(?:i )?(?:already )?(?:have|hold) (?:the |a )?(?:legal |permanent |unrestricted )?right to work(?: {_OPT_PLACE})?(?: (?:with no|without(?: any)?) restrictions?)?"),
    re.compile(rf"\b(?:i )?(?:already )?(?:have|hold) (?:unrestricted |permanent )?(?:us )?(?:work|employment) (?:authori[sz]ation|rights)(?: {_OPT_PLACE})?"),
    re.compile(r"\b(?:unrestricted|permanent) (?:us )?(?:work|employment) (?:authori[sz]ation|rights)\b"),
    re.compile(r"(?:^|(?<=[\s,(\u2013\u2014-]))(?:authori[sz]ed|eligible)(?: to work)?(?=$|[\s,.;)\u2013\u2014-])"),
]
_OPT_TIME_RX = re.compile(rf"\b{_OPT_TIME}\b")
_OPT_FILLER_RX = re.compile(r"\b(?:yes|and|i confirm(?: that)?|that|i)\b|[/.,;:!\u2013\u2014()\-]+")
_NOT_APPLICABLE_RX = re.compile(r"^\W*(?:not applicable|n/?a|none|does not apply)\W*$", re.I)
_FOREIGN_RX = re.compile(r"\b(?:u\.?k\.?|united kingdom|britain|british(?! columbia)|england|scotland|wales|ireland|germany|france|netherlands|spain|italy|"
                         r"portugal|austria|belgium|switzerland|sweden|norway|denmark|finland|poland|czech\w*|hungary|romania|bulgaria|greece|eu|europe\w*|"
                         r"ukraine|turkey|luxembourg|estonia|latvia|lithuania|israel|uae|emirates|dubai|saudi|qatar|egypt|nigeria|kenya|south africa|africa\w*|"
                         r"india|pakistan|china|hong kong|taiwan|japan|korea|singapore|malaysia|indonesia|philippines|vietnam|thailand|asia\w*|australia|"
                         r"new zealand|mexic\w*|brazil|argentina|chile|colombia|peru|uruguay|costa rica|panama|guatemala|jamaica|caribbean|"
                         r"latin america\w*|south america\w*|central america\w*|middle east\w*|nordic\w*|scandinavia\w*|emea|apac|latam|"
                         r"london|dublin|berlin|paris|amsterdam|munich|zurich|madrid|barcelona|lisbon|tokyo|seoul|sydney|melbourne|bangalore|bengaluru|"
                         r"mumbai|hyderabad|shanghai|manila|tel aviv|abroad|overseas|international|foreign|outside|another country|other countr\w+|"
                         r"any country|both)\b", re.I)
# a capitalized place after "in", "from", "at our"... must be the US, Canada or one of their states and provinces
_LABEL_PLACE_RX = re.compile(r"\b(?:(?i:in|within|across|throughout|from|based in)|(?i:at|for) (?i:our|the))\s+(?:(?i:the|our)\s+)?"
                             r"([A-Z][\w.'\u2019-]*(?:\s+(?:of\s+)?[A-Z][\w.'\u2019-]*)*)")
_HOME_PLACE_NAMES = frozenset((
    "us|usa|united states|united states of america|america|canada|alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|"
    "florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|"
    "missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|"
    "pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|"
    "district of columbia|ontario|quebec|british columbia|alberta|manitoba|saskatchewan|nova scotia|new brunswick|newfoundland and labrador|"
    "prince edward island").split("|"))


def _label_places_home(label: str) -> bool:
    """Every capitalized place the label names after "in", "from", "at our"... is the US, Canada or a state or province."""
    for m in _LABEL_PLACE_RX.finditer(label or ""):
        name = re.sub(r"\s+", " ", m.group(1).replace(".", "")).strip().lower()
        name = re.sub(r"\s+(?:office|offices|location|locations|team|teams|site|sites|area|region|entity|subsidiary)$", "", name)
        if name not in _HOME_PLACE_NAMES and name.split(" ")[0] not in ("us", "usa"):
            return False
    return True


def _true_status_parts(option: str, country: str, asks_need: bool) -> set | None:
    """What a true-for-him option says ({"status", "no_need"}), or None when anything in it is not true for him: built only
    from phrases that say he is authorized or needs nothing, for the country asked ("I am legally authorized to work in Canada
    and do not require sponsorship." on a Canadian question), with nothing left over."""
    t = re.sub(r"\bu\.s\.(?:a\.)?|\bu\.s\b", "us", option.lower().replace("\u2019", "'").replace("\u2018", "'"))
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^\(?(?:\d{1,2}|[a-e])[.)]\s+", "", t)   # "1. Yes - No Visa required to work in the US."
    if (re.search(r"\b(?:usa|us|united states|america|american)\b", t) and country != "US") or (re.search(r"\bcanad", t) and country != "CA"):
        return None   # the other country's option
    if re.search(r"\b(?:permanent\w*|unrestricted|indefinite\w*)\b", t) and country != "US":
        return None   # a permanent status he holds only in the US
    if asks_need or re.match(r"^no\s*[,.:;\u2013\u2014-]+\s*(?:i\s+)?(?:will not|won't|do not|don't|never)\s+(?:now or in the future\s+)?(?:require|need)\b", t):
        t = re.sub(r"^no\s*[,.:;\u2013\u2014-]+\s*", "", t)   # "No, I will not require sponsorship"; on a need question, any "No, ..."
    t, kinds = " " + t + " ", set()
    for kind, parts in (("no_need", _OPT_NO_NEED_PARTS), ("status", _OPT_STATUS_PARTS)):
        for rx in parts:
            t, n = rx.subn(" ", t)
            if n:
                kinds.add(kind)
    t = _OPT_TIME_RX.sub(" ", t)
    return kinds if kinds and not _OPT_FILLER_RX.sub(" ", t).strip() else None


def _true_status_option(option: str, country: str = "US", asks_need: bool = False) -> bool:
    return _true_status_parts(option, country, asks_need) is not None


def _options_country(options: list[str]) -> str:
    """The home country every option names ("...in the U.S." in each of Xtillion's two), if every one names the same one."""
    named = []
    for o in options:
        t = re.sub(r"\bu\.s\.(?:a\.)?|\bu\.s\b", "us", o.lower())
        n = {c for c, rx in (("US", r"\b(?:usa|us|united states|america|american)\b"), ("CA", r"\bcanad")) if re.search(rx, t)}
        if len(n) != 1:
            return ""
        named.append(n.pop())
    return named[0] if named and len(set(named)) == 1 else ""


def _pick_true_option(options: list[str], country: str, asks_need: bool) -> str | None:
    """The one option that says what answers.yaml says for the country asked; of several, the one that names that country, or
    the one that says both that he is authorized and that he needs nothing, if only one does; else none."""
    good = [(o, k) for o in options for k in [_true_status_parts(o, country, asks_need)] if k]
    if len(good) == 1:
        return good[0][0]
    named = [o for o, k in good if (country == "US" and re.search(r"\b(?:usa|us|united states|america)\b", re.sub(r"\bu\.s\.(?:a\.)?|\bu\.s\b", "us", o.lower())))
             or (country == "CA" and re.search(r"\bcanad", o, re.I))]
    if len(named) == 1:
        return named[0]
    both = [o for o, k in good if k == {"status", "no_need"}]
    return both[0] if len(both) == 1 else None


_ISO3_ABROAD_RX = re.compile(r"\b(?:ESP|DEU|IND|ISR|NLD|BRA|ITA|FRA|GBR|POL|MEX|ARG|COL|PER|CHL|ZAF|TUR|UKR|ROU|BGR|CHE|AUT|BEL|SWE|NOR|DNK|FIN|"
                             r"IRL|PRT|GRC|CHN|JPN|KOR|SGP|MYS|IDN|PHL|VNM|THA|AUS|NZL|ARE|SAU)\b")


def _posting_country(row: dict) -> str:
    """The posting's own country, US or CA, from its country, the watcher's geo or its location; "" when abroad or unknown."""
    c, g, loc = (row.get("country") or "").upper(), (row.get("geo") or "").upper(), row.get("location") or ""
    if _FOREIGN_RX.search(loc) or _ISO3_ABROAD_RX.search(loc):
        return ""
    if c in ("US", "USA", "UNITED STATES") or (not c and g == "US"):
        return "US"
    if c in ("CA", "CAN", "CANADA") or (not c and g == "CA"):
        return "CA"
    us, ca = bool(re.search(r"united states|\busa\b", loc, re.I)), bool(re.search(r"\bcanada\b", loc, re.I))
    return "US" if us and not ca else "CA" if ca and not us else ""


def _posting_at_home(row: dict) -> bool:
    """The posting itself is in the US or Canada: its country or the watcher's geo (not his city), unless its location names a
    place abroad ("Berlin, DE" is not Delaware; a place the watcher misses still passes, as everywhere else in the engine)."""
    c, g, loc = (row.get("country") or "").upper(), (row.get("geo") or "").upper(), row.get("location") or ""
    if _FOREIGN_RX.search(loc) or _ISO3_ABROAD_RX.search(loc):
        return False
    return c in ("US", "USA", "UNITED STATES", "CA", "CAN", "CANADA") or g in ("US", "CA") or bool(re.search(r"united states|\busa\b|\bcanada\b", loc, re.I))


def _home_label(label: str) -> bool:
    """The label names the US or Canada ("US", "U.S.", United States, America, Canada; not "with us", not Latin America)."""
    return bool(re.search(r"\bUSA?\b|\bU\.S\.", label or "") or re.search(r"\b(?:in|within|from|to|for|across) the (?:us|u\.s\.?|usa)\b", (label or "").lower()) or
                re.search(r"united states|(?<!latin )(?<!south )(?<!central )(?<!north )(?<!of )\bamerica\b|\bcanad", (label or "").lower()))   # not Bank of America


_VISA = r"(?:stem\s+)?(?:opt|cpt|tn|h-?1-?b|f-?1|j-?1|l-?1|e-?3|o-?1|ead|h-?4)"
# being on or holding a visa ("I am on OPT", "currently on a TN visa", "I hold an H-1B"); not "eligible for a TN visa", not "Not a J-1 holder"
_VISA_STATUS_RX = re.compile(rf"\b(?:on|hold|holding|have)\s+(?:an?\s+|my\s+)?{_VISA}\b|\bcurrent(?:ly)?\s+(?:on\s+)?(?:an?\s+)?{_VISA}\b", re.I)
_NOT_ON_VISA_RX = re.compile(rf"\b(?:not|non|never|no)\b[\s-]+(?:(?:an?|on|currently|current|holding|hold|have)\s+)*{_VISA}\b", re.I)
_I_NEED_RX = re.compile(r"(?<!will )(?<!would )(?<!shall )(?<!do )(?<!nor )\bi\s+(?:require|need)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:work\s+|employment\s+)?"
                        r"(?:sponsorship|visa|permit|authori[sz]ation)\b", re.I)   # not "neither now nor in the future will I require"
# a citizenship of a country other than the two he works in (a US or Canadian one is the rules' to judge, as before)
_CITIZEN_ADJ = {"british": "united kingdom", "indian": "india", "mexican": "mexico", "chinese": "china", "german": "germany", "french": "france",
                "brazilian": "brazil", "nigerian": "nigeria", "pakistani": "pakistan", "filipino": "philippines", "korean": "south korea"}


def _false_status(ctx: Context, option: str, free: bool) -> bool:
    """The option says something about his status that answers.yaml contradicts: a visa he is on, another citizenship, not
    being authorized where he is, or (where he needs nothing) needing a visa or permit."""
    t = _NO_NEED_PHRASE_RX.sub(" ", re.sub(r"\bu\.s\.(?:a\.)?|\bu\.s\b", "us", (option or "").lower()))   # not "no TN/H-1B visa needed"
    t = _NOT_ON_VISA_RX.sub(" ", t)   # not "Not a J-1 Visa Holder"
    if _VISA_STATUS_RX.search(t) or (free and _I_NEED_RX.search(t)):
        return True
    raw = _g(ctx.a, "identity", "citizenship")
    cits = [str(c).lower() for c in (raw if isinstance(raw, (list, tuple)) else [raw] if raw else [])]
    for adj, country in _CITIZEN_ADJ.items():
        if cits and re.search(rf"(?<!non-)(?<!not a )\b{re.escape(adj)} citizen", t) and country not in cits:
            return True
    m = re.search(r"\bnot\s+(?:legally\s+|currently\s+)?(?:authori[sz]ed|eligible|permitted)\s+to\s+work\s+in\s+(?:the\s+)?(us|usa|united states|canada)\b", t)
    if m:
        v = ctx.val("work_authorization", "canada" if m.group(1) == "canada" else "us", "authorized")
        return bool(v and v != "SET_ME" and is_yes(v))
    return False


def _bare_yes_no(f: Field) -> bool:
    """No options (a box, a text field) or only a bare Yes and No."""
    return not f.options or (len(f.options) >= 2 and all(_BARE_YN_RX.match(o) for o in f.options))


def _auth_country(ctx: Context, label: str) -> str:
    """The country a work-status label asks about: the one it names, else where he lives when it asks that, else the posting's."""
    if re.search(r"\bcanad", label):
        country = "CA"
    elif re.search(r"\b(u\.?s\.?a?\b|united states|america)", label):
        country = "US"
    elif re.search(r"\b(u\.?k\.?|united kingdom|britain|british|england|ireland|germany|france|netherlands|spain|italy|"
                   r"australia|singapore|india|japan|mexico|brazil|switzerland|sweden|poland|israel|\beu\b|europe)\b", label):
        country = "OTHER"   # a country he holds no work status in: work_authorization.other
    elif re.search(r"(country|location|place) (where |in which |that )?you (currently |presently )?(reside|live|are (located|based))|country of residence", label) \
            and ctx.home()[2]:
        country = {"Canada": "CA", "United States": "US"}.get(ctx.home()[2], "OTHER")
    else:
        country = ctx.country
    return country


def _auth(ctx: Context, f: Field, which: str) -> Answer:
    """Work authorization or sponsorship for the posting's country."""
    label = f.label.lower()
    whole = _whole_label(f.label)
    # a label that names the US or Canada, or a posting there: "this country" and a label with no place mean the posting's country
    home = _home_label(f.label) or _posting_at_home(ctx.row)
    if re.search(r"\bthis country\b|\bthe country (?:where|in which|the)\b|\bthe location where\b", whole) and not _posting_at_home(ctx.row):
        home = False   # "this country" is the posting's country, whatever else the label names
    reading = None   # (what the label asks, whether it asks it in the negative): only for the wordings above
    if not home:
        pass
    elif which == "authorized" and _bare_yes_no(f) and _NEED_AUTH_LABEL_RX.match(whole):
        reading = ("needs_sponsorship", False)
    elif which == "needs_sponsorship" and _bare_yes_no(f) and _STATUS_WITHOUT_LABEL_RX.match(whole):
        reading = ("authorized", False)
    elif which == "needs_sponsorship" and (not f.options or (len(f.options) >= 2 and all(_POLAR_RX.match(o) for o in f.options))) \
            and _NEGATED_NEED_RX.match(whole):
        reading = ("needs_sponsorship", True)
    country = _auth_country(ctx, label)
    if not country:
        return Answer(None, "unknown", "posting country unknown: cannot pick the work-authorization answer")
    key = {"CA": "canada", "US": "us"}.get(country, "other")
    if reading:
        v = ctx.val("work_authorization", key, reading[0])
        if reading[1] and v and v != "SET_ME":
            v = "No" if is_yes(v) else "Yes"
        return _yesno(ctx, f, v)
    v = ctx.val("work_authorization", key, which)
    if f.options and v and v != "SET_ME" and not match_option(v, f.options[:0] + [o for o in f.options if norm(o) in ("yes", "no")]):
        # sentence options: "I am authorized to work ... for any employer" / "I require sponsorship" / "I am not authorized"
        yes = is_yes(v)
        if which == "authorized":
            prefer = (r"any employer|without (restriction|sponsorship|the need)|unrestricted|permanently|citizen|\bauthori[sz]ed\b"
                      if yes else r"not (legally )?authori[sz]ed|require (a )?(visa|sponsorship)|will require|not eligible")
            avoid = r"\bnot\b|only|require|unknown|sponsor" if yes else r"\bam authori[sz]ed|any employer|unknown"
        else:   # needs_sponsorship
            prefer = (r"\brequire|will need|need (a |an )?(visa|sponsorship)|yes" if yes
                      else r"(do not|don't|will not|won't|not) (require|need)|no sponsorship|without sponsorship|\bno\b")
            avoid = r"(do not|don't|will not|won't|not) (require|need)|no sponsorship" if yes else r"^(yes|i (will )?require|i need)|unknown|visa holder|on a visa"
            if not yes and country == "US":   # "U.S. citizen or permanent resident: no sponsorship needed" says it best
                for o in f.options:
                    if re.search(r"citizen|permanent resident|green card", o, re.I) and not re.search(r"\bnot\b|non-?citizen", o, re.I):
                        return Answer(o, "rule")
        free = yes if which == "authorized" else not yes   # authorized there and needs nothing
        for o in f.options:
            if re.search(prefer, o, re.I) and not re.search(avoid, o, re.I) and not _false_status(ctx, o, free):
                return Answer(o, "rule")
        a = _yesno(ctx, f, v)
        said = a.value if isinstance(a.value, str) else ""   # what the pick says, without its "no sponsorship needed"
        said_needs = _NEED_IN_PICK_RX.search(_NO_NEED_PHRASE_RX.sub(" ", re.sub(r"\bu\.s\.(?:a\.)?|\bu\.s\b", "us", said, flags=re.I)))
        asks_need = which == "needs_sponsorship" or bool(re.match(r"^\W*(?:[a-z][^,?.;:]{0,80},\s*)?(?:will|would|do|does) you "
                                                                   r"(?:now or in the future |ever )?(?:need|require)\b", whole))
        wrong = a.value in (None, "") or bool(said and (_CLAIMS_A_NEED_RX.match(said) or _UNSURE_RX.match(said) or said_needs
                                                        or (asks_need and re.match(r"^\W*yes\b", said, re.I)) or _false_status(ctx, said, free)))
        if free and wrong and home and not _FOREIGN_RX.search(f.label) and _label_places_home(f.label):
            # the rules picked a need or a doubt he doesn't have ("I require a Visa", super{set}'s "Need CPT/OPT, university has
            # confirmed"), or nothing: the option that says what answers.yaml says, if one does
            cond = re.match(r"^\W*if you (?:will |would )?(?:require|need)\b", whole) or \
                re.search(r"\bif you do not (?:require|need)\b[^.?!]*\b(?:select|choose|pick|answer|mark)\s+['\"]?(?:not applicable|n/?a|none)\b", whole)
            asked = country if (_home_label(f.label) or country == "OTHER") else (_options_country(f.options) or _posting_country(ctx.row) or country)
            o = _pick_true_option(f.options, asked, asks_need) or \
                (next((x for x in f.options if _NOT_APPLICABLE_RX.match(x)), None) if cond else None)
            if o:
                return Answer(o, "rule")
            if a.value not in (None, ""):
                return Answer(None, "protected", "no option says what answers.yaml says")   # never a need or a doubt he doesn't have
        return a
    return _yesno(ctx, f, v)


_CPT_NONE_RX = re.compile(r"^\W*(?:none(?: of the above)?|neither|not applicable|n/?a|does not apply|not (?:needed|required|necessary)|none (?:needed|required))\W*$", re.I)
_CPT_NA_IN_RX = re.compile(r"\bn/?a\b|not applicable|not needed|not required|does not apply|\bneither\b", re.I)
_CPT_CLAIM_RX = re.compile(r"^\W*(?:(?:yes|i will need|i'll need|i need|i require|need|needs|requires?|both)\b|(?:stem )?opt\b|cpt\b|ead\b|[fjm]-?1\b|h-?1-?b\b|"
                           r"international student|i'?m on [fjm]-?1)", re.I)


def _cpt_need(ctx: Context, f: Field) -> Answer:
    """"Would you need CPT/OPT to work in the US?": CPT and OPT are US work permits for students on a visa, so he needs neither
    exactly when answers.yaml says he needs no US sponsorship, wherever the posting is."""
    if not _CPT_NEED_LABEL_RX.match(_whole_label(f.label)):
        return Answer(None, PASS)
    v = ctx.val("work_authorization", "us", "needs_sponsorship")
    if not v or v == "SET_ME" or is_yes(v):
        return Answer(None, PASS)
    if _bare_yes_no(f):
        return _yesno(ctx, f, "No")
    # a bare "No", "None"/"N/A"/"Not needed", else the one option that says he is authorized in the US or needs nothing
    na = [x for x in f.options if _CPT_NA_IN_RX.search(x) and not re.search(r"\b(?:will|would)\s+(?:need|require)|\bbut\b|\blater\b|\buntil\b", x, re.I)]
    o = next((o for o in f.options if _BARE_YN_RX.match(o) and norm(o) == "no"), None) or next((o for o in f.options if _CPT_NONE_RX.match(o)), None) or \
        (na[0] if len(na) == 1 else None)   # "CPT/OPT N/A \u2013 US citizen", "EAD \u2013 not applicable", "Need neither"
    if not o and (_home_label(f.label) or _posting_at_home(ctx.row)) and not _FOREIGN_RX.search(f.label) and _label_places_home(f.label):
        # an option with no place speaks of the country the label names, else the posting's; one that names the US, of the US
        here = (_auth_country(ctx, f.label.lower()) if _home_label(f.label) else "") or _posting_country(ctx.row) or ctx.country or "US"
        us_named = [x for x in f.options if re.search(r"\b(?:usa|us|united states)\b", re.sub(r"\bu\.s\.(?:a\.)?|\bu\.s\b", "us", x.lower()))]
        o = _pick_true_option(f.options, here, True) or _pick_true_option(us_named, "US", True)
    if o:
        return Answer(o, "rule")
    # every option claims CPT/OPT or speaks only of Canada (CPT and OPT are US permits): a stop, never "CPT"
    if all(_CPT_CLAIM_RX.match(x) or (re.search(r"\bcanad", x, re.I) and not re.search(r"\b(?:usa|us|u\.s\.|united states)\b", x, re.I)) for x in f.options):
        return Answer(None, "protected", "no option says he needs no CPT/OPT")
    return Answer(None, PASS)   # the rules after this one, then the assumed last resort, as before


def _month_text(f: Field, month: int) -> str:
    """'12' for an input that asks for MM, 'December' otherwise."""
    hint = f"{(f.raw or {}).get('placeholder', '')} {f.label}".lower()
    return f"{month:02d}" if re.search(r"\bmm\b", hint) else month_name(month)


def _month_year(f: Field, month: int, year: int, part: str, source: str) -> Answer:
    want = _month_text(f, month) if part == "month" else str(year)
    if f.options:
        if part == "month":
            o = match_option(month_name(month), f.options) or match_option(month_name(month)[:3], f.options)
        elif part == "year":
            named = [x for x in f.options if re.search(rf"\b{_WHEN}\b", x, re.I) and dates_in(x)]   # "Spring 2027", "Spring 2028", "Other"
            o = next((x for x in named if date_fits(x, (year, month))), None) if named else match_option(want, f.options)
            if not o and named:
                o = next((x for x in f.options if re.match(r"\s*(other|none of)\b", x, re.I)), None)
        else:
            o = match_option(f"{month_name(month)} {year}", f.options) or match_option(f"{month_name(month)[:3]} {year}", f.options)
        if not o and part != "month":
            o = next((x for x in f.options if re.search(r"20\d\d", x) and date_fits(x, (year, month))), None)
        return Answer(o, source) if o else Answer(None, "unknown", f"no option {want!r}")
    if part == "both":
        return Answer(f"{month_name(month)} {year}", source)
    return Answer(want, source)


def _grad_part(ctx: Context, f: Field, part: str) -> Answer:
    my = parse_month_year(ctx.graduation())
    if not my:
        return Answer(None, "unknown", "no graduation date on the row")
    return _month_year(f, my[0], my[1], part, "row")


def _edu_start(ctx: Context, f: Field, part: str) -> Answer:
    my = parse_month_year(ctx.val("education", "start"))
    if not my:
        return Answer(None, "unknown", "no education.start in answers.yaml")
    return _month_year(f, my[0], my[1], part, "rule")


def _is_education_date(f: Field) -> bool:
    """Greenhouse's education rows ('start-month--0', aria-label 'Start Date Month') and any field inside an
    education/school block: a start date there is when the degree began, not when he can start work."""
    raw = f.raw or {}
    ident = f"{f.id} {raw.get('name', '')} {raw.get('id_attr', '')}".lower()
    return bool(re.search(r"\bedu|school|degree", f"{ident} {f.label.lower()}") or re.match(r"^(start|end)[-_]?(date[-_]?)?(month|year)", ident.strip())
                or re.match(r"^(start|end) date (month|year)$", f.label.strip(), re.I))


def _graduates(ctx: Context) -> tuple[int, int] | None:
    """(year, month) of the graduation date, to compare with the dates in a question."""
    my = parse_month_year(ctx.graduation())
    return (my[1], my[0]) if my else None


def _graduated(ctx: Context) -> bool:
    g = _graduates(ctx)
    return bool(g and g < (ctx.today.year, ctx.today.month))


def _yesno_question(f: Field) -> bool:
    """A question a yes or a no answers: it offers both, or it is a text box whose question asks for one."""
    if f.options:
        return _yn(f)
    ask = the_question(f.label)
    return f.kind in ("text", "textarea") and bool(re.match(r"(do|does|did|are|is|was|were|have|has|had|will|would|can|could|should|may)\b", ask, re.I) and ask.endswith("?"))


_STUDY_RX = re.compile(r"(?:degree|bachelor[\u2019']?s?|master[\u2019']?s?|diploma|major(?:ing)?|studying|enrolled|program)(?: degree| program)? in (?:an? |the )?(?P<o>[^?.;:(]+)", re.I)


def _other_field(ctx: Context, label: str) -> bool:
    """The question asks for a degree in a field that is not the saved major ("a degree in Design or a related field")."""
    m = _STUDY_RX.search(label or "")
    if not m:
        return False
    items = [norm(x) for x in re.split(r",|/|\band\b|\bor\b", re.split(r"\b(?:at an?|from|with|by|between|and expect|graduating|who|that)\b", m.group("o"))[0])]
    items = [x for x in items if x and not re.search(r"related|similar|equivalent|relevant|other|field|program|degree|school|college|universit|"
                                                     r"institution|accredited|year|full|part|any|united states|canada|fall|spring|summer|winter|\d", x)]
    major = norm(ctx.val("education", "major"))
    own = {major, *major.split()} | ({"management", "commerce", "business management"} if "business" in major else set())
    return bool(items) and not any(x in own or major in x for x in items)


def _studies(ctx: Context, f: Field) -> Answer:
    """Yes/No questions about being a student and about degrees, from the saved degree, school and graduation date:
    the bachelor's is in progress until then, a higher degree is a no, another field of study is not settled here."""
    low = f.label.lower()
    if AUTH_RE.search(f.label):   # "...a student visa?" is about work status
        return Answer(None, PASS)
    if f.options and any(re.match(r"\s*i (will|am) (be )?(not )?(be )?(currently )?enrolled", x, re.I) for x in f.options):
        # "I will be enrolled in a bachelor's program (in engineering) by the start": the one that is true
        yes = [x for x in f.options if re.search(r"bachelor|undergrad", x, re.I) and not re.search(r"\bnot\b", x, re.I) and not _other_field(ctx, x)]
        no = [x for x in f.options if re.search(r"\bnot\b|none of", x, re.I)]
        return Answer((yes or no or [None])[0], "rule" if yes or no else "unknown")
    if f.options and not _yn(f) and re.search(r"student|enrol|education(al)? status", low):   # "Which describes you?": a current undergraduate
        for rx in (r"undergrad|bachelor", r"current(ly)?( a)? (student|enrolled)|(student|enrolled).{0,20}current|^student\b|full[- ]time student"):
            o = next((x for x in f.options if re.search(rx, x, re.I) and not re.search(r"\bnot\b|former|recent|graduated", x, re.I)), None)
            if o:
                return Answer(o, "rule")
    if not _yesno_question(f) or re.match(r"\s*if\b", low) or re.search(r"experience (with|in|working)|worked with|international student", low):
        return Answer(None, PASS)
    grad = _graduates(ctx)
    under = re.search(r"bachelor|undergrad|\bbba\b|college|universit|student|(any|a|your|the) degree|degree[- ]seeking|degree program|education program", low)
    higher = re.search(r"master|\bmba\b|\bph\.?\s?d|doctor|(?<!under)graduate (degree|program|student|school|level)|\bj\.?d\b|(law|medical) (school|degree|student)", low)
    if re.search(r"high school|secondary school|\bged\b", low) and not re.search(r"bachelor|undergrad|college|universit", low):
        # "a high school diploma or equivalent": yes, in university since; "currently enrolled in high school": no
        return _yesno(ctx, f, "No" if re.search(r"current|student|enrolled|attend", low) else "Yes")
    if higher and not re.search(r"bachelor|undergrad|\bbba\b", low):
        return _yesno(ctx, f, "No")
    if not (under or higher):
        return Answer(None, PASS)
    if _other_field(ctx, f.label):
        return Answer(None, "unknown", f"asks for another field than {ctx.val('education', 'major')}")
    place = _school_in(ctx, low)
    fits = date_fits(f.label, grad) if grad and re.search(r"graduat|complet|finish|conferr|obtain|class of|will (you )?have|degree by", low) else None
    pursuing = re.search(r"pursu|current|enrolled|working (toward|on)|candidate|in progress|studying|will you|expect|on track|graduating|student|attend", low)
    if place is False or fits is False or (not pursuing and not _graduated(ctx) and fits is None):   # "Do you have a bachelor's degree?": not yet
        return _yesno(ctx, f, "No")
    return _yesno(ctx, f, "Yes")


def _school_in(ctx: Context, low: str) -> bool | None:
    """Whether the school is in the country a question names ("an accredited U.S. university"): None when it names none."""
    us = re.search(r"(\bu\.?s\.?(a\.?)?\b|united states|american)[- ]?(based )?(\w+ ){0,2}(universit|college|institution|school)|"
                   r"(universit\w*|college|institution|school)\b.{0,60}(located |based )?(in|within) (the )?(u\.?s\.?(a\.?)?\b|united states)", low)
    ca = re.search(r"canad\w* (\w+ ){0,2}(universit|college|institution|school)|(universit\w*|college|institution|school)\b.{0,60}(in|within) (the )?.{0,20}canada", low)
    if not (us or ca):
        return None
    country = split_place(ctx.val("education", "school_location"))[2]
    return bool((us and country == "United States") or (ca and country == "Canada"))


def _school_place(ctx: Context, f: Field) -> Answer:
    """Where the school is (education.school_location): its city, province or country, or whether it is in the US."""
    low, v = f.label.lower(), ctx.val("education", "school_location")
    if not v:
        return Answer(None, PASS)
    city, region, country = split_place(v)
    if _yn(f):
        here = _school_in(ctx, low)
        return _yesno(ctx, f, "Yes" if here else "No") if here is not None else Answer(None, PASS)
    want = country if re.search(r"\bcountry\b", low) else region if re.search(r"\b(state|province|region)\b", low) and "city" not in low else \
        city if re.search(r"\bcity\b", low) and not re.search(r"state|province|country", low) else v
    if f.options:
        o = pick_country(country, f.options) if want == country else match_option(want, f.options)
        return Answer(o, "rule") if o else Answer(None, "unknown", f"no option for {want}")
    return Answer(want, "rule")


def _after_internship(ctx: Context, f: Field) -> Answer:
    """"Will you be returning to school after the internship?": the graduation date against the end of that summer."""
    if not _yesno_question(f):
        return Answer(None, PASS)
    grad, fits = _graduates(ctx), None
    if grad and dates_in(f.label):
        fits = dates_in(f.label)[0][0] <= grad   # enrolled in Fall 2027: the degree ends in or after that term
    elif grad:
        y = re.search(r"\b(20\d\d)\b", ctx.row.get("title") or "") or re.search(r"\b(20\d\d)\b", ctx.val("availability", "start_date"))
        fits = grad > (int(y.group(1)) if y else ctx.today.year, 8)
    if fits is None or re.search(r"\b(two|three|2|3) (more |full )?(semester|term|quarter|year)", f.label, re.I):
        return Answer(None, "unknown", "depends on the graduation date")
    return _yesno(ctx, f, "Yes" if fits else "No")


def _double_degree(ctx: Context, f: Field) -> Answer:
    v = ctx.val("education", "double_degree") or "No"
    if _yesno_question(f):
        return _yesno(ctx, f, v)
    if is_yes(v):
        return Answer(None, "unknown")
    if f.options:   # "Second major": none
        o = next((x for x in f.options if re.search(r"^(none|n/?a|no)\b|not applicable", x, re.I)), None)
        return Answer(o, "rule") if o else Answer(None, "skip" if not f.required else "unknown", "no second degree")
    return Answer("N/A", "rule") if f.required else Answer(None, "skip", "no second degree")


def _same_words(a: str, b: str) -> bool:
    """One saved certificate against an option: 'SQL (TestDome)' and 'TestDome SQL Certificate'."""
    def core(x):
        return {w for w in re.findall(r"[a-z0-9+#]+", x.lower()) if w not in ("certificate", "certification", "certified", "professional", "in", "of", "the", "and", "exam", "course")}
    x, y = core(a), core(b)
    return bool(x and y) and (x <= y or y <= x)


_CERT_FILLER = set("are is you your do have has had hold holding obtained earned possess received completed passed got a an the any in of for with from by to and "
                   "or currently current active valid up date certified certification certifications certificate certificates credential credentials license "
                   "licenses licence licences licensed licenced professional relevant industry other designation designations recognized please indicate if "
                   "whether as at on s exam course training".split())


def _certified(certs: list[str], label: str) -> bool | None:
    """Whether a yes/no question about certificates is about a saved one: "certified in Blue Prism", "a Google Analytics
    certificate". True for a question that names none ("any certifications?"), None when it points at the posting's list."""
    asked = {w for w in re.findall(r"[a-z0-9+#]+", label.lower())} - _CERT_FILLER
    if not asked:
        return bool(certs)
    for c in certs:
        words = set(re.findall(r"[a-z0-9+#]+", c.lower())) - _CERT_FILLER
        name = set(re.findall(r"[a-z0-9+#]+", re.sub(r"\(.*?\)", "", c).lower())) - _CERT_FILLER
        if asked <= words or len(name) > 1 and name <= asked:
            return True
    return None if re.search(r"\b(required|necessary|listed|mentioned|described|above)\b", label, re.I) else False


def _credential(ctx: Context, f: Field) -> Answer:
    """"Do you hold a CPA?", "Are you a CFA charterholder?": the certifications in answers.yaml are all there are, so a
    credential that is not one of them is a No. Being willing to get one, or working on one, is another question."""
    if not _yesno_question(f) or READY_RE.search(f.label) or re.search(r"\b(pursu|working (on|toward)|stud(y|ying) for|enrolled|plan|interested|able to obtain|obtain)", f.label, re.I):
        return Answer(None, PASS)
    certs = [str(c) for c in (_g(ctx.a, "education", "certifications", default=[]) or [])]
    return _yesno(ctx, f, "Yes" if _certified(certs, f.label) else "No")


def _certifications(ctx: Context, f: Field) -> Answer:
    """The saved certifications and no others: a list box gets them, a yes/no gets Yes for one of them and No for any
    other. "I certify that..." is a statement, not this question."""
    low = f.label.lower()
    if re.search(r"\b(i|you) (hereby )?(certify|understand|agree|acknowledge)|certif(y|ies)(ing)? that|certification (and|&) (authorization|signature|release|acknowledg)|birth cert", low):
        return Answer(None, PASS)
    certs = [str(c) for c in (_g(ctx.a, "education", "certifications", default=[]) or [])]
    if re.match(r"\s*if\b", low) and not f.required:
        return Answer(None, "skip")
    if _yesno_question(f):
        got = _certified(certs, f.label)
        return Answer(None, "unknown", "the posting names the certification it means") if got is None else _yesno(ctx, f, "Yes" if got else "No")
    if f.options:
        mine = [o for o in f.options if any(_same_words(c, o) for c in certs)]
        if mine:
            return Answer(mine if f.kind == "multiselect" else mine[0], "rule")
        o = next((x for x in f.options if re.search(r"^(none|n/?a|no)\b|not applicable|none of", x, re.I)), None)
        return Answer(o, "rule") if o else Answer(None, "skip" if not f.required else "unknown", "none of the saved certifications is listed")
    return Answer(", ".join(certs), "rule") if certs else Answer("N/A", "rule") if f.required else Answer(None, "skip")


_TONGUES = ("spanish|french|mandarin|cantonese|chinese|hindi|urdu|punjabi|bengali|arabic|german|portuguese|italian|russian|japanese|korean|vietnamese|"
            "tagalog|turkish|farsi|persian|polish|dutch|swedish|hebrew|greek|tamil|telugu|gujarati|ukrainian")


def _languages(ctx: Context, f: Field) -> Answer:
    """Spoken languages: English, and whatever standard.languages lists. A question about any other stops until it is saved."""
    low = f.label.lower()
    if re.search(r"programming|coding|scripting|query|markup", low) or \
            ("fluen" in low and not re.search(rf"language|english|\b({_TONGUES})\b", low)):   # "Are you fluent in SQL?"
        return Answer(None, PASS)
    saved = [str(x) for x in (_g(ctx.a, "standard", "languages", default=[]) or [])]
    missing = Answer(None, "protected", "not saved yet: the languages you speak (standard.languages in answers.yaml)")
    asked = re.findall(rf"\b({_TONGUES})\b", low)
    others = re.search(r"(other than|besides|in addition to|apart from|aside from|outside of) english|(additional|second|foreign|another|other) language|bilingual|multilingual", low)
    if _yesno_question(f):
        if "english" in low and not asked and not others:
            return _yesno(ctx, f, "Yes")
        if not saved:
            return missing
        extra = [x for x in saved if x.lower() != "english"]
        return _yesno(ctx, f, "Yes" if (any(a in [x.lower() for x in extra] for a in asked) if asked else bool(extra)) else "No")
    if not saved:
        if not others and re.search(r"(preferred|primary|main|first|native) language|language (preference|of (choice|communication|correspondence))|^language$", low):
            o = match_option("English", f.options) if f.options else "English"
            return Answer(o, "rule") if o else missing
        return missing if f.required else Answer(None, "skip", missing.note)
    want = [x for x in saved if not (others and x.lower() == "english")]
    if f.options:
        mine = [o for o in f.options if any(norm(x) in norm(o) for x in want)] or [o for o in f.options if re.search(r"^(none|n/?a)\b|not applicable", o, re.I)]
        return Answer(mine if f.kind == "multiselect" else mine[0], "rule") if mine else Answer(None, "unknown")
    return Answer(", ".join(want) or "None", "rule")


def _skills_list(ctx: Context, f: Field) -> Answer:
    """"Which of these tools have you used?": the ones bank.yaml lists, never another."""
    if f.options and not _yn(f):
        mine = [o for o in f.options if known_skill(o)]
        if mine:
            return Answer(mine if f.kind == "multiselect" else mine[0], "rule")
    return Answer(None, PASS)


# The whole label is a plain opt-in to future roles: "Do you consent to being considered for future opportunities at super{set} and its
# portfolio companies that may align with your skills and experience?" Anything more ("and to Acme processing your data", "Selecting No
# ends your application") keeps the old answer.
_FUTURE_ROLES_CONSENT_RX = re.compile(r"^\W*(?:do you|i)\s+(?:hereby\s+)?(?:give (?:your|my) consent|consent|agree)\s+to\s+(?:being|be)\s+(?:considered|contacted)\s+"
                                      r"(?:for|about)\s+(?:future|other)\s+(?:job\s+|career\s+|employment\s+)?(?:opportunities|roles|openings|positions)"
                                      r"(?:\s+at\s+(?:(?!\W*(?:and|or|to|for|including|such|as|by|if|in|on|with|within|that|which|who|based|yes|no|not|unless|"
                                      r"answer|select|choose|required|mandatory|withdraw\w*|ends?)\b)[^\s?.;:,]+\s*){1,5}?)?"
                                      r"(?:\s*and\s+(?:its|their)\s+(?:portfolio|affiliated|partner|sister|group|related)\s+(?:companies|firms|entities))?"
                                      r"(?:\s*that\s+(?:may\s+|might\s+|could\s+)?(?:align|match|fit)\s+(?:with\s+)?(?:your|my)\s+(?:skills|experience|background|profile|qualifications)"
                                      r"(?:\s+and\s+(?:skills|experience|background|interests|qualifications))?)?\s*[?.]?\s*$", re.I)
_CLAIM_WORDS_RX = re.compile(r"\b(?:do|did) you (?:have|possess|hold|know|use)\b|\bhave you\b|\b(?:i|you) (?:have|am|are)\b|\byou(?:'re|'ve)\b|"
                             r"\d+\s*\+?\s*(?:years?|yrs?)\b|\byour (?:experience|skills?) (?:includes?|meets?|covers?)\b", re.I)


def _skill(ctx: Context, f: Field) -> Answer:
    """"Do you have experience with SQL?": Yes when bank.yaml lists it, No when it asks for more years than the saved ones,
    and otherwise not settled here (Claude reads the experience file; without Claude the form stops)."""
    if not _yn(f):
        return Answer(None, PASS)
    try:
        years = float(re.sub(r"[^0-9.]", "", str(ctx.val("standard", "years_of_experience") or "0")) or 0)
    except ValueError:
        years = 0.0
    v = skill_answer(f.label, years)
    if v is None and f.options and _bare_yes_no(f) and _FUTURE_ROLES_CONSENT_RX.search(_whole_label(f.label)) \
            and not _CLAIM_WORDS_RX.search(f.label):
        # "Do you consent to being considered for future opportunities ... that may align with your skills and experience?"
        # (super{set}, Dec 28: it stopped the form) is an opt-in, not a skill: No when the form insists, left when optional,
        # as the consent rule answers opt-ins to future roles
        return _yesno(ctx, f, "No") if f.required else Answer(None, "skip", "optional opt-in left as it is")
    return _yesno(ctx, f, "Yes" if v else "No") if v is not None else Answer(None, "unknown", "not in the experience file's skills")


_YEAR_NAMES = {1: r"freshm[ae]n|\b(first|1st)[- ]year", 2: r"sophomore|\b(second|2nd)[- ]year", 3: r"\bjuniors?\b|\b(third|3rd)[- ]year|penultimate",
               4: r"\bseniors?\b|\b(fourth|4th|final)[- ]year"}


def _class_year(ctx: Context, f: Field) -> Answer:
    """Year of study. "Rising" means the year that starts after this one: a 3rd-year student is a rising senior."""
    v, low = ctx.val("education", "year_of_study"), f.label.lower()
    n = int((re.search(r"\d", v) or ["0"])[0])
    if _yesno_question(f):
        asked = {k for k, rx in _YEAR_NAMES.items() if re.search(rx, low)}
        return _yesno(ctx, f, "Yes" if (n + 1 if "rising" in low else n) in asked else "No") if asked and n else Answer(None, PASS)
    if f.options and n:
        o = match_option(v, f.options)
        for want, rising in ((n, False), (n + 1, True)):
            o = o or next((x for x in f.options if re.search(_YEAR_NAMES.get(want, r"$^"), x, re.I) and ("rising" in x.lower()) == rising), None)
        return Answer(o, "rule") if o else Answer(None, "unknown", f"no option for {v}")
    return _yesno(ctx, f, v)


def _school(ctx: Context, f: Field) -> Answer:
    school, low = ctx.val("education", "school"), f.label.lower()
    if re.search(r"highest level|level of school|\bwhen\b|graduat|expected (completion|end)|\be-?mail\b", low) or sum(bool(dates_in(o)) for o in f.options or []) >= 2:
        return Answer(None, PASS)
    if _yn(f):
        return Answer(None, "unknown", "a yes/no question about school that nothing saved settles")
    if re.search(r"high school|secondary school", low) and not re.search(r"universit|college", low):
        return Answer(None, "unknown" if f.required else "skip", "the high school is not saved")
    if re.search(r"(law|medical|business|(?<!under)graduate|grad) school", low) and not re.search(r"undergrad|universit|college", low):
        return Answer("N/A", "rule") if f.required and not f.options else Answer(None, "skip" if not f.required else "unknown", "no graduate school")
    if f.kind == "combobox":   # a typeahead (Greenhouse's school picker): the fill types the name and picks the match
        return Answer(school, "rule")
    if f.options:
        o = match_option(school, f.options)
        if o:
            return Answer(o, "rule")
        for alt in ("Other", "Other / Not listed", "Not listed"):
            o = match_option(alt, f.options)
            if o:
                return Answer(o, "rule", f"school not in list; chose {o!r}")
        return Answer(None, "unknown", "school not in the list")
    return Answer(school, "rule")


def _degree(ctx: Context, f: Field) -> Answer:
    if f.options:
        low = f.label.lower()
        if not _graduated(ctx) and re.search(r"complet|attain|obtained|earned|achieved|received|awarded|\bheld\b", low) \
                and not re.search(r"pursuing|current|enrolled|expect|in progress|will", low):
            # "Highest level of education completed": the bachelor's is not finished yet, so it is not claimed
            for rx in (r"(bachelor|undergrad|college|universit|degree).{0,40}(in progress|pursuing|current|candidate|not complete|incomplete)|"
                       r"(in progress|pursuing|currently|working toward).{0,40}(bachelor|undergrad|college|universit|degree)",
                       r"some (college|universit|post-?secondary|undergrad)|(college|universit).{0,12}no degree|current(ly)? (enrolled|a? ?student)",
                       r"high school|secondary|\bged\b"):
                o = next((x for x in f.options if re.search(rx, x, re.I) and not re.search(r"some (high|secondary)|(no|less than|below|did not|without)\b", x, re.I)), None)
                if o:
                    return Answer(o, "rule")
        for want in (ctx.val("education", "degree_level"), "Bachelor's", "Bachelor", "Undergraduate", "BBA", "BA"):
            o = match_option(want, f.options)
            if o:
                return Answer(o, "rule")
        return Answer(None, "unknown", "no bachelor option")
    return Answer(ctx.val("education", "degree"), "rule")


def _gpa(ctx: Context, f: Field) -> Answer:
    label = f.label.lower()
    if re.search(r"graduate|master|doctor|phd|mba|law school|medical", label) and not re.search(r"undergrad", label):
        for alt in ("N/A", "Not applicable", "Not Applicable", "None"):   # no graduate degree
            o = match_option(alt, f.options) if f.options else None
            if o:
                return Answer(o, "rule")
        return Answer(None, "skip", "no graduate degree")
    if not f.required:
        return Answer(None, "skip", "GPA only when required")
    v4 = ctx.val("education", "gpa_4")
    if not _yn(f) and (re.search(r"percent|%|out of 100|/ ?100\b", label) or any("%" in o for o in f.options or [])):
        pct = str(_g(ctx.a, "education", "gpa_percent") or "").strip()
        if not re.fullmatch(r"\d{2,3}(\.\d+)?", pct):
            return Answer(None, "unknown", "a percentage is wanted: education.gpa_percent in answers.yaml is blank")
        if not f.options:
            return Answer(pct, "rule")
        for o in f.options:
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", o)]
            if len(nums) >= 2 and min(nums) <= float(pct) < max(nums) + 1 or len(nums) == 1 and re.search(r"\+|above|over|higher|or more", o, re.I) and float(pct) >= nums[0]:
                return Answer(o, "rule")
        return Answer(None, "unknown", "no range fits the saved percentage")
    if f.options or re.search(r"4\.0|/\s*4|four", label):
        # a dropdown of ranges ("3.5 - 4.0") or an explicit 4.0 scale: only the 4.0-scale value fits
        if not v4 or v4 == "SET_ME":
            return Answer(None, "set_me" if v4 == "SET_ME" else "unknown", "form wants a 4.0-scale GPA (education.gpa_4)")
        if not f.options:
            return Answer(v4, "rule")
        try:
            g = float(v4)
        except ValueError:
            return Answer(None, "unknown", "education.gpa_4 is not a number")
        if _yn(f):   # "Do you have a minimum 3.0 GPA?"
            least = re.search(r"\b([0-4]\.\d+)\b", f.label)
            return _yesno(ctx, f, "Yes" if g >= float(least.group(1)) else "No") if least else Answer(None, "unknown", "which GPA it asks for is not clear")
        for opt in f.options:
            nums = [x for x in map(float, re.findall(r"\d+(?:\.\d+)?", opt)) if x <= 5]
            if len(nums) >= 2 and min(nums) <= g <= max(nums):
                return Answer(opt, "rule")
            if len(nums) == 1 and re.search(r"\+|above|higher|or more|and up", opt.lower()) and g >= nums[0]:
                return Answer(opt, "rule")
        return Answer(None, "unknown", "no GPA range fits")
    v = ctx.val("education", "gpa")   # a required free-text GPA box: the 4.0-scale figure, which is what forms expect
    if v4 and v4 != "SET_ME":
        return Answer(v4, "rule")
    return Answer(v, "rule") if v and v != "SET_ME" else Answer(None, "unknown")


_SETTINGS = {"onsite": r"on-?\s?site|in[- ](office|person)|\boffice\b", "hybrid": r"hybrid", "remote": r"remote|work from home|\bwfh\b"}


def _work_setting(ctx: Context, f: Field) -> Answer:
    """Onsite, hybrid and remote: location.work_setting says yes to all of them. A list of settings gets every one of them;
    a single choice gets "no preference" when offered, else the posting's own setting."""
    v, low = ctx.val("location", "work_setting"), f.label.lower()
    if v == "SET_ME" or not v:
        return Answer(None, "set_me" if v else "unknown")
    if not re.search(r"yes to all|no preference|any|flexible|open", v, re.I):   # one saved setting: matched as it is
        return _yesno(ctx, f, v)
    if _yesno_question(f):
        only = re.search(r"\b(do|will|would) you (require|need)\b.{0,40}(remote|hybrid|work from home)|only (open|available|interested|looking|willing)|"
                         r"unable to (work|commute|come)|(remote|hybrid)\w* .{0,20}a requirement", low)
        ways = [x for x in f.options or [] if re.match(r"\s*yes\b", x, re.I)]
        if len(ways) > 1 and not only:   # "Yes- Somerville only", "Yes- Devens only", "Yes- either location"
            city = _posting_place(ctx)[0]
            return Answer(next((x for x in ways if re.search(r"\b(either|any|both|all)\b", x, re.I)), None)
                          or next((x for x in ways if city and re.search(rf"\b{re.escape(city)}\b", x, re.I)), None) or ways[0], "rule")
        return _yesno(ctx, f, "No" if only else "Yes")
    if f.options:
        have = {k: next((o for o in f.options if re.search(rx, o, re.I) and not re.search(r"\bnot\b|unable|only", o, re.I)), None) for k, rx in _SETTINGS.items()}
        if f.kind == "multiselect" and any(have.values()):
            return Answer(list(dict.fromkeys(o for o in have.values() if o)), "rule")
        o = next((x for x in f.options if re.search(r"no preference|flexible|\bany\b|\ball\b|open to|either|both", x, re.I)), None)
        if not o:
            job = f"{ctx.row.get('title') or ''} {ctx.row.get('location') or ''}".lower()
            order = (["remote"] if "remote" in job else ["hybrid"] if "hybrid" in job else []) + ["onsite", "hybrid", "remote"]
            o = next((have[k] for k in order if have[k]), None)
        if o:
            return Answer(o, "rule")
        o = next((x for x in f.options if re.match(r"\s*yes\b", x, re.I)), None)   # "Yes, but remote"
        return Answer(o, "rule") if o else Answer(None, "unknown")
    if f.kind in ("text", "textarea") and re.search(r"what|which|preferred|preference", low):
        return Answer("Open to onsite, hybrid or remote", "rule")
    return Answer("Yes", "rule") if not asks_for_words(f.label) else Answer(None, PASS)


def _intern_or_coop(ctx: Context, f: Field) -> Answer:
    """'Intern (3 months) or Co-op (4 months)?': the internship, which is what a summer term is."""
    if f.options:
        o = next((x for x in f.options if re.search(r"intern", x, re.I) and not re.search(r"co-?op", x, re.I)), None) \
            or next((x for x in f.options if re.search(r"intern", x, re.I)), None)
        return Answer(o, "assumed", "assumed: the internship option") if o else Answer(None, "unknown")
    return Answer("Intern", "assumed", "assumed: the internship option")


def _self_rating(ctx: Context, f: Field) -> Answer:
    """A self-rating ('rate your familiarity with AI tools'): one below the top of the scale, never the top, and only for a
    skill bank.yaml lists. Any other skill is not rated: Claude or you decide."""
    if _yn(f):
        return _skill(ctx, f)
    items, _ = asked_skills(f.label)
    if not items or not all(known_skill(x) for x in items):
        return Answer(None, "unknown", "a self-rating for something not in the experience file's skills")
    if not f.options:
        return Answer(None, "unknown")
    opts = [o for o in f.options if not re.search(r"^(select|choose|please|--)", o.strip(), re.I)]
    nums = [(o, float(m.group(1))) for o in opts for m in [re.match(r"\s*(\d+(?:\.\d+)?)", o)] if m]
    if len(nums) >= 3 and len(nums) == len(opts):   # a numeric scale: about 80 percent of the way up
        ordered = sorted(nums, key=lambda x: x[1])
        return Answer(ordered[max(0, round(len(ordered) * 0.8) - 1)][0], "assumed", "assumed: a strong self-rating, not the top")
    for want in ("advanced", "proficient", "strong", "very comfortable", "comfortable", "intermediate", "experienced", "some experience"):
        o = next((x for x in opts if want in x.lower()), None)
        if o:
            return Answer(o, "assumed", "assumed: a strong self-rating, not the top")
    if len(opts) >= 3:
        return Answer(opts[-2], "assumed", "assumed: one below the top of the scale")
    return Answer(None, "unknown")


MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def _test_score(ctx: Context, f: Field) -> Answer:
    """SAT / ACT / GRE: not taken. 'N/A' where a form insists, nothing where it does not."""
    if f.options:
        for alt in ("N/A", "Not applicable", "Did not take", "None", "Prefer not to say"):
            o = match_option(alt, f.options)
            if o:
                return Answer(o, "rule")
        return Answer(None, "unknown", "no 'not taken' option")
    return Answer("N/A", "rule") if f.required and f.kind in ("text", "textarea") else Answer(None, "skip", "test not taken")


# What an assumption may rest on. A willingness, a consent or a preference is a choice, and the standing choice is yes.
# The fixed no's (no conflict of interest, no relatives there, no government post, no criminal record, no non-compete) are
# answers given every time. A fact about the applicant is neither: it is answered from what is saved or not at all.
NEGATIVE_RE = re.compile(r"conflict of interest|\brelatives?\b|family member|\bfriends?\b|government|public official|politically exposed|convict|criminal|"
                         r"felony|sanction|debar|non-?compete|restrictive|bound by|competitor|history with|employment history|"
                         r"(worked|employed|interned) (for|at|by|here)|were you referred|referred by|contact your (current|present|previous) (employer|supervisor|manager)", re.I)
WILLING_RE = re.compile(r"\b(willing(ness)?|open to|okay|ok (with|to)|fine with|comfortable|happy to|interested in|available|availability|flexible|prepared to|ready to|"
                        r"excited|commit|adhere|comply|"
                        r"(able to|can you|could you|will you be able to) (work|start|begin|attend|commit|commute|travel|relocate|join|be|participate|complete|provide|come|make|"
                        r"stay|maintain|meet with|report|access|arrange|get)|would you|works? for you|do you (plan|intend|want|wish|agree|consent|accept|acknowledge|understand|confirm)|"
                        r"please (confirm|acknowledge)|i (hereby )?(agree|consent|accept|acknowledge|understand|confirm|certify|authorize|have (read|reviewed))|have you (read|reviewed|seen)|"
                        r"agree|acknowledge|consent|confirm|understand|aware)\b", re.I)
READY_RE = re.compile(r"\b(willing|prepared|happy|open) to\b|\bwould you (be willing|consider|like)\b", re.I)   # "willing to obtain a certification"
FACT_RE = re.compile(r"experience|proficien|skill|fluen|\blanguages?\b|licen[cs]e|certificat|credential|qualif|degree|diploma|\bgpa\b|(meet|satisfy|fulfil+) (all|each|every|the|our|these)|"
                     r"years? old|\bage\b|at least \d\d\b|\bborn\b|birth|\b(fired|terminated|dismissed|laid off)\b|disciplin|resign|lawsuit|litigation|bankrupt|\bdebts?\b|investigat|suspended|revoked|"
                     r"\b(live|living|reside|residing|residents?|residence|located|based|local)\b|\bserved\b|member of|affiliat|\b(own|used?|using) (a|an|any|our|the)\b|\bsize\b|\bheight\b|\bweight\b|\blift\b|"
                     r"allerg|medical|health condition|vaccin|marital|religio|favou?rite|hobb|\bfan of\b|user ?name|published|\bpatents?\b|"
                     r"have you (ever|previously|had|held|been|worked|managed|led|built|used|taken|completed|attended|participated|interviewed)|(do|did) you (know how|have (a|an|any))\b", re.I)


def assume_default(label: str, options: list[str]) -> str | None:
    """Yes to a willingness, a consent or a preference; No to the fixed no's. None for anything else about the applicant:
    that is never guessed. Only for a Yes/No choice, never for work status or an address (protected before this)."""
    yes, no = match_option("Yes", options), match_option("No", options)
    if not (yes and no):
        return None
    if READY_RE.search(label):
        return yes
    if NEGATIVE_RE.search(label):
        return no
    if WILLING_RE.search(label) and not FACT_RE.search(label):
        return yes
    return None


PLACEHOLDER_RE = re.compile(r"^(select|choose|please (select|choose)|pick one|none selected|-+|\.\.\.)\b|^\s*$|^-+$", re.I)
STEM_RE = re.compile(r"engineer|computer|math|statist|physic|chemis|biolog|data science|information systems|science", re.I)


def _real_options(options: list[str]) -> list[str]:
    return [o for o in options if not PLACEHOLDER_RE.match((o or "").strip())]


_ORDER = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]


def _first_term(ctx: Context, opts: list[str]) -> str | None:
    """Among dated choices ("January to June", "May to July", "Summer 2027", "March"), the first that starts no earlier than
    availability.start_date."""
    first = parse_month_year(ctx.val("availability", "start_date")[:7])
    if not first:
        return None
    dated = []
    for i, o in enumerate(opts):
        spans, m = dates_in(o), re.search(r"\b(" + "|".join(x[:3] + r"(?:" + x[3:] + r")?" for x in _ORDER) + r")\b", o, re.I)
        if m:   # its first month, and the year it names, else the year of the start date
            month = next(k for k, x in enumerate(_ORDER, 1) if x.startswith(m.group(1).lower()[:3]))
            dated.append(((spans[0][0][0] if spans else first[1], month), i, o))
        elif spans:
            dated.append((spans[0][1] if spans[0][0] < (first[1], first[0]) <= spans[0][1] else spans[0][0], i, o))
    after = sorted(x for x in dated if x[0] >= (first[1], first[0]))
    return after[0][2] if after else None


def _pick_option(ctx: Context, low: str, opts: list[str]) -> tuple[str | None, str]:
    """The option for a question with choices that are not Yes/No: what the saved answers say, or the one closest to the
    posting when it is a preference. (None, why) for a fact nothing saved settles."""
    def first(rx: str) -> str | None:
        return next((o for o in opts if re.search(rx, o, re.I)), None)
    title = (ctx.row.get("title") or "")
    if len(opts) == 1 and re.search(r"understand|acknowledge|agree|confirm|accept|consent|^yes\b", opts[0], re.I):
        return opts[0], "assumed: acknowledged"
    if re.search(r"clearance", low):
        return first(r"none|never|no\b|not |n/a") or opts[-1], "assumed: no clearance"
    if re.search(r"pronoun", low):
        return first(r"prefer not|decline|not to|rather not|not specified") or first(r"^other") or opts[-1], "assumed: not stated"
    if re.search(r"gender|race|ethnic|veteran|disab|orientation|transgender|hispanic|identif", low):
        return first(r"decline|prefer not|not to|wish|rather not|not specified|choose not") or opts[-1], "assumed: declined to self-identify"
    if re.search(r"graduat|class of|completion|expected (end|finish)", low):
        grad = str(ctx.row.get("graduation") or _g(ctx.a, "education", "graduation_default") or "")
        my = parse_month_year(grad)
        dated = [(dates_in(o)[0], o) for o in opts if re.search(r"20\d\d", o) and dates_in(o)]
        if my and dated:
            when = (my[1], my[0])
            exact = [o for (a, b), o in dated if a <= when <= b]
            later = sorted((a, o) for (a, b), o in dated if a > when)   # the next date offered, never an earlier one (not a graduate yet)
            other = first(r"^\s*(other|none of)|later|beyond|\bafter\b")
            o = exact[0] if exact else other or (later[0][1] if later else None)
            return o, "assumed: the nearest graduation date offered"
        return first(r"other|later|beyond") or opts[-1], "assumed: the last graduation option"
    if re.search(r"\b(live|lived|living|reside|residing|residen\w+|located|based|local)\b|current (city|location|state|country)", low):
        return None, "where you live is answered from location.current_city only"
    if re.search(r"\bhave you\b|\bdid you\b|\bhad you\b", low):   # what was done before: only an answer that claims nothing
        return first(r"^none\b|none of|^n/?a\b|not applicable|^no\b|prefer not|decline"), "assumed: nothing claimed"
    if re.search(r"experience|proficien|skill|tools?\b|software|certif|licen[cs]e", low):
        return None, "your experience and skills are not guessed"
    if re.search(r"education|degree|qualification", low):
        return first(r"bachelor|undergrad|\bbba\b|\bba\b|\bbs\b") or first(r"some college|college|in progress|current"), "assumed: a bachelor's in progress"
    if re.search(r"start|\bterms?\b|season|semester|session|availab|when (can|could|are|would|will|do) you|cohort|intake|period|internship date", low):
        terms = [str(t) for t in (_g(ctx.a, "availability", "terms") or [])]
        m = re.search(r"(summer|fall|autumn)\s*(20\d\d)?", title, re.I)
        for w in ([m.group(0)] if m else []) + terms:
            o = first(re.escape(w))
            if o:
                return o, "assumed: the term of the posting"
        o = _first_term(ctx, opts) or first(r"summer") or first(r"earliest|as soon|flexible|\bany\b|no preference")
        return o, "assumed: the first one after your earliest start date"
    if re.search(r"office|location|city|site|where|campus|region|country|state", low):
        city = (ctx.row.get("city") or ctx.row.get("location") or "").split(",")[0].strip()
        state = REGION_NAMES.get((re.search(r",\s*([A-Z]{2})\b", ctx.row.get("city") or "") or [None, ""])[1], "")
        return (first(re.escape(city)) if city else None) or (first(re.escape(state)) if state else None) \
            or first(r"any|no preference|flexible|remote|open|all") or opts[0], "assumed: the posting's location"
    if re.search(r"shift|schedule|hours|days", low):
        return first(r"full|day|any|flexible|standard|40") or opts[0], "assumed: a standard schedule"
    if re.search(r"type of (employment|role|position|work)|employment type|position type|job type|opportunity|role type|looking for|interested in a", low):
        return first(r"intern") or first(r"full") or opts[0], "assumed: an internship"
    if re.search(r"language", low):
        return (first(r"english") if re.search(r"prefer|communicat|interview|correspond", low) else None), "assumed: English"
    if re.search(r"which (role|position|team|track|program|department|area|function|business|product|domain)|area of interest|(?<!conflict of )interest|function|department|team|track|prefer", low):
        near = [o for o in opts if re.search(r"strateg|operation|product|financ|analy|risk|market|business|consult|corporate|general", o, re.I)]
        near += [o for o in opts if o not in near]
        return near[1 if re.search(r"\bsecond", low) and len(near) > 1 else 0], "assumed: the closest area to the posting"
    if re.search(r"how (long|much)|duration|length", low):
        return first(r"any|flexible|no preference") or opts[0], "assumed: the first option"
    if FACT_RE.search(low):   # a fact: only an answer that claims nothing
        return first(r"^(n/?a|not applicable)$|prefer not|decline"), "assumed: not stated"
    return (first(r"^(n/?a|not applicable|none|no preference|any|prefer not to (say|answer)|decline|not sure|unsure|other)$")
            or first(r"not applicable|none of|no preference|prefer not|decline|n/a")), "assumed: no preference"


def assume_any(ctx: Context, f: Field) -> Answer | None:
    """The last resort for a required question that no rule, Claude or the writer answered, marked 'assumed' so you see it.
    It builds only on what is saved (answers.yaml, bank.yaml) or on a choice that is free to make: a willingness, a consent,
    a preference. None for a fact nothing saved settles, and the form then stops with that question named. Never for work
    status or an address (those come from answers.yaml only), never for a file."""
    label = " ".join((f.label or "").split())
    if is_protected(label) or f.kind == "file":
        return None
    low = label.lower()
    opts = _real_options(f.options or [])
    if opts and f.kind in ("select", "combobox", "radio", "multiselect", "checkbox"):
        if match_option("Yes", opts) and match_option("No", opts):
            v = assume_default(label, opts) if not _too_early(ctx, label) else None
            return Answer(v, "assumed", "assumed, no rule and no Claude answer") if v else None
        v, why = _pick_option(ctx, low, opts)
        return Answer(v, "assumed", why) if v else None
    if f.kind == "checkbox":   # a statement to tick: an acknowledgement, never a claim ("I have a driver's license")
        claim = FACT_RE.search(low) and not re.search(r"\bi (hereby )?(agree|consent|accept|acknowledge|understand|certify|authorize|have (read|reviewed))\b", low)
        return None if claim else Answer(True, "assumed", "assumed: box ticked")
    if f.kind == "date":
        v = ctx.val("availability", "start_date")
        fits = re.search(r"start|begin|available|availability|earliest|join|commence", low)
        return Answer(v, "assumed", "assumed: the earliest start date") if fits and v and v != "SET_ME" else None
    if f.kind == "number":
        if re.search(r"gpa|grade", low):
            v = str(ctx.val("education", "gpa_4") or "")
            return Answer(v, "assumed", "assumed: the 4.0-scale GPA") if v and v != "SET_ME" else None
        return Answer("40", "assumed", "assumed: full-time hours") if re.search(r"hours", low) else None
    full_name = f"{ctx.val('identity', 'first_name')} {ctx.val('identity', 'last_name')}".strip()
    if re.search(r"password|user ?name", low):
        return Answer("N/A", "assumed", "assumed: none to give")
    if re.search(r"\burls?\b|\blinks?\b|website|portfolio|scholar|profile|handle", low):
        v = ctx.val("identity", "website") or ctx.val("identity", "linkedin")
        return Answer(v, "assumed", "assumed: the website") if v and v != "SET_ME" else None
    if re.search(r"signature|\bsign\b|initials|type your (full )?name|print(ed)? name", low):
        return Answer(full_name, "assumed", "assumed: the name as a signature")
    if re.search(r"today|signature date|current date|date signed|^date$", low):
        return Answer(ctx.today.strftime("%m/%d/%Y"), "assumed", "assumed: today's date")
    if re.search(r"country code|dial", low):
        return Answer(str(ctx.val("identity", "phone_country_code") or "+1"), "assumed", "assumed: +1")
    if re.search(r"hours per week|hours/week|weekly hours|how many hours", low):
        return Answer("40", "assumed", "assumed: full-time hours")
    if re.search(r"notice period", low):
        return Answer("None", "assumed", "assumed: no notice period")
    if re.search(r"referr|who (told|sent)|employee name|name of (the )?(employee|person|recruiter)", low):
        return Answer("N/A", "assumed", "assumed: no referrer")
    if re.search(r"(which|what) .{0,40}\b(cohorts?|sessions?|terms?|start dates?|dates)\b", low):
        d = ctx.val("availability", "start_date")
        if d and d != "SET_ME":
            d = dt.date.fromisoformat(d)
            return Answer(f"Any of them, from {month_name(d.month)} {d.day}, {d.year}", "assumed", "assumed: any term after your earliest start date")
    if re.search(r"please specify|\bif (other|yes|no|so|applicable|you|not)\b|elaborate|comment|anything else|additional", low):
        return Answer("N/A", "assumed", "assumed: nothing to add")
    return None   # a question about the applicant that nothing saved answers: yours


def _in_address(ctx: Context, f: Field) -> bool:
    """A City / State / Country field that belongs to the mailing address the form also asks for."""
    return ctx.address_block and (bool(re.match(r"^(residential |home |mailing |permanent |legal )?(city|town|state|province|region|country)\b", f.label.strip(), re.I))
                                  or bool(re.search(r"address", f"{f.id} {(f.raw or {}).get('name', '')}", re.I)))


NEAR_HOME = {"waterloo": ("kitchener", "cambridge", "guelph")}   # one commuting area
JOB_PLACE_RX = re.compile(r"(this|the|our|your) (job|role|position|posting|office|headquarters|hq|site|location|city|metro|area)|(job|office|work|role|posting)('s)? (location|site|area|city|post\w*)|"
                          r"commut|where (this|the) (job|role|position|office)|near(by)? (the|our)|locally|are you local\b", re.I)
RELOCATE_RX = re.compile(r"(willing|open|able|happy|prepared|plan\w*|intend\w*|would|will|can|ready|going|need)\b.{0,60}\b(relocat\w*|mov(e|ing)|be located)|\brelocating\b", re.I)
STAY_RX = re.compile(r"\b(not|un)[- ]?(willing|open|able|planning|interested)|\b(cannot|can't|can\u2019t|won't|won\u2019t|will not|do not|don't|don\u2019t)\b.{0,20}(relocat|move)", re.I)
OUTSIDE_RX = re.compile(r"outside|not (currently )?(in|located|based|within)|non[- ]?u\.?s|international|not applicable|^n/?a$|^other\b|elsewhere", re.I)


def _posting_place(ctx: Context) -> tuple[str, str, str]:
    city, region, country = split_place(ctx.posting_city())
    return city, region, {"US": "United States", "CA": "Canada"}.get(ctx.country) or country


def _at_home(ctx: Context, label: str) -> bool:
    """Whether the place a question names is where the applicant lives. "The job's location" is the posting's place."""
    city, region, country = ctx.home()
    low = label.lower()
    near = (city.lower(), *NEAR_HOME.get(city.lower(), ()))
    names = [*near, region.lower(), "north america"] + (["canada"] if country == "Canada" else [])
    if any(n and re.search(rf"\b{re.escape(n)}\b", low) for n in names):
        return True
    if country == "United States" and re.search(r"united states|\bu\.? ?s\.?(a\.?)?\b|america|contiguous|lower 48", low):
        return True
    there = _posting_place(ctx)
    if re.search(r"\bcountry\b", low):
        return bool(there[2]) and there[2] == country
    return bool(JOB_PLACE_RX.search(low)) and there[0].lower() in near and there[2] in ("", country)


def _relocation_option(options: list[str]) -> str | None:
    """"No, but willing to relocate": the option that says so, the one without a condition on assistance first."""
    good = [o for o in options if RELOCATE_RX.search(o) and not STAY_RX.search(o)]
    return next((o for o in good if not re.search(r"assistance|package|support|help", o, re.I) or re.search(r"without|own expense", o, re.I)), good[0] if good else None)


def _lives_in(ctx: Context, f: Field) -> Answer:
    """"Do you currently live in the Bay Area?": from location.current_city, never the posting's place. "Or willing to
    relocate" makes it a yes, and an option that says so is picked over one that claims to live there."""
    low = f.label.lower()
    if not (_yesno_question(f) or (f.options and _relocation_option(f.options))) or re.match(r"\s*if\b", low):
        return Answer(None, PASS)
    if not ctx.home()[0]:
        return Answer(None, "set_me" if ctx.set_me_hits else "unknown")
    moves = is_yes(ctx.val("location", "willing_to_relocate"))
    if _at_home(ctx, low):
        o = next((x for x in f.options or [] if re.search(r"\b(live|local|reside|located|based)\b", x, re.I) and not RELOCATE_RX.search(x)
                  and not re.search(r"\bnot\b|\bno\b", x, re.I)), None)
        return Answer(o, "rule") if o else _yesno(ctx, f, "Yes")
    o = _relocation_option(f.options or []) if moves else None
    if o:
        return Answer(o, "rule")
    return _yesno(ctx, f, "Yes" if moves and RELOCATE_RX.search(low) else "No")


def _relocate(ctx: Context, f: Field) -> Answer:
    """Willing to relocate, anywhere. Options worded as sentences get the one that says "willing to relocate"."""
    low = f.label.lower()
    v = ctx.val("location", "willing_to_relocate")
    if re.search(r"\bwithout\b.{0,20}\brelocat\w*\b(?! (assist|support|pack|benefit|stipend|help|cost|expens))", low):   # "...living there, without the need for relocation?"
        return _yesno(ctx, f, "Yes" if _at_home(ctx, low) else "No") if _yesno_question(f) and ctx.home()[0] else Answer(None, PASS)
    if re.search(r"(type|enter|write|put|state) .{0,3}relocating", low):   # "...If you would need to relocate, please type 'relocating'"
        home, there = ctx.home()[0].lower(), _posting_place(ctx)[0].lower()
        return Answer("relocating", "rule") if home and home != there and is_yes(v) else Answer(None, "unknown")
    if f.options and is_yes(v):
        o = _relocation_option(f.options)
        if o:
            return Answer(o, "rule")
    if not f.options and asks_for_words(f.label):
        return Answer(None, PASS)
    return _yesno(ctx, f, v)


def _no_relocation_help(ctx: Context, f: Field) -> Answer:
    """"Will you need relocation assistance?": No. "We do not offer relocation assistance. Can you work onsite?" asks something else."""
    if re.search(r"\b(not|no|without|unable to|cannot)\b.{0,60}relocation|relocation\b.{0,60}\b(not|no)\b", f.label, re.I):
        return Answer(None, PASS)
    return _yesno(ctx, f, "No")


def _location(ctx: Context, f: Field) -> Answer:
    """Where the applicant lives now, in as much detail as the field asks for; inside an address block, the mailing address's
    city. A bare "Location" list of offices is a choice of office: the posting's place."""
    if _yn(f):   # "This role is based in NYC, five days in the office. Are you comfortable with this?": not a place
        return Answer(None, PASS)
    addr, low = _in_address(ctx, f), f.label.lower()
    v = ctx.val("location", "address_city") if addr else ctx.city()
    if v == "SET_ME" or not v:
        return Answer(None, "set_me")
    city, region, country = split_place(v)
    if re.match(r"\s*if (you are |you're )?(currently )?(located|based|living) in the (u\.?s|united states)", low) and country != "United States":
        return Answer(f"N/A ({v})", "rule") if f.required and not f.options else Answer(None, "skip" if not f.required else "unknown")
    if f.options:
        o = match_place(v, f.options) or match_option(v, f.options) or match_option(city, f.options)
        if not o and not addr:
            o = next((x for w in (region, country) if w for x in f.options if re.fullmatch(rf"(?:other[ ,-]+)?{re.escape(w)}(?:[ ,-]+other)?", x.strip(), re.I)), None)
        if not o and re.search(r"current|\byou\b|live|living|reside|residen", low):
            o = _relocation_option(f.options) or next((x for x in f.options if OUTSIDE_RX.search(x)), None)
        elif not o and not addr:   # the offices of the posting
            o = _work_place(ctx, f).value
        return Answer(o, "rule") if o else Answer(None, "unknown", f"no option for {v}")
    if f.kind == "combobox":   # a place typeahead: the full name finds the right one
        return Answer(v, "rule")
    named = {k for k, rx in (("city", r"\bcity\b|\btown\b"), ("region", r"\bstate\b|province|region"), ("country", r"\bcountry\b")) if re.search(rx, low)}
    if named and not re.search(r"\blocation \(city\)|^location\b(?!.*\bstate\b)", low):
        parts = [x for k, x in (("city", city), ("region", region), ("country", country)) if k in named and x]
        return Answer(", ".join(parts), "rule") if parts else Answer(v, "rule")
    return Answer(v, "rule")


def _work_place(ctx: Context, f: Field) -> Answer:
    """Where the applicant will work from, or would like to: the posting's place (willing to relocate anywhere)."""
    if _yn(f) or re.search(r"acknowledge|confirm|agree|understand", f.label, re.I):
        return Answer(None, PASS)
    v = ctx.posting_city()
    if f.options and re.search(r"\b(second|2nd|third|3rd|alternat\w+|back-?up)\b", f.label, re.I):
        first = match_place(v, f.options) or match_option(v, f.options)
        o = next((x for x in f.options if re.search(r"\bany\b|open to|no preference", x, re.I) and not STAY_RX.search(x)), None) \
            or next((x for x in f.options if x != first and not re.search(r"\b(not|no|none)\b", x, re.I)), None)
        return Answer(o, "assumed", "assumed: willing to relocate anywhere") if o else Answer(None, "unknown")
    if not v:
        return Answer(None, "unknown", "the posting names no place")
    city, region, country = _posting_place(ctx)
    if f.options:
        o = match_place(v, f.options) or match_option(v, f.options) or match_option(city, f.options)
        if not o and city:   # "Austin HQ", "SF / Austin"
            o = next((x for x in f.options if re.search(rf"\b{re.escape(city)}\b", x, re.I)), None)
        if not o and country:
            o = pick_country(country, f.options) or (match_option(region, f.options) if region else None)
        return Answer(o, "rule") if o else Answer(None, "unknown", f"no option for {v}")
    return Answer(v, "rule")


def _work_country(ctx: Context, f: Field) -> Answer:
    """The country of the job: "which countries do you anticipate working in?"."""
    country = _posting_place(ctx)[2]
    if not country or _yn(f):
        return Answer(None, PASS if _yn(f) else "unknown")
    if f.options:
        o = pick_country(country, f.options)
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(country, "rule")


def _country_field(ctx: Context, f: Field) -> Answer:
    """A country picker: plain United States for a US posting, Canada for a Canadian one, the mailing address's country in an
    address block. Only a question about where the applicant lives now gets the country of location.current_city."""
    if _yn(f):
        return Answer(None, PASS)
    if re.search(r"\b(live|living|reside|residing|residen\w+|located|based)\b|current country", f.label, re.I) and ctx.home()[2]:
        v = ctx.home()[2]
    else:
        v = ctx.val("location", "address_country") if _in_address(ctx, f) else ctx.country_name()
    if v == "SET_ME" or not v:
        return Answer(None, "set_me")
    if f.options:
        o = pick_country(v, f.options) or (next((x for x in f.options if OUTSIDE_RX.search(x)), None) if v == ctx.home()[2] else None)
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(v, "rule")


def _state(ctx: Context, f: Field) -> Answer:
    low = f.label.lower()
    if re.search(r"\bstate (an?|the|your|why|how|what|whether|if|any|below|briefly)\b|please state\b|state[- ]owned|(which|what) states? (are|would|can) you", low) or f.kind == "checkbox" or _yn(f):
        return Answer(None, PASS)   # "State an example of a project..."
    addr = _in_address(ctx, f)
    v = ctx.val("location", "address_city") if addr else ctx.city()
    if v == "SET_ME" or not v:
        return Answer(None, "set_me")
    region, country = split_place(v)[1:]
    code = region_code(region)
    if not region:
        return Answer(None, "unknown", "no state in the city")
    def listed(name: str) -> str | None:
        c = region_code(name)
        return next((x for x in f.options if norm(x) == norm(name)), None) or \
            next((x for x in f.options if re.search(rf"\b{re.escape(name)}\b", x, re.I) or (c and re.search(rf"\b{c}\b", x))), None)
    if f.options:
        o = listed(region)
        if not o:
            now = re.search(r"\b(live|living|reside|residing|residen\w+|located|based|current\w*)\b", low)
            o = next((x for x in f.options if OUTSIDE_RX.search(x)), None)
            if not o and not now:   # a list of US states only: the mailing address's state
                o = listed(split_place(ctx.val("location", "address_city"))[1] or "?")
        return Answer(o, "rule") if o else Answer(None, "unknown", f"no option for {region}")
    if country != "United States" and re.search(r"\bu\.?s\.? state|(which|what) state\b(?!.*(province|region))", low):
        return Answer(f"N/A ({region}, {country})", "rule") if f.required else Answer(None, "skip")
    return Answer(code if country == "United States" and code and f.kind == "text" else region, "rule")


def _address(ctx: Context, f: Field) -> Answer:
    if f.kind in ("checkbox", "radio", "multiselect") or len(f.label) > 160 or _yn(f):   # a disclosure that mentions an address
        return Answer(None, PASS)
    if not f.required:
        return Answer(None, "skip", "street address only when required")
    v = ctx.val("location", "street_address")
    if v != "SET_ME" and re.search(r"\b(full|complete)\b", f.label, re.I):
        rest = [ctx.val("location", k) for k in ("address_city", "postal_code")]
        v = "SET_ME" if "SET_ME" in rest else " ".join(x for x in (f"{v},", *rest) if x)
    return Answer(None, "set_me") if v == "SET_ME" else Answer(v, "rule")


def _postal(ctx: Context, f: Field) -> Answer:
    if f.kind in ("checkbox", "radio", "multiselect") or len(f.label) > 160 or _yn(f):
        return Answer(None, PASS)
    if not f.required:
        return Answer(None, "skip")
    v = ctx.val("location", "postal_code")
    return Answer(None, "set_me") if v == "SET_ME" else Answer(v, "rule")


def _eeo(ctx: Context, f: Field, key: str) -> Answer:
    v = ctx.val("self_identification", key) or ctx.val("self_identification", "default")
    if f.options:
        o = match_option(v, f.options)
        if not o:
            for alt in ("Decline to self-identify", "I don't wish to answer", "Prefer not to say", "I do not wish to answer"):
                o = match_option(alt, f.options)
                if o:
                    break
        return Answer(o, "rule") if o else Answer(None, "skip" if not f.required else "unknown")
    return Answer(v, "rule")


def _military(ctx: Context, f: Field) -> Answer:
    """A direct question about the applicant's or a partner's military service: standard.military_service when saved, else never a Yes: the decline option when the list has
    one, else left empty when optional and left for you when required. The EEO veteran-status picker keeps _eeo."""
    saved = str(_g(ctx.a, "standard", "military_service") or "").strip()
    if saved and _yesno_question(f) and not re.search(r"spouse|partner|parent|family|child", f.label, re.I):
        return _yesno(ctx, f, saved)
    if f.options:
        for alt in ("Decline to self-identify", "I don't wish to answer", "Prefer not to say", "I do not wish to answer",
                    "I prefer not to answer", "Decline to answer"):
            o = match_option(alt, f.options)
            if o:
                return Answer(o, "rule")
    return Answer(None, "skip" if not f.required else "unknown", "military service: only you answer this one")


_CORP = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "technologies", "technology", "tech", "labs", "lab", "trust", "space", "station", "exchange",
         "crypto", "canada", "us", "usa", "group", "holdings", "international", "global", "eats", "freight", "health", "business", "for", "app", "studio", "studios"}


def _same_company(saved: str, company: str) -> bool | None:
    """A saved employer against the name on a posting: "Uber Technologies" is Uber, "Gem" is not Gemini. None when the names
    only start alike ("Gemini Solutions"): then nobody guesses."""
    a, b = norm(saved), norm(company)
    if not a or not b:
        return False
    if a.replace(" ", "") == b.replace(" ", ""):
        return True
    short, long = sorted((a, b), key=len)
    if long.startswith(short + " "):
        return True if all(w in _CORP for w in long[len(short) + 1:].split()) else None
    return False


EMPLOYED_RX = (r"\b(previously|formerly|ever|currently|already|presently)( been)? (work(ed|ing)?|employed|interned?)\b|\bhave you (been |ever |previously |also )*(work(ed)?|employed|interned)\b|"
               r"\b(do|did) you (currently |previously |presently |ever )?(work|intern) (for|at|with)\b|"
               r"\b(current|former|previous|past|prior|returning)( (or|and|/) (current|former|previous|past))? ([\w&.\u2019'/-]+[ ,]+(or )?){0,6}?(employee|intern|contractor|associate|team member)s?\b|"
               r"\bbeen (an? )?([\w&.-]+ ){0,3}(employee|intern|contractor)\b|employment history|history with|prior .{0,30}employment|worked (here|at this company)|employed by")


def _employed_here(ctx: Context, f: Field) -> Answer:
    """"Have you worked here before?": yes only for the employers standard.previously_employed_here says yes to, when the
    posting is theirs or the question names one. "Are you currently employed by us?" goes by standard.current."""
    low = f.label.lower()
    if re.match(r"\s*if\b", low) or asks_for_words(f.label) and not f.options:
        return Answer(None, PASS)
    if re.search(r"\b(know|relatives?|family|friends?|spouse|household)\b", low):
        return Answer(None, PASS)
    if re.search(r"\b(for|at|with|by|in|on) (an?|another) (?!.{0,30}(affiliate|subsidiar))|\bcompetitor|\bwork(ed|ing)? (in|on)\b", low) and not re.search(r"history", low):
        return Answer(None, PASS)   # "worked at a startup", "employed by a competitor"
    company = str(ctx.row.get("company") or "")
    about = re.search(r"\b(here|us|our|ours|its|affiliat\w*|subsidiar\w*|entit\w+|this (company|organi[sz]ation|firm)|the (company|organi[sz]ation|firm)|histor\w+)\b", low) \
        or (norm(company) and norm(company).split()[0] in norm(low).split()) or re.search(r"\b(for|at|by|with|of|a|an|former|current|previous|or) [A-Z][\w&.]+", f.label)
    if not about:
        return Answer(None, PASS)   # "Have you worked remotely before?"
    if re.search(r"\bwork(ed|ing)? with\b", low) and not re.search(r"\b(us|our|its)\b", low) and not (norm(company) and norm(company) in norm(low)):
        return Answer(None, PASS)   # "worked with SQL"
    if re.search(r"\b(currently|presently) (employed|working)\b(?! (here|by|at|for|with|as)\b)|\bemployed\s*\?", low) and not re.search(r"employee|intern\b|contractor|history", low):
        return Answer(None, PASS)   # "Are you currently employed?"
    table = _g(ctx.a, "standard", "previously_employed_here", default={}) or {}
    mine = [str(n) for n, v in table.items() if n != "default" and is_yes(v)]
    named = [n for n in mine if re.search(rf"\b{re.escape(n.lower())}\b", low)]
    here = named or [n for n in mine if _same_company(n, company)]
    if not here and any(_same_company(n, company) is None for n in mine):
        return Answer(None, "unknown", f"is {company} one of the saved employers?")
    v = str(table.get("default", "No"))
    if here:
        now = re.search(r"\b(currently|presently|now) (employed|work(ing)?)\b|\b(a|an) (current|present) |do you work (for|at)", low) \
            and not re.search(r"former|previous|\bever\b|\bpast\b|have you|\bwere\b|prior", low)
        only_contract = re.search(r"contractor|consultant|vendor|freelance", low) and not re.search(r"employee|employed|\bintern", low)
        if re.search(r"government|federal", low) and not named or only_contract:
            v = "No"
        else:
            v = "Yes" if not now or any(_same_company(n, ctx.current_company()) for n in here) else "No"
    if f.options and is_yes(v):   # a former intern: the "former / previously" option, never "current"
        for o in f.options:
            if re.search(r"former|previous|past|used to|was (an? )?(intern|employee)|have worked|have been", o, re.I) and not re.search(r"\bnever\b|current", o, re.I):
                return Answer(o, "rule")
    return _yesno(ctx, f, v)


def _currently_employed(ctx: Context, f: Field) -> Answer:
    """"Are you currently employed?": whether standard.current is one of the saved employers on the day of the application."""
    job = any(_same_company(str(j["company"]), ctx.current_company()) for j in ctx.jobs())
    if _yesno_question(f):
        return _yesno(ctx, f, "Yes" if job else "No")
    if f.options:
        o = next((x for rx in ((r"^employed|full[- ]time|intern",) if job else (r"student", r"not (currently )?(employed|working)|unemployed")) for x in f.options
                  if re.search(rx, x, re.I)), None)
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(None, "skip")


def _employer(what: str):
    """An employer or job-title box: exactly the name or the title. "Current" goes by standard.current (the day of the
    application); "most recent", "current or previous" and a bare "Employer" get the newest entry of `experience`."""
    def fn(ctx: Context, f: Field) -> Answer:
        low = f.label.lower()
        if _yn(f) or re.match(r"\s*if\b", low) or f.kind == "checkbox":
            return Answer(None, PASS)
        jobs = ctx.jobs()
        last = re.search(r"previous|former|most recent|\blast\b|latest|\bpast\b|prior", low) or not re.search(r"current|present", low)
        v = (jobs[0].get(what) if jobs else "") if last else (ctx.current_company() if what == "company" else ctx.current_title())
        if f.options and v:
            o = match_option(v, f.options)
            return Answer(o, "rule") if o else Answer(None, "unknown", f"no option for {v}")
        return _text(v)
    return fn


def _job_row(ctx: Context, f: Field, i: int) -> Answer | None:
    """One row of a work history section: the i-th saved job (company, title, place, dates). None = the ordinary rules."""
    jobs, low = ctx.jobs(), f.label.lower()
    if i >= len(jobs):
        return Answer(None, "skip", "no more saved jobs")
    job = jobs[i]
    start, end = parse_month_year(str(job.get("start") or "")), parse_month_year(str(job.get("end") or ""))
    if re.search(r"current(ly)? (role|work|employ|position|job)|still (work|employ)|to present|i work here", low):
        now = bool(end and (end[1], end[0]) > (ctx.today.year, ctx.today.month))
        return Answer(True, "rule") if now and f.kind == "checkbox" else Answer(None, "skip") if f.kind == "checkbox" else _yesno(ctx, f, "Yes" if now else "No")
    if re.search(r"company|employer|organi[sz]ation", low):
        return _text(job.get("company"))
    if re.search(r"title|position|role\b(?! desc)", low) and not re.search(r"descri|responsib|duties", low):
        return _text(job.get("title"))
    if re.search(r"location|\bcity\b", low):
        return _text(job.get("location"))
    when = end if re.search(r"\bend\b|\bto\b|until|last", low) else start if re.search(r"start|from|begin|first", low) else None
    if when:
        part = "year" if re.search(r"year|yyyy", low) and not re.search(r"month|\bmm\b", low) else "month" if re.search(r"month|\bmm\b", low) and not re.search(r"year|yyyy", low) else "both"
        return _month_year(f, when[0], when[1], part, "rule")
    return None


def _referral(ctx: Context, f: Field) -> Answer:
    """Who referred the applicant: standard.referred_by, or nobody."""
    who, low = ctx.val("standard", "referred_by"), f.label.lower()
    if f.options:
        if _yn(f):
            return _yesno(ctx, f, "Yes" if who else "No")
        o = next((x for x in f.options if re.search(r"not referred|no referral|wasn.t referred|^none\b|^n/?a\b|not applicable", x, re.I)), None)
        return Answer(o, "rule") if o and not who else Answer(None, "skip" if not f.required else "unknown")
    if who:
        return Answer(who, "rule")
    if not f.required or f.kind == "checkbox":
        return Answer(None, "skip")
    return Answer("N/A" if re.match(r"\s*if\b", low) or asks_for_words(f.label) or "?" not in low else "No", "rule")


def _start_date(ctx: Context, f: Field) -> Answer:
    if _yesno_question(f):   # "Are you available to start in May 2027?": yes, unless it is before the earliest start date
        first, spans = parse_month_year(ctx.val("availability", "start_date")[:7]), dates_in(f.label)
        return _yesno(ctx, f, "No" if first and spans and spans[0][1] < (first[1], first[0]) else "Yes")
    if _is_education_date(f) or ctx.block.get(id(f), ("", 0))[0] == "school":
        lab = f.label.lower()
        return _edu_start(ctx, f, "year" if re.search(r"year|yyyy", lab) else "month" if re.search(r"month|\bmm\b", lab) else "both")
    v = ctx.val("availability", "start_date")
    if not v or v == "SET_ME":
        return Answer(None, "unknown")
    if f.kind == "date":
        return Answer(v, "rule")
    d = dt.date.fromisoformat(v)
    low, grad = f.label.lower(), _graduates(ctx)
    if grad and grad > (d.year, 8):   # still a student after that summer
        o = next((x for x in f.options or [] if re.search(r"return\w* to (school|university|college)|(upon|after|following|until|once) (i |my )?graduat", x, re.I)), None)
        if o:
            return Answer(o, "rule")
        if re.search(r"permanent|\bnew grad|(after|upon|following) (you )?graduat|post-?grad|full[- ]time (role|position|offer|opportunity|employee|employment|job)", low):
            d = dt.date(grad[0] + (grad[1] == 12), grad[1] % 12 + 1, 1)
            if f.options:
                o = next((x for x in f.options if re.search(r"20\d\d", x) and date_fits(x, (d.year, d.month))), None)
                return Answer(o, "rule", "after the graduation date") if o else Answer(None, "unknown", "no option after the graduation date")
            return Answer(f"{month_name(d.month)} {d.year}", "rule", "after the graduation date")
    if f.options:
        o = match_option(f"{month_name(d.month)} {d.year}", f.options) or match_option(month_name(d.month), f.options) \
            or next((x for x in f.options if len(dates_in(x)) == 1 and dates_in(x)[0][0] == (d.year, d.month)), None)
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(d.strftime("%B %d, %Y") if "mm" not in f.label.lower() else d.strftime("%m/%d/%Y"), "rule")


def _salary(ctx: Context, f: Field) -> Answer:
    """Left blank when optional. A form that insists gets the midpoint of the pay the posting gives (in the period asked
    for), or "Negotiable" when it gives none. Never a current or past salary: that is not saved."""
    label = f.label
    if f.options and re.search(r"confirm|acknowledge|reviewed|have read|understand|aware|agree", label, re.I) and match_option("Yes", f.options):
        return _yesno(ctx, f, "Yes")   # "Please confirm you've reviewed the salary information in the job posting"
    if re.search(r"(current|previous|past|last|most recent|prior|present)\b.{0,25}(salary|compensation|\bpay\b|wage|base|earnings)|(salary|compensation|pay) history", label, re.I) \
            and not re.search(r"expect|desired|requirement", label, re.I):
        return Answer(None, "skip" if not f.required else "protected", "a current or past salary is not saved")
    if _yn(f):   # "Does the posted range work for you?"
        return _yesno(ctx, f, "Yes")
    if not f.required:
        return Answer(None, "skip", "salary left blank when optional")
    v = ctx.val("standard", "salary_expectation")
    if v:
        return Answer(v, "rule")
    pay = posted_pay(f"{label} {f.help}") or posted_pay(ctx.posting, near=ctx.posting_city())
    unit = unit_of(label)
    if f.options:
        ranges = [(o, r) for o in f.options for r in [option_range(o)] if r]
        if pay and ranges:
            top = max(r[1] if r[1] != float("inf") else r[0] for _, r in ranges)
            amount = pay.per("hour" if top <= 300 else "year" if top >= 15000 else unit)   # the period the list is in
            o = next((o for o, (low, high) in ranges if low <= amount <= high), None)
            if o:
                return Answer(o, "rule", "the range that holds the midpoint of the posted pay")
        o = next((o for o in f.options if re.search(r"negotiab|flexible|open|depends|market|prefer not|n/a|not applicable|discuss", o, re.I)), None)
        return Answer(o, "rule") if o else Answer(None, "unknown", "the posting gives no pay range to choose by")
    digits = f.kind == "number" or bool(re.search(r"(numbers?|numeric|digits?|numerals?) only|only (enter )?(numbers|digits)|numeric value", f"{label} {f.help}", re.I))
    if pay:
        amount = pay.per(unit)
        hourly = (unit or pay.unit) == "hour"
        text = f"{amount:.2f}".rstrip("0").rstrip(".") if hourly else str(round(amount))
        if digits:
            return Answer(text, "rule", "the midpoint of the posted pay")
        shown = f"${amount:,.2f}" if hourly and amount != round(amount) else f"${amount:,.0f}"
        return Answer(shown + (f" per {unit or pay.unit}" if unit or pay.unit else ""), "rule", "the midpoint of the posted pay")
    if digits:
        return Answer(None, "unknown", "a number is wanted and the posting gives no pay range")
    return Answer("Negotiable", "rule", "the posting gives no pay range")


HEARD_RX = (r"how (did|have|had) you (first |initially |originally )?(hear|heard)\b|"
            r"how (did|have|had) you (first |initially |originally )?(find|found|learn|learned|learnt|discover|discovered|come across|become aware|come to know|get to know)\b.{0,14}\b"
            r"(about|of|out|this|us|the (job|role|position|opening|opportunity|company|internship|program|posting)|our|here)\b|"
            r"how you (first |initially |originally )?(heard|found|learned|learnt|discovered)\b|where did you (first |initially )?(hear|see|find|learn|discover)|how were you (made aware|introduced)|"
            r"^(application |candidate |lead )?source\b(?! code)|referr?al source|lead source")


def _heard_more(ctx: Context, f: Field) -> Answer:
    """The "please specify" box after it: the saved answer when "Other" was the closest choice or the box must be filled."""
    v = ctx.val("standard", "how_did_you_hear")
    asks_other = "other" in f.label.lower() or not re.match(r"\s*if\b", f.label, re.I)   # "If you chose Event, which one?" is not for it
    if v and not f.options and asks_other and (f.required or re.match(r"\s*other\b", ctx.heard, re.I)):
        return Answer(v, "rule")
    return Answer(None, "skip" if not f.required else "unknown")


def _heard(ctx: Context, f: Field) -> Answer:
    """How did you hear about us: the saved answer (the company careers page), in the list's own words. A list without one
    gets "Other", never a channel that was not used."""
    v = ctx.val("standard", "how_did_you_hear")
    if re.match(r"\s*if\b", f.label, re.I):   # "If you selected Other, tell us how you heard about us"
        return _heard_more(ctx, f)
    if not f.options:
        return Answer(v, "rule") if v else Answer(None, "skip")
    third = r"linkedin|indeed|glassdoor|handshake|job ?board|university|college|campus|school|news|social|event|referr|employee|friend|recruiter|agency|third|" \
            r"career (fair|day|expo|office|cent(er|re)|services|coach)|webinar|blog|podcast|video"
    o = next((x for x in f.options if norm(x) == norm(v)), None) if v else None
    if not o and re.search(r"career|website|site", v, re.I):
        for rx in (r"career", r"(company|corporate|our|\.com).{0,12}(web ?)?(site|page)", r"^web ?site$|web ?site"):
            o = o or next((x for x in f.options if re.search(rx, x, re.I) and not re.search(third, x, re.I)), None)
    o = o or next((x for x in f.options if norm(x) == "other"), None) \
        or next((x for x in f.options if re.match(r"\s*other\b", x, re.I) and not re.search(third, x, re.I)), None) \
        or next((x for x in f.options if re.search(r"^(online|internet|web|google|search engine)\b|(online|web|internet|google) search|online (job )?posting|^job posting", x, re.I)), None)
    return Answer(o, "rule") if o else Answer(None, "skip" if not f.required else "unknown", "the list has no careers page and no Other")


def _consent(ctx: Context, f: Field) -> Answer:
    """Yes to the privacy policy, terms and accuracy statements an application needs; no to
    marketing, newsletters and job alerts (skipped when optional, 'No' when a form insists)."""
    if re.search(r"text messag|\bsms\b|texting|whatsapp|text me|via text", f.label, re.I) \
            and not re.search(r"marketing|promotional|newsletter|job alerts|similar jobs|talent (community|network|pool)", f.label, re.I):
        # recruiters texting him about this application is wanted; a form that insists gets Yes, an optional box stays as it is
        if not f.required:
            return Answer(None, "skip", "optional opt-in left as it is")
        return Answer(True, "rule") if f.kind == "checkbox" else _yesno(ctx, f, "Yes")
    if re.search(r"marketing|newsletter|promotional|job alerts|similar jobs|talent (community|network|pool)|future (opportunities|roles)|"
                 r"keep me (informed|updated)|stay up to date|send me|communications? (from|about)|contact me about|subscribe|"
                 r"job recommendations|career (updates|news)|receive (updates|news|emails)", f.label, re.I):
        if not f.required:
            return Answer(None, "skip", "marketing opt-in left unchecked")
        return Answer(False, "rule") if f.kind == "checkbox" else _yesno(ctx, f, "No")
    if f.kind == "checkbox":
        return Answer(True, "rule")
    a = _yesno(ctx, f, "Yes")
    if a.value is None and f.options:   # "I have read and agree to the Applicant Privacy Notice"
        pos = [o for o in f.options if re.search(r"agree|accept|acknowledge|consent|have read|i confirm|yes", o, re.I)
               and not re.search(r"do not|don't|decline|disagree", o, re.I)]
        if len(pos) == 1 or (pos and len(f.options) == 1):
            return Answer(pos[0], "rule")
    return a


def _phone(ctx: Context, f: Field) -> Answer:
    lab = f.label.lower().strip()
    named = bool(re.match(r"^(work |home |mobile |cell |primary |contact |your |best |preferred )?(phone|mobile|cell|telephone)( number)?\b", lab))
    if f.kind in ("number", "radio", "select", "combobox", "checkbox", "multiselect", "textarea") or \
            (not named and f.kind != "tel" and ("?" in f.label or len(f.label) > 45)) or \
            (f.kind != "tel" and re.search(r"experience|develop|\bapps?\b|skill|interview|screen(?!ing number)", lab)):
        # "...over the phone?" (Ramp), "...SMS to the phone number provided?" (Lucid): not the phone field, another rule's
        return Answer(None, "pass", "mentions a phone but is not a phone field")
    v = ctx.val("identity", "phone")
    cc = ctx.val("identity", "phone_country_code") or "+1"
    if re.search(r"country code|\+1|international", f.label.lower()) or f.kind == "tel" and re.search(r"intl|e\.?164", f.label.lower()):
        return Answer(f"{cc}{re.sub(r'[^0-9]', '', v)}", "rule")
    return Answer(v, "rule")


def _phone_type(ctx: Context, f: Field) -> Answer:
    if not f.options:
        return Answer("Mobile", "rule") if f.kind != "checkbox" else Answer(None, PASS)
    o = next((x for x in f.options if re.search(r"mobile|cell", x, re.I)), None)
    return Answer(o, "rule") if o else Answer(None, "skip" if not f.required else "unknown")


def _phone_code(ctx: Context, f: Field) -> Answer:
    """The country code of the phone number: +1, listed under United States and never under one of its islands."""
    cc = ctx.val("identity", "phone_country_code") or "+1"
    if not f.options:
        return Answer("United States of America (+1)" if f.kind == "combobox" else cc, "rule")
    o = pick_country("United States", f.options) if cc == "+1" else None
    o = o or next((x for x in f.options if re.search(rf"{re.escape(cc)}(?!\d)", x) and not TERRITORY_RX.search(x)), None)
    return Answer(o, "rule") if o else Answer(None, "unknown", f"no option for {cc}")


def _link(key: str):
    def fn(ctx: Context, f: Field) -> Answer:
        v, low = ctx.val("identity", key), f.label.lower()
        if _yn(f):   # "Do you have a portfolio?"
            asks = re.search(r"\b(do|would) you (currently )?(have|like to (include|share|add|provide)) (an? |any |your )?([\w-]+ ){0,2}(portfolio|web ?site|linkedin|github|blog|profile|link|url)\b"
                             r"(?! (manag|compan|of ))", low)
            return _yesno(ctx, f, "Yes" if v else "No") if asks and v != "SET_ME" else Answer(None, PASS)
        if f.options or re.search(r"\b(describe|explain|experience|manag(ed|ing|ement))\b", low):   # "Describe a portfolio you managed"
            return Answer(None, PASS)
        return _text(v) if v or key == "linkedin" else Answer(None, "skip")
    return fn


def _years(ctx: Context, f: Field) -> Answer:
    v = ctx.val("standard", "years_of_experience")
    if not v or v == "SET_ME":
        return Answer(None, "unknown")
    if _yn(f):
        return _skill(ctx, f)
    if re.search(r"(this|that|these|such|similar) (kinds?|types?|sorts?|lines?) of|have you (done|spent|been|worked (as|in|with))\b", f.label, re.I) \
            and not re.search(r"in total|overall|professional(ly)?\b|full[- ]time", f.label, re.I):
        return Answer(None, "unknown", "the years for this kind of work are not saved")
    items = [x for x in asked_skills(f.label)[0] if not re.search(r"role|field|industry|position|area|job|similar|related|relevant|profession|environment|setting|total|overall", x, re.I)]
    if items and not all(known_skill(x) for x in items):   # "years of experience in Java": not a year that is saved anywhere
        return Answer(None, "unknown", "years for something not in the experience file's skills")
    if f.options:
        o = match_option(v, f.options)
        if not o:
            # ranges like "1-3 years", "0-1 years", "Less than 1 year"
            n = float(re.sub(r"[^0-9.]", "", v) or 0)
            for opt in f.options:
                nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", opt)]
                low = opt.lower()
                if ("less than" in low or "under" in low) and nums and n < nums[0]:
                    o = opt
                    break
                if len(nums) >= 2 and nums[0] <= n <= nums[1]:
                    o = opt
                    break
                if len(nums) == 1 and ("+" in opt or "more" in low or "over" in low) and n >= nums[0]:
                    o = opt
                    break
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(v, "rule")


def _names(which: str):
    """first | last | preferred | full | preferred_full. A tick box about names ("I have a preferred name") stays as it is."""
    def fn(ctx: Context, f: Field) -> Answer:
        if f.kind == "checkbox" or f.options:
            return Answer(None, PASS)
        first, last = ctx.val("identity", "first_name"), ctx.val("identity", "last_name")
        pref = ctx.val("identity", "preferred_name") or first
        return _text({"first": first, "last": last, "preferred": pref, "full": f"{first} {last}", "preferred_full": f"{pref} {last}"}[which])
    return fn


def _typed_name(ctx: Context, f: Field) -> Answer:
    """"Type your full name below to sign": the name, in a box that takes text."""
    return _names("full")(ctx, f) if f.kind in ("text", "textarea") else Answer(None, PASS)


def _email(ctx: Context, f: Field) -> Answer:
    """The applicant's e-mail address, also when a whole sentence asks for it. A school or work address is another one, and
    a referee's or a manager's is not the applicant's at all."""
    low = f.label.lower()
    if f.options or f.kind in ("checkbox", "file") or len(low) > 110 or \
            re.search(r"consent|updates|receive|notif|communicat|marketing|may we|can we|manager|supervisor|referen|recruiter|colleague|emergency|parent|guardian|referr", low):
        return Answer(None, PASS)
    if re.search(r"\.edu\b", low) or re.search(r"(?<!non-)(?<!non )\b(school|university|college|student|academic|work|corporate)( issued)? e-?mail", low):
        return Answer(None, "skip" if not f.required else "unknown", "only one e-mail address is saved")
    return _text(ctx.val("identity", "email"))


def _publications(ctx: Context, f: Field) -> Answer:
    """A box for publications: none are saved, and the portfolio link is not one."""
    if f.options or f.kind in ("checkbox", "file") or _yesno_question(f):
        return Answer(None, PASS)
    return Answer("N/A", "rule") if f.required else Answer(None, "skip", "no publications saved")


def _grad_program(ctx: Context, f: Field) -> Answer:
    """"Describe your Masters or PhD program": there is none, and the bachelor's major is not the answer."""
    if f.options or f.kind not in ("text", "textarea") or re.search(r"undergrad|bachelor|\bbba\b|\bbs\b|\bba\b|current(ly)? pursuing|your degree\b", f.label, re.I):
        return Answer(None, PASS)
    return Answer("N/A", "rule", "no graduate degree") if f.required else Answer(None, "skip", "no graduate degree")


def _resume(ctx: Context, f: Field) -> Answer:
    return Answer(None, PASS) if f.options or f.kind == "checkbox" else Answer("__RESUME__", "rule")


def _open_note(ctx: Context, f: Field) -> Answer:
    if f.options or f.kind == "checkbox":
        return Answer(None, PASS)
    asks = writer.is_open(f.label) and writer.kind_of(f.label)   # "Anything else? Tell us why you want this role": worth an answer even when optional
    return Answer(None, "unknown" if f.required or asks else "skip")


_SKILL_WORDS = re.compile(r"\bexperience\b|proficien|familiar|knowledge of|\bskills?\b|expertise|fluent|years of|programming|\bcode in\b", re.I)


def _no(ctx: Context, f: Field) -> Answer:
    """The standing no's: no conflict, no relatives there, no government post, no record. The same word in a question about
    experience ("experience managing vendors") is another question."""
    if _SKILL_WORDS.search(the_question(f.label)):
        return Answer(None, PASS)
    return _yesno(ctx, f, "No")


def _too_early(ctx: Context, label: str) -> bool:
    """The question names a period that starts before availability.start_date ("1 March 2027 to 31 August 2027")."""
    first, spans = parse_month_year(ctx.val("availability", "start_date")[:7]), dates_in(the_question(label))
    return bool(first and spans and spans[0][1] < (first[1], first[0]) and re.search(r"start|begin|from|commenc|period|duration|internship|program|full[- ]time|availab|commit", label, re.I)
                and not re.search(r"graduat|enroll?ed|degree", label, re.I))


def _willing(ctx: Context, f: Field) -> Answer:
    """Able, willing or available to do what the job asks (its dates, hours, place, travel): yes. Never a claim of a skill."""
    ask = the_question(f.label)
    if asks_for_words(f.label) and not _yn(f) or (_SKILL_WORDS.search(ask) and not READY_RE.search(ask)):
        return Answer(None, PASS)
    if _too_early(ctx, f.label):
        return Answer(None, "unknown", "it starts before your earliest start date (availability.start_date)")
    return _yesno(ctx, f, "Yes")


def _adult(ctx: Context, f: Field) -> Answer:
    """18 or older (standard.over_18). "Are you under 18?" and "Are you a minor?" ask the same thing the other way round."""
    v = ctx.val("standard", "over_18")
    if v and re.search(r"(under|below|younger than|less than)( the age of)? (18|eighteen)|\ba minor\b", the_question(f.label), re.I):
        v = "No" if is_yes(v) else "Yes"
    return _yesno(ctx, f, v)


def _applied_before(ctx: Context, f: Field) -> Answer:
    if asks_for_words(f.label) and not f.options or re.match(r"\s*if\b", f.label, re.I):
        return Answer(None, PASS)
    return _yesno(ctx, f, ctx.val("standard", "previously_applied"))


def _statement(ctx: Context, f: Field) -> Answer:
    """"I understand that...", "I agree to...": an acknowledgement. One that states a fact about the applicant ("I certify
    that I am 21", "...that I have two years of experience") is left to the rules for that fact."""
    if re.search(r"that i (am|have (?!read|reviewed|received|been (informed|provided|given))|hold|possess|do not have|live|reside|can)\b", f.label, re.I):
        return Answer(None, PASS)
    return _consent(ctx, f)


def _disclosure(ctx: Context, f: Field) -> Answer:
    """A page of terms in the label (an e-signature disclosure): read as an agreement, whatever words it happens to contain."""
    if f.label.rstrip().endswith("?") or not re.search(r"disclosure|consent|agree|terms|privacy|acknowledg", f.label, re.I) \
            or AUTH_RE.search(f.label) or not (f.options or f.kind == "checkbox"):
        return Answer(None, PASS)
    return _consent(ctx, f)


EASTERN = {"Ontario", "Quebec", "New York", "New Jersey", "Massachusetts", "Pennsylvania", "Connecticut", "Georgia", "Florida", "Ohio", "Virginia", "Maryland"}


def _time_zone(ctx: Context, f: Field) -> Answer:
    """The time zone of location.current_city, as far as it is certain (Eastern)."""
    if _yn(f):
        return Answer(None, PASS)
    if ctx.home()[1] not in EASTERN:
        return Answer(None, "unknown")
    if not f.options:
        return Answer("Eastern Time (ET)", "rule")
    o = next((x for x in f.options if re.search(r"\bE[SD]?T\b|eastern (time|standard|daylight)|^eastern\b|new york|toronto", x, re.I)), None)
    return Answer([o] if o and f.kind == "multiselect" else o, "rule") if o else Answer(None, "unknown", "no option for Eastern time")


def _ai_use(ctx: Context, f: Field) -> Answer:
    """How AI is used at work, from the AI line of bank.yaml: daily use, and a tool that was built."""
    line = ai_line()
    if not line or not re.search(r"\bai\b|artificial intelligence|llm|chatgpt", f.label, re.I):
        return Answer(None, PASS)
    built, daily = re.search(r"\bbuilt\b", line, re.I), re.search(r"\bdaily\b", line, re.I)
    if _yn(f):   # "Have you built or contributed to an AI project?"
        return _yesno(ctx, f, "Yes") if built and re.search(r"\b(built|build|contributed|developed|created|worked on|project)\b", f.label, re.I) else Answer(None, PASS)
    if not f.options or not re.search(r"how (do )?you (currently )?use|describes", f.label, re.I):
        return Answer(None, PASS)
    for ok, rx in ((built, r"\b(design|build|built|automate|create|develop)\b"), (daily, r"regularly|daily|frequent|every ?day|often|most of my")):
        o = next((x for x in f.options if ok and re.search(rx, x, re.I) and not re.search(r"\b(not|never|opposed|rarely)\b|don.t", x, re.I)), None)
        if o:
            return Answer(o, "rule", "from the AI line of bank.yaml")
    return Answer(None, "unknown")


def _job_code(ctx: Context, f: Field) -> Answer:
    """"Please indicate the job code in the posting": the code the posting gives."""
    if f.options or f.kind not in ("text", "textarea", "number"):
        return Answer(None, PASS)
    m = re.search(r"\b(?:job|requisition|req|posting|position|reference)\.? ?(?:code|id|number|no\.?|#)\W{0,4}([A-Z]{0,5}-?\d[\w-]{2,})", ctx.posting, re.I)
    return Answer(m.group(1), "row") if m else Answer(None, "unknown" if f.required else "skip", "no job code in the posting")


def _situation(ctx: Context, f: Field) -> Answer:
    """"Which describes your situation?" with options about living nearby or moving: the one that says willing to relocate."""
    o = _relocation_option(f.options or []) if is_yes(ctx.val("location", "willing_to_relocate")) else None
    return Answer(o, "rule") if o else Answer(None, PASS)


def _finishing(ctx: Context, f: Field) -> Answer:
    """"Will you graduate between January and June 2028?": the graduation date against the dates in the question. Without a
    date, "before the start of the internship" is the only other thing it can be compared with, and that comes first."""
    if not _yesno_question(f) or re.match(r"\s*if\b", f.label, re.I):
        return Answer(None, PASS)
    if _other_field(ctx, f.label):
        return Answer(None, "unknown", f"asks for another field than {ctx.val('education', 'major')}")
    grad = _graduates(ctx)
    fits = date_fits(f.label, grad) if grad else None
    if fits is None and grad and not re.search(r"have you (already )?(graduated|completed)|\b(before|by|prior to)\b|recent graduate", f.label, re.I):
        return Answer(None, "unknown", "which date it means is not clear")
    return _yesno(ctx, f, "Yes" if fits or (fits is None and _graduated(ctx)) else "No")


# How the application itself was made, and numbers that belong to nobody but the applicant.
_AI = r"(ai|a\.i\.|artificial intelligence|chat ?gpt|llms?|gpt|generative ai|claude|copilot)"
_APPLYING = r"((this|your|the|my) (job )?(application|answers?|responses?|cover letter|resume|submission)|these (answers|questions|responses)|your own (words|voice)|(application|hiring|interview) process)"
AI_RX = (rf"\bai policy\b|(automated|automation) (script|tool|means|software|system|bot|application|submission)s?\b|\bbots?\b(?=.{{0,40}}(appl|submit|complet))|spoofing|"
         rf"(confirm|verify|prove|certify).{{0,30}}\bhuman\b|\b(are|am|you.re|i.m) (a |an )?(real )?human\b|"
         rf"\b(use|used|using|usage of|written|generated|assisted|help(ed)? (by|from|of)|created)\b[^.?]{{0,30}}\b{_AI}\b[^.?]{{0,60}}\b{_APPLYING}|"
         rf"{_APPLYING}[^.?]{{0,60}}\b(use|used|using|written|generated|assisted|help(ed)? (by|from|of)|created)\b[^.?]{{0,30}}\b{_AI}\b|"
         rf"(do|did|does|will|would|must|should|may|can|have) ?(not|n.t)( \w+){{0,4}} (use|used|using|rely|relied)( on| of)?( \w+){{0,3}} {_AI}\b|"
         rf"without (the )?((use|using|help|assistance|aid)( of)?( \w+){{0,2}} )?{_AI}\b|(no|not|non) ?-?{_AI}[- ](generated|assist\w*|written)")
PRIVATE_RX = (r"social security|\bssn\b|social insurance|\bsin (number|#)|passport (number|no\b|#|id)|date of birth|birth ?date|\bd\.?o\.?b\.?\b|\bbirthday\b|"
              r"licen[cs]e (number|no\b|#)|national (id|identification|identity)( card)?( number)?\b(?! guard)|tax ?(payer)? ?id|"
              r"(bank|account|routing|credit card|debit card|iban)( account)? (number|details|information)")
LIVES_RX = (r"\bdo you (currently |presently |already |now |permanently |physically |also |all )*(live|reside)\b|"
            r"\bare you (currently |presently |already |now |permanently |physically |also |a |an |legally )*(living|residing|located|based|local|resident)\b|"
            r"\bis your (current |primary |permanent |home )?(residence|home|home address|address) (in|within|located)\b|"
            r"\bi (currently )?(live|reside|am (located|based|a resident))\b|within (a )?(reasonable )?commut|commutable distance|within \d+ ?(miles|km|kilomet\w+|minutes)\b|"
            r"\bare you (currently )?in (the )?[\w .,'-]{2,40}(area|region|city|metro)\b")

RULES: list[tuple[str, object]] = [
    # only you: how the application was made, and private numbers
    (AI_RX, _ai_help),
    (PRIVATE_RX, _private),
    (SANCTIONED_RX, _sanctioned),
    # how did you hear (before the links and the referral rule: their words are in its options and its text)
    (HEARD_RX, _heard),
    # names
    (r"(first|given) (name )?(and|&|/|\+) (last|family)( name)?|preferred full name", lambda c, f: _names("preferred_full" if re.search("prefer|chosen", f.label, re.I) else "full")(c, f)),
    (r"^(legal )?first name|given name", _names("first")),
    (r"^(legal )?last name|surname|family name", _names("last")),
    (r"preferred (first )?name|chosen (first )?name|nickname|what (should|would you like) (we|us) (to )?call you", _names("preferred")),
    (r"^(full )?(legal )?name$|^(full )?legal name|^your (full )?name|^name \(|^applicant('s)? (full )?name|^candidate name", _names("full")),
    (r"(typ(e|ing)|enter(ing)?|sign(ing)?( with)?|print(ing)?) (your |my )(full |legal |first and last )*name", _typed_name),
    (r"pronoun", lambda c, f: Answer(c.val("identity", "pronouns") or None, "rule" if c.val("identity", "pronouns") else "skip")),
    # contact
    (r"^(confirm |verify |re-?enter |repeat |confirm your )?(work |personal |preferred |primary |contact |your )?e-?mail( address)?\s*(\*|:|\(.*\))?\s*$|^e-?mail\b.{0,20}$",
     lambda c, f: _text(c.val("identity", "email"))),
    (r"\byour\b.{0,30}\be-?mail\b|\be-?mail address\b", _email),
    (r"phone ext|\bext(ension)?\.?\s*$|extension.{0,12}phone", lambda c, f: Answer(None, "skip" if not f.required else "unknown", "no phone extension")),
    (r"(phone|telephone|mobile)( number)?( device)? type|type of (phone|device)|\bdevice type", _phone_type),
    (r"country (phone|calling|dial\w*) code|(phone|mobile|telephone).{0,20}country code|country code.{0,20}(phone|mobile)|^country code$|dial(l?ing)? code", _phone_code),
    (r"phone|\bmobile\b|telephone|\bcell\b", _phone),
    (r"\bpassword\b", lambda c, f: Answer(None, "skip" if not f.required else "unknown", "no password to give")),
    (r"linkedin", _link("linkedin")),
    (r"github", _link("github")),
    (r"twitter|\bx\.com|instagram|dribbble|behance", lambda c, f: Answer(None, "skip")),
    (r"google scholar|^publications?\s*(\(.*\))?\s*[*:]?$|\bpublications?\b.{0,30}\b(urls?|links?|list)\b|\b(urls?|links?|list)\b.{0,30}\bpublications?\b", _publications),
    (r"portfolio|personal (web)?site|web ?site|\bblog\b|\burls?\b|\bother (url|link)", _link("website")),
    # documents
    (r"resume|cv\b|curriculum", _resume),
    (r"cover letter|additional (information|info|comments?)|anything else|message to the hiring", _open_note),
    # authorization (before education: "sponsorship" must not be read as a school question)
    (r"spons?or", lambda c, f: _auth(c, f, "needs_sponsorship")),
    (r"visa (status|type|support)|immigration|work permit|(employment|work) (pass|visa)|require .*visa", lambda c, f: _auth(c, f, "needs_sponsorship")),
    (r"authori[sz]ed|authori[sz]ation to work|legally (able|eligible|permitted)|eligib(le|ility) to work|right to work|work authorization|lawfully",
     lambda c, f: _auth(c, f, "authorized")),
    (r"\b(cpt|opt|ead)\b", _cpt_need),
    # military service asked directly ("Have you ever served in the Armed Forces ... National Guard?", a spouse who
    # served, the MOS code): before citizenship, whose "national" would read "National Guard" as a citizenship question
    (r"(served|serving|service member|spouse|partner|military (job|specialty|occupation|branch|status)|\bmos\b).{0,160}"
     r"(armed forces|military|national guard|reserves?\b)|^(if yes, )?please share your military", _military),
    (r"international student", _only_you),
    (r"citizen|permanent resident|green card|(?<!inter)national(?! guard)|u\.?s\.? person|export control", _citizenship),
    (r"security clearance|clearance", lambda c, f: _yesno(c, f, "No")),
    # a page of terms, before the rules that would find a street, a school or a phone in it
    (r"^.{300,}$", _disclosure),
    (r"^(by (checking|ticking|selecting|clicking|signing|submitting)[^?]{0,90}[, ] ?)?i (hereby |also |do |have )?(understand|acknowledge|agree|certify|confirm|consent|attest|accept|authorize|"
     r"read|reviewed)\b", _statement),
    (r"\btime ?zone\b", _time_zone),
    (r"(job|requisition|req|posting|position) (code|id|number|#)", _job_code),
    # where you live now, and moving
    (r"\b(type|enter|write|put|state) .{0,12}\brelocating\b", _relocate),
    (r"describes? your (current|present|future).{0,30}situation|current or future situation|which (of the following )?(best )?describes your (location|situation)", _situation),
    (LIVES_RX, _lives_in),
    # address: the mailing address, typed only where a form requires it
    (r"street|address line|^((permanent|physical|legal|full|complete) )?address:?$|mailing address|home address", _address),
    (r"\bzip\b|postal", _postal),
    (r"\bcity\b.{0,30}\b(state|province|region|country)\b", _location),
    (r"countr(y|ies)\b.{0,40}\b(anticipat|expect|plan|intend|hope|like|want|prefer)\w*\b.{0,30}\b(work|based|located)", _work_country),
    (r"^country(?! code)|country of residence|country/region|(which|what) country|countr(y|ies)\b.{0,40}\b(live|living|reside|residing|residence|located|based)\b", _country_field),
    (r"(?<!united )\bstates?\b(?! of america)|\bprovince\b|^region\b|state/province", _state),
    (r"where (do|will|would) you (be|plan|intend|expect|want|like|prefer|going)\w*\b|working from|plan(ning)? (on|to) work(ing)? (from|in)|work location|^where will you|"
     r"(what|which) (city|location|office)\b.{0,30}\bwill you|"
     r"(preferred|preference|desired|ideal|top|first|second) .{0,20}\b(office|location|city|site|campus)\b|\b(office|location|city|site|campus) (preference|choice)|"
     r"(which|what)( of (our|the|these|the following))? (office|location|site|campus|cit(y|ies))s?\b.{0,60}\b(interest|prefer|like|want|apply|applying|consider|work)", _work_place),
    (r"^((current|residential|home|your|present) )?(city|town)\b|current (city|location|residence|place of residence)|where (in the world |exactly )?(are you|do you) "
     r"(currently |presently |now )?(located|live|living|based|reside|residing)|based out of|your (current |home )?(location|city)|^location|"
     r"(city|town|location|area|place) of residence|(which|what|in what|in which) (city|town|metro\w*( area)?|location|area)\b.{0,30}\b(live|living|reside|residing|located|based)\b", _location),
    (r"relocation (assistance|support|package|benefit|stipend|help)", _no_relocation_help),
    (r"relocat", _relocate),
    (r"remote|hybrid|on-?site|in[- ]office|in[- ]person|work (setting|arrangement|preference|model)|commut|work from|\brto\b|return[- ]to[- ]office|"
     r"days? (a|per|each) week (in|at|from) (the|our|an)\b", _work_setting),
    # EEO / demographics
    (r"hispanic|latin[oaxe@]\b", lambda c, f: _eeo(c, f, "hispanic_latino")),
    (r"\brace\b|\bracial|ethnic", lambda c, f: _eeo(c, f, "race_ethnicity")),
    (r"gender|\bsex\b", lambda c, f: _eeo(c, f, "gender")),
    (r"veteran|military|armed forces", lambda c, f: _eeo(c, f, "veteran")),
    (r"disabilit|handicap", lambda c, f: _eeo(c, f, "disability")),
    (r"sexual orientation|transgender|lgbt", lambda c, f: _eeo(c, f, "default")),
    (r"first[- ]generation|socio-?\s?economic|household income|neurodiver", lambda c, f: _eeo(c, f, "default")),
    # the standing no's that mention a university, a member or an employer: before the rules for those
    (r"know (any ?one|any ?body|any (current|former|person|employee))|friends? or famil|relatives? (who |that )?(work|employ)|\brelatives?\b|related to (an |any |a )?(employee|anyone|someone)|"
     r"family member|familial|member of your household|conflict of interest|relationship with (an |any )?(employee|director)|spouse|immediate family", _no),
    # education: yes/no questions first (enrolled, a degree, a date), then the plain fields
    (r"\b(double|dual|joint|second|concurrent)[- ](degree|major|program)|double[- ]major", _double_degree),
    (r"(returning|return|going back|go back|continu\w+|resum\w+)\b.{0,25}\b(school|universit\w+|college|studies|your (degree|education))", _after_internship),
    (r"(will|do|are|have|did|is) you.{0,40}\b(graduat\w*|(complet|finish)\w* (of )?(your|a|the) (\w+ ){0,2}(degree|studies|coursework|diploma|education))", _finishing),
    (r"what year.{0,30}\b(start|begin|began|enter|enroll)\w*\b.{0,40}(school|universit|college|degree|studies|program)", lambda c, f: _edu_start(c, f, "year")),
    (r"(school|universit\w*|college|institution)\b.{0,60}\b(located|location|situated|city|state|province|country)\b|where is your (school|universit|college)", _school_place),
    (r"enrol|student|degree|diploma|\bged\b|bachelor|master[\u2019']?s|\bph\.?d|undergrad|high school|pursuing|describes your education", _studies),
    (r"\b(masters?|master[\u2019']s|ms|m\.s\.|mba|ph\.?\s?d|doctoral|(?<!under)graduate)\b.{0,30}\b(program|research|thesis|dissertation|advis[eo]r|studies|field|focus)\b", _grad_program),
    (r"certificat(e|es|ion|ions)\b|\bcertified\b|\bcredentials?\b|professional (licen[cs]|designation)", _certifications),
    (r"\b(do|have|are|did) you\b.{0,70}\b(cpa|cfa|cfp|caia|frm|pmp|capm|csm|cspo|cissp|cisa|eit|finra|sie|six sigma|charterholder|registered nurse|"
     r"notary|series (3|6|7|24|57|63|65|66|79|82|86|87)|(securities|real estate|insurance|nursing|teaching|law|bar|pe|cdl|forklift) (licen[cs]e|exam|admission))\b", _credential),
    (r"(graduat|completion).{0,30}\bmonth\b.{0,12}\byear\b|\bmonth\b.{0,12}\byear\b.{0,30}(graduat|completion)|(graduat|completion).{0,30}(mm|month)\W{0,3}(yy|year)", lambda c, f: _grad_part(c, f, "both")),
    (r"what year.{0,40}(graduat|complet|finish|degree)|(graduat\w*|completion|degree|diploma)\b.{0,20}\byear\b", lambda c, f: _grad_part(c, f, "year")),
    (r"(school|universit\w*|college|institution)s?\b(?!.{0,40}\b(year|level)\b)|alma mater", _school),
    (r"\bstem\b", lambda c, f: _yesno(c, f, "Yes" if re.search(r"engineer|computer|math|statist|physic|chemis|biolog|data science|"
                                                                 r"information systems|science", c.val("education", "major") or "", re.I) else "No")),
    (r"degree (type|level)|highest (level of )?education|education level|level of (education|study|school\w*)|highest level|degree", _degree),
    (r"\bmajor\b(?! life)|field of study|discipline(?!d)|concentration|program of study|area of study|course of study",
     lambda c, f: _text(c.val("education", "major")) if not _yn(f) else Answer(None, PASS)),
    (r"\ba minor\b(?! in\b)", _adult),
    (r"\bminor\b", lambda c, f: Answer(None, PASS) if _yn(f) else Answer(c.val("education", "minor") or None, "rule" if c.val("education", "minor") else "skip")),
    (r"\bc?gpa\b|grade point|grade average|(cumulative|academic) average", _gpa),
    (r"\b(graduat\w*|completion|end|ending|finish\w*)\b.*\bmonth|month.*\b(graduat|completion)", lambda c, f: _grad_part(c, f, "month")),
    (r"\b(graduat\w*|completion|end|ending|finish\w*)\b.*\byear|year.*\b(graduat|completion)|class of", lambda c, f: _grad_part(c, f, "year")),
    (r"graduat|expected (completion|end date)|anticipated (completion|end)|when (do|will) you (expect to )?(graduate|finish|complete)", lambda c, f: _grad_part(c, f, "both")),
    (r"when (can|could|are|would|will) you (be )?(start|available|able to (start|begin|join)|join|begin)", _start_date),
    (r"(start|begin|commence)\w* (date|month|year)|^start|available to start|availability|earliest|date.{0,20}\bavailable\b|available.{0,20}\bdate\b", _start_date),
    (r"year (of study|in school)|academic (year|standing|level)|what year|class (standing|level|year)|current (year|level)|rising (sophomore|junior|senior)|(freshman|sophomore|junior|senior)s? (or|/|and) (rising )?(freshman|sophomore|junior|senior)|"
     r"are you (currently )?(a|an) (current |college |university )?(freshman|sophomore|junior|senior)\b(?! \w+(er|or|ist|ant|yst)\b)|"
     r"classification|school year", _class_year),
    # standard questions
    (r"\breferr?ed (by|to|you)|\breferrer|\breferral\b|who referred", _referral),
    (EMPLOYED_RX, _employed_here),
    (r"contractor|contract (worker|employee|position)|consultant (for|to|with)|vendor|temporary (worker|employee)|staffing agency|"
     r"through an agency|intern(ed)? (here|for|with) (us|this company)", _no),
    (r"government (official|employee|employment|relations|position)|politically exposed|public official|foreign official|state[- ]owned|fcpa|anti-?bribery|"
     r"elected office|political (party|office)", _no),
    (r"convict|criminal|felony|misdemeanou?r|pending charges|offen[cs]e|arrest", _no),
    (r"sanction|debarred|restricted part|denied part|excluded part|person of interest|export control list|watch ?list", _no),
    (r"currently (work|employed) (for|by|at|with) a competitor|competitor", _no),
    (r"(require|need|request)\w*.{0,40}accommodation|accommodation.{0,40}(require|need|request)", lambda c, f: _yesno(c, f, "No")),
    (r"essential functions|reasonable accommodation|physical (requirements|demands)|able to perform", lambda c, f: _yesno(c, f, "Yes")),
    (r"reliable (means of )?transportation|own transportation|able to travel|can you travel|willing to travel", lambda c, f: _yesno(c, f, "Yes")),
    # facts that are answered once they are saved (standard.* in answers.yaml), and not before
    (r"(driver|driving).{0,3} licen[cs]e|clean driving|driving record", _if_saved("drivers_license", "whether you have a valid driver's licence")),
    (r"\b21\b.{0,14}(years|or older|or over|\+)|(at least|over|older than|are you) 21\b|legal drinking age", _if_saved("over_21", "whether you are 21 or older")),
    (r"\b(been|were|was) (\w+ )?(fired|terminated|dismissed|discharged|let go|laid off)\b|asked to resign|involuntar\w+ (terminat|separat)", _if_saved("ever_dismissed", "whether you were ever dismissed from a job")),
    (rf"\blanguages?\b(?! (model|processing))|bilingual|multilingual|\bfluen(t|cy|tly)\b|\b(speak|read|write|spoken|written|proficien\w*|conversational|native)\b.{{0,40}}\b(english|{_TONGUES})\b|"
     rf"\b(english|{_TONGUES})\b.{{0,30}}\b(speak\w*|proficien\w*|language|skills?)\b", _languages),
    (r"\b(18|eighteen)\b(?=.{0,14}(years|or older|or over|or above|\+|and (older|over|above)|\?|$))|(at least|over|under|below|older than|are you) (18|eighteen)\b|legal(ly)? (working )?age|"
     r"age requirement|\bof age\b", _adult),
    (r"\b(willing|able|available|comfortable|prepared|commit|can you|could you|are you open|open to)\b.{0,80}\b(work|start|attend|relocate|overtime|weekends?|shifts?|"
     r"onsite|on-site|in[- ]person|full[- ]time|part[- ]time|program(?! in\b)|term|hours|schedule|training|travel|location|office|hybrid|duration|dates)\b", _willing),
    (r"\b(sat|act|gre|gmat|lsat|mcat)\b.{0,30}score|standardized test", _test_score),
    (r"currently employed|employment status|are you (currently )?(working|employed)", _currently_employed),
    (r"intern(ship)?\b.{0,60}\bor\b.{0,60}co-?op|co-?op\b.{0,60}\bor\b.{0,60}intern", _intern_or_coop),
    (r"previously applied|applied (to|with|for|here)\b.{0,60}\b(before|past|previously)|applied before|(ever|previously|already) (applied|interviewed)|interviewed (with|at|for|here)|"
     r"(engaged|involved|participated) in (the|our|a) recruit", _applied_before),
    (r"(current|previous|former|most recent|last|latest|present|recent|prior)( (or|and|/) (current|previous|former|most recent|last|past))? (employer|company|organi[sz]ation|workplace)|"
     r"^(company|employer|organi[sz]ation)( name)?$|name of (your )?(current |previous |last |most recent )?(employer|company)|where do you (currently )?work\b|current/(previous|most recent|last)", _employer("company")),
    (r"(current|previous|former|most recent|last|latest|present|recent|prior)( (or|and|/) (current|previous|former|most recent|last|past))? (job )?(title|role|position|occupation)|"
     r"^(job |position |role )?title$|^(position|occupation)$", _employer("title")),
    (r"\b(use|using|built|build|contributed|developed)\b.{0,60}\b(ai|artificial intelligence|llms?|chatgpt)\b|\bai\b.{0,40}\b(tools?|project)\b", _ai_use),
    (r"rate your|how would you rate|familiarity|proficien|how (comfortable|experienced|confident|skilled)|level of (experience|comfort|expertise)|"
     r"on a scale", _self_rating),
    (r"years? of (relevant |professional |work |related |full[- ]time )*experience|how many years|experience level|years.{0,20}experience", _years),
    (r"(which|what|select|check|mark)\b.{0,60}\b(tools|skills|software|platforms|technolog\w+|programs)\b", _skills_list),
    (r"\bexperienced?\b|proficien|familiar|knowledge of|\bskills?\b|worked with|\bknow how\b", _skill),
    (r"background check|drug (test|screen)|reference check", lambda c, f: _yesno(c, f, c.val("standard", "background_check_consent"))),
    (r"salary|compensation|\bpay (rate|expectation|range|requirement)|hourly rate|(desired|expected|expecting) (pay|wage|rate)|wage expectation|\bpay\?|posted range", _salary),
    (r"non-?compete|restrictive covenant|bound by any agreement", _no),
    (r"privacy|consent|acknowledge|agree|certif|\bterms\b(?! (are|of availability|would))|accurate|i confirm|opt[- ]in|data (retention|processing|protection)|information notice|gdpr|"
     r"keep (my|your) (data|information)|contact (you|me) .{0,40}\b(future|other) (roles|opportunit\w+|positions|openings|jobs)|marketing|newsletter|job alerts|talent (community|network|pool)|text messag|\bsms\b|texting|whatsapp", _consent),
]

_COMPILED = [(re.compile(p, re.I), fn) for p, fn in RULES]
_HEARD_RX = re.compile(HEARD_RX, re.I)
_SPECIFY_RX = re.compile(r"please (specify|share more|elaborate|explain)|^(if )?(you )?(selected |chose |answered )?.{0,3}other\b|if (you )?(selected|chose|answered|picked)|please let us know", re.I)
EEO_PATTERNS = [re.compile(p, re.I) for p in (r"hispanic|latin[oaxe@]\b", r"\brace\b|\bracial|ethnic", r"gender|\bsex\b", r"veteran|military|armed forces",
                                              r"disabilit|handicap", r"sexual orientation|transgender|lgbt",
                                              r"first[- ]generation|socio-?\s?economic|household income|neurodiver")]

# Questions that only answers.yaml may answer: work status and the address. They never go to Claude,
# whatever the rules make of them; a required one without a rule answer stops the application.
AUTH_RE = re.compile(r"citizen|permanent resident|green card|sponsor|visa|immigration|authori[sz]ed|eligib\w* to work|"
                     r"right to work|work (permit|authori[sz]ation)|lawfully", re.I)
ADDR_RE = re.compile(r"street|\baddress\b|postal|\bzip\b", re.I)


def is_protected(label: str) -> bool:
    label = label or ""
    if AUTH_RE.search(label):
        return True
    return bool(ADDR_RE.search(label)) and not re.search(r"e-?mail|web|url|linkedin|ip address", label, re.I)


def _has_set_me(v) -> bool:
    return "SET_ME" in str(v or "") if not isinstance(v, (list, tuple)) else any("SET_ME" in str(x) for x in v)


def _wants_words(label: str) -> bool:
    """A text box that wants a name, a place or a sentence: never a bare Yes or No."""
    return asks_for_words(label) or bool(re.match(r"\s*if\b", label, re.I) and not label.rstrip().endswith("?"))


# A statement the form only lets you acknowledge ("Yes, I acknowledge.", "I agree", "Acknowledged"): nothing to choose.
_ACK_OPTION_RX = re.compile(r"^\s*(yes\W*)?(i\s+)?(acknowledge|acknowledged|understand|understood|agree|agreed|accept|accepted|have read)\b", re.I)
_FIRST_PERSON_RX = re.compile(r"\b(?:i|i['\u2019]m|my|me)\b(?!-)", re.I)   # not the I of "Form I-9"
_MENTIONS_AI_RX = re.compile(rf"\b{_AI}\b|large language model|generative (software|tools?)", re.I)
_I_NEED_CLAIM_RX = re.compile(r"\b(?:require|need)\b(?!\s+(?:no|not)\b)[^.;!?]{0,60}\b(?:sponsor\w*|visas?|permit|authori[sz]ation|green card|h-?1-?b|cpt|opt)\b", re.I)
_NEED_NEGATED_RX = re.compile(r"(?:\bnot|n['\u2019]t|\bnever|\bno longer)\s+(?:\w+\s+){0,2}$", re.I)   # "will not require", "don't need"
_I_LACK_RX = re.compile(r"\b(?:am|was|is|are)\s+not\b|\b(?:i['\u2019]m\s+not|isn['\u2019]t|aren['\u2019]t|wasn['\u2019]t)\b|"
                        r"\b(?:do|does|did)\s+not\s+(?:have|hold|possess)\b|\b(?:don|doesn|didn)['\u2019]t\s+(?:have|hold|possess)\b|"
                        r"\bcan(?:not|['\u2019]t)\b|\bunable\b", re.I)


def _claims_a_status(ctx: Context, sentence: str) -> bool:
    """A sentence in the first person about work status that the applicant could not sign: a need for a visa or sponsorship,
    "I am not ..." or "I cannot ..." (even after an "if"), a permanent residence or green card, or a citizenship answers.yaml
    does not hold. "I certify that the answers about my work authorization are true", "if hired I will be required to
    provide proof of authorization" and "I do not require sponsorship" are fine."""
    if not (_FIRST_PERSON_RX.search(sentence) and AUTH_RE.search(sentence)):
        return False
    t = re.sub(r"\bu\.s\.(?:a\.)?|\bu\.s\b", "us", sentence.lower())
    if any(not _NEED_NEGATED_RX.search(t[:m.start()]) for m in _I_NEED_CLAIM_RX.finditer(t)):
        return True
    if _I_LACK_RX.search(t) or re.search(r"permanent resident|green card|lawful resident", t):
        return True
    raw = _g(ctx.a, "identity", "citizenship")
    mine = [str(c).lower().strip() for c in (raw if isinstance(raw, (list, tuple)) else [raw] if raw else []) if str(c).strip()]
    if any(re.match(r"(us|usa|united states|america)\b", c) for c in mine):
        mine += ["us", "usa", "united states", "america"]
    for m in re.finditer(r"\b(?:citizen|national|citizenship)\s+(?:of|in)\s+(?:the\s+)?([a-z][a-z .'-]{1,40})", t):
        if not any(re.match(rf"{re.escape(c)}\b", m.group(1)) for c in mine):
            return True   # "a citizen of the United Kingdom", where answers.yaml says otherwise (or says nothing)
    return False
_ACK_REFUSAL_RX = re.compile(r"\bnot\b|n['\u2019]t\b|\bdecline|\bdisagree|\brefuse|\bno\b", re.I)


def _acknowledged(ctx: Context, f: Field, label: str) -> Answer | None:
    """A statement the form only lets you acknowledge, read as a work-status question because of its words ("Company-sponsored
    educational programs", "candidates must be authorized to work in the United States", "proof of citizenship will be
    required"): the one answer the form takes. Never for a statement about AI or a private number (only you answer those),
    and never when the statement itself says something about the applicant's status that answers.yaml contradicts."""
    opts = [str(o) for o in (f.options or []) if str(o).strip()]
    if f.kind not in ("select", "radio", "multiselect", "combobox") or not opts:
        return None
    if not all(_ACK_OPTION_RX.search(o) and not _ACK_REFUSAL_RX.search(o) for o in opts):
        return None
    if re.search(AI_RX, label, re.I) or re.search(_MENTIONS_AI_RX, label) or re.search(PRIVATE_RX, label, re.I) \
            or any(_false_status(ctx, t, True) for t in [label] + opts):
        return None   # anything about AI stays the applicant's, even where AI_RX does not see a question in it (Waymo)
    if any(_claims_a_status(ctx, x) for x in re.split(r"[.;!?]+", label)):
        return None   # "I acknowledge that I will require sponsorship": a claim about the applicant, not about the company
    return Answer([opts[0]] if f.kind == "multiselect" else opts[0], "rule", "a statement to acknowledge: the only answer the form takes")


def answer(f: Field, ctx: Context) -> Answer:
    """Rule-based answer for one field. Unknown questions return source='unknown'."""
    label = " ".join((f.label or "").split())
    prot = is_protected(label)
    kind, row = ctx.block.get(id(f), ("", 0))
    if kind == "job":
        a = _job_row(ctx, f, row)
        if a is not None:
            return a
    if f.section in ("eeo", "demographic") and not any(p.search(label) for p in EEO_PATTERNS) and not _HEARD_RX.search(label) \
            and not re.search(r"\bconsent\b|acknowledge|\bagree\b", label, re.I) and not (writer.is_open(label) and not f.options):
        return _eeo(ctx, f, "default")
    for pat, fn in _COMPILED:
        if pat.search(label):
            try:
                a = fn(ctx, f)
            except Exception as e:  # noqa: BLE001
                a = Answer(None, "unknown", f"rule error: {type(e).__name__}: {e}")
            if a.source == PASS:   # the rule recognised the words but not the question: the next rule may
                continue
            if a.value == "__RESUME__":
                return a
            if not prot and a.value in ("Yes", "No") and not f.options and f.kind in ("text", "textarea") and _wants_words(label):
                continue           # "When could you start?" is not a yes
            if _has_set_me(a.value):   # a rule that pasted a SET_ME value (a name, the LinkedIn URL...) stops the application too
                return Answer(None, "set_me")
            if a.source == "unknown" and f.options and a.value is None and not a.note:
                a.note = "rule matched but no option fits"
            if (a.source in ("rule", "row") and f.kind in ("radio", "select", "multiselect") and f.options
                    and isinstance(a.value, str) and not match_option(a.value, f.options)):
                a = Answer(None, "unknown", "the rule's answer fits none of the options")   # let Claude or a person decide
            if prot and a.source not in ("rule", "row", "set_me", "skip"):
                return _acknowledged(ctx, f, label) or Answer(None, "protected", a.note or ONLY_YOU)
            return a
    return (_acknowledged(ctx, f, label) or Answer(None, "protected", ONLY_YOU)) if prot else Answer(None, "unknown")


_JOB_HEAD_RX = re.compile(r"^(name of (the )?)?(company|employer|organi[sz]ation)( name)?\s*[*:]?$", re.I)
_SCHOOL_HEAD_RX = re.compile(r"^(name of (the )?)?(school|universit\w+|college|institution)( (or|/|and) (school|universit\w+|college))?( name)?\s*[*:]?$", re.I)
_ROW_PART_RX = re.compile(r"title|position|\brole\b|location|\bcity\b|\bstart|\bend\b|\bfrom\b|^to\b|until|month|year|\bdates?\b|current|descri|responsib|duties|degree|discipline|major|field|gpa", re.I)
_DATE_PART_RX = re.compile(r"\bstart|\bend\b|\bfrom\b|^to\b|until|month|year|\bdates?\b", re.I)


def _history_rows(fields: list[Field]) -> dict[int, tuple[str, int]]:
    """Which fields belong to a row of a work history or an education section, so that a "Start date" beside an employer is
    not read as the day the applicant could start. A lone "Company" box is no row: a row has dates."""
    out, count, cur = {}, {"job": 0, "school": 0}, None

    def close():
        if cur and any(_DATE_PART_RX.search(f.label) for f in cur[1]):
            for f in cur[1]:
                out[id(f)] = (cur[0], count[cur[0]])
            count[cur[0]] += 1
    for f in fields:
        label = (f.label or "").strip()
        kind = "job" if _JOB_HEAD_RX.match(label) else "school" if _SCHOOL_HEAD_RX.match(label) else ""
        if kind:
            close()
            cur = (kind, [f])
        elif cur and len(label) <= 45 and not label.endswith("?") and _ROW_PART_RX.search(label):
            cur[1].append(f)
        else:
            close()
            cur = None
    close()
    return out


_IF_YES_RX = re.compile(r"\s*if (yes|so)\b|\s*if (you |you've |you have )?(answered |selected |chose |checked |indicated |responded )(with )?.?yes\b|\s*if .yes\b", re.I)
_IF_NO_RX = re.compile(r"\s*if (no|not)\b|\s*if (you |you've |you have )?(answered |selected |chose |checked |indicated |responded )(with )?.?no\b|\s*if .no\b", re.I)


def _follow_up(ctx: Context, f: Field, done: list[tuple[Field, Answer]]) -> Answer | None:
    """A field that only makes sense after the one before it: "please specify" after "how did you hear", and "If yes, ..."
    after a No. None = an ordinary question."""
    label = " ".join((f.label or "").split())
    if not done or is_protected(label):
        return None
    if _HEARD_RX.search(done[-1][0].label or "") and not re.match(r"\s*if\b", done[-1][0].label, re.I) and _SPECIFY_RX.search(label) and not f.options:
        return _heard_more(ctx, f)
    yes, no = _IF_YES_RX.match(label), _IF_NO_RX.match(label)
    if not (yes or no):
        return None
    said = next((a.value for g, a in reversed(done) if not re.match(r"\s*if\b", g.label or "", re.I)), None)
    said = polarity(said) if isinstance(said, str) else None
    if said != ("no" if yes else "yes"):
        return None
    if not f.required:
        return Answer(None, "skip", "does not apply")
    if f.options:
        o = next((x for x in f.options if re.search(r"^n/?a\b|not applicable|does not apply|^none$", x, re.I)), None)
        return Answer(o, "rule", "does not apply") if o else None
    return Answer("N/A", "rule", "does not apply") if f.kind in ("text", "textarea") else None


def plan(fields: list[Field], ctx: Context) -> list[tuple[Field, Answer]]:
    """An answer for every field, in the form's order."""
    labels = [" ".join((f.label or "").split()) for f in fields]
    city = any(re.fullmatch(r"(city|town)\s*[*:]?", x, re.I) for x in labels)
    country = any(re.fullmatch(r"country\s*[*:]?", x, re.I) and not any("+1" in o for o in f.options or []) for f, x in zip(fields, labels))
    ctx.address_block = (city and country) or any(re.search(r"street|address line|^address$|mailing address|home address|postal|\bzip\b", x, re.I)
                                                  and len(x) <= 160 for x in labels)
    ctx.block = _history_rows(fields)
    out: list[tuple[Field, Answer]] = []
    for f, label in zip(fields, labels):
        a = _follow_up(ctx, f, out) or answer(f, ctx)
        if _HEARD_RX.search(label) and not re.match(r"\s*if\b", label, re.I):
            ctx.heard = str(a.value or "")
        out.append((f, a))
    return out
