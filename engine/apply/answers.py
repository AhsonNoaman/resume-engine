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

import yaml

from .adapters.base import Field
from .forms import match_option, month_name, norm, parse_month_year, pick_country, strip_prose

ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass
class Answer:
    value: object = None
    source: str = "unknown"
    note: str = ""


def load_answers(path: Path | None = None) -> dict:
    return yaml.safe_load((path or ROOT / "apply" / "answers.yaml").read_text())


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
        self.address_block = False   # set by plan(): the form asks for a street address, so City/State/Zip belong to it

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


def _auth(ctx: Context, f: Field, which: str) -> Answer:
    """Work authorization or sponsorship for the posting's country."""
    label = f.label.lower()
    if re.search(r"\bcanad", label):
        country = "CA"
    elif re.search(r"\b(u\.?s\.?a?\b|united states|america)", label):
        country = "US"
    else:
        country = ctx.country
    if not country:
        return Answer(None, "unknown", "posting country unknown: cannot pick the work-authorization answer")
    key = "canada" if country == "CA" else "us"
    v = ctx.val("work_authorization", key, which)
    return _yesno(ctx, f, v)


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
            o = match_option(want, f.options)
        else:
            o = match_option(f"{month_name(month)} {year}", f.options) or match_option(f"{month_name(month)[:3]} {year}", f.options)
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


def _school(ctx: Context, f: Field) -> Answer:
    school = ctx.val("education", "school")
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
        for opt in f.options:
            nums = [float(x) for x in re.findall(r"\d\.\d+|\d", opt)]
            if len(nums) >= 2 and min(nums) <= g <= max(nums):
                return Answer(opt, "rule")
            if len(nums) == 1 and re.search(r"\+|above|higher|or more|and up", opt.lower()) and g >= nums[0]:
                return Answer(opt, "rule")
        return Answer(None, "unknown", "no GPA range fits")
    v = ctx.val("education", "gpa")   # a required free-text GPA box: the 4.0-scale figure, which is what forms expect
    if v4 and v4 != "SET_ME":
        return Answer(v4, "rule")
    return Answer(v, "rule") if v and v != "SET_ME" else Answer(None, "unknown")


def _work_setting(ctx: Context, f: Field) -> Answer:
    v = ctx.val("location", "work_setting")
    a = _yesno(ctx, f, v)
    if a.value is None and v and v != "SET_ME" and f.options and re.search(r"no preference|any|flexible|open", v, re.I):
        # "Can you be onsite?" / "Are you willing to work hybrid?": open to anything means yes
        o = match_option("Yes", f.options)
        if o and re.search(r"\b(can|able|willing|comfortable|available|require|must)\b", f.label, re.I):
            return Answer(o, "rule")
    return a


def _intern_or_coop(ctx: Context, f: Field) -> Answer:
    """'Intern (3 months) or Co-op (4 months)?': the internship, which is what a summer term is."""
    if f.options:
        o = next((x for x in f.options if re.search(r"intern", x, re.I) and not re.search(r"co-?op", x, re.I)), None) \
            or next((x for x in f.options if re.search(r"intern", x, re.I)), None)
        return Answer(o, "assumed", "assumed: the internship option") if o else Answer(None, "unknown")
    return Answer("Intern", "assumed", "assumed: the internship option")


def _self_rating(ctx: Context, f: Field) -> Answer:
    """A self-rating ('rate your familiarity with AI tools'): one below the top of the scale, never the top."""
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


def _test_score(ctx: Context, f: Field) -> Answer:
    """SAT / ACT / GRE: not taken. 'N/A' where a form insists, nothing where it does not."""
    if f.options:
        for alt in ("N/A", "Not applicable", "Did not take", "None", "Prefer not to say"):
            o = match_option(alt, f.options)
            if o:
                return Answer(o, "rule")
        return Answer(None, "unknown", "no 'not taken' option")
    return Answer("N/A", "rule") if f.required and f.kind in ("text", "textarea") else Answer(None, "skip", "test not taken")


NEGATIVE_RE = re.compile(r"employ|work(ed)? (for|at|with)|relat|famil|friend|conflict|government|official|convict|criminal|sanction|"
                         r"debar|restrict|agreement|compet|interest in|history|charged|disciplin|terminat|fired|dismiss|debt|bankrupt|"
                         r"lawsuit|investigat|revoked|suspend", re.I)
POSITIVE_RE = re.compile(r"\b(able|willing|can|could|available|comfortable|commit|interested|open to|agree|confirm|understand|aware|"
                         r"ok|okay|accept|prepared|ready|flexible)\b", re.I)


def assume_default(label: str, options: list[str]) -> str | None:
    """The answer a person who has never been disqualified by any of these questions gives: No to anything that
    would disqualify, Yes to anything about ability or willingness. Only for a Yes/No choice; never for work status
    or an address (those are protected before this is reached)."""
    yes, no = match_option("Yes", options), match_option("No", options)
    if not (yes and no):
        return None
    if NEGATIVE_RE.search(label):
        return no
    if POSITIVE_RE.search(label):
        return yes
    return None


def _in_address(ctx: Context, f: Field) -> bool:
    """A City / State / Country field that belongs to the street address the form also asks for."""
    return ctx.address_block and (bool(re.match(r"^(city|town|state|province|country|state/province)\b", f.label.strip(), re.I))
                                  or bool(re.search(r"address", f"{f.id} {(f.raw or {}).get('name', '')}", re.I)))


def _location(ctx: Context, f: Field) -> Answer:
    v = ctx.val("location", "address_city") if _in_address(ctx, f) else ctx.city()
    if v == "SET_ME" or not v:
        return Answer(None, "set_me")
    if f.options:
        o = match_option(v, f.options) or match_option(v.split(",")[0], f.options)
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(v, "rule")


def _country_field(ctx: Context, f: Field) -> Answer:
    v = ctx.val("location", "address_country") if _in_address(ctx, f) else ctx.country_name()
    if v == "SET_ME" or not v:
        return Answer(None, "set_me")
    if f.options:
        o = pick_country(v, f.options)
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(v, "rule")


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
                "NB": "New Brunswick"}


def _state(ctx: Context, f: Field) -> Answer:
    city = ctx.val("location", "address_city") if _in_address(ctx, f) else ctx.city()
    if city == "SET_ME" or not city:
        return Answer(None, "set_me")
    if "," not in city:
        return Answer(None, "unknown", "no state in the city")
    ab = city.split(",")[-1].strip().upper()
    name = REGION_NAMES.get(ab, ab)
    if f.options:
        o = match_option(name, f.options) or match_option(ab, f.options)
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(name if len(ab) == 2 and f.kind != "text" else ab, "rule")


def _address(ctx: Context, f: Field) -> Answer:
    if not f.required:
        return Answer(None, "skip", "street address only when required")
    v = ctx.val("location", "street_address")
    return Answer(None, "set_me") if v == "SET_ME" else Answer(v, "rule")


def _postal(ctx: Context, f: Field) -> Answer:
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


def _employed_here(ctx: Context, f: Field) -> Answer:
    table = _g(ctx.a, "standard", "previously_employed_here", default={}) or {}
    co = norm(ctx.row.get("company") or "")
    v = table.get("default", "No")
    for name, ans in table.items():
        if name != "default" and norm(name) and (norm(name) in co or co in norm(name)):
            v = ans
    return _yesno(ctx, f, str(v))


def _start_date(ctx: Context, f: Field) -> Answer:
    if f.options and match_option("Yes", f.options) and match_option("No", f.options):
        return _yesno(ctx, f, "Yes")   # "Are you available to start in May 2027?": yes
    if _is_education_date(f):
        lab = f.label.lower()
        return _edu_start(ctx, f, "year" if re.search(r"year|yyyy", lab) else "month" if re.search(r"month|\bmm\b", lab) else "both")
    v = ctx.val("availability", "start_date")
    if not v or v == "SET_ME":
        return Answer(None, "unknown")
    if f.kind == "date":
        return Answer(v, "rule")
    d = dt.date.fromisoformat(v)
    if f.options:
        o = match_option(f"{month_name(d.month)} {d.year}", f.options) or match_option(month_name(d.month), f.options)
        return Answer(o, "rule") if o else Answer(None, "unknown")
    return Answer(d.strftime("%B %d, %Y") if "mm" not in f.label.lower() else d.strftime("%m/%d/%Y"), "rule")


def _salary(ctx: Context, f: Field) -> Answer:
    if not f.required:
        return Answer(None, "skip", "salary left blank when optional")
    v = ctx.val("standard", "salary_expectation")
    return Answer(v, "rule") if v else Answer(None, "unknown", "salary is required")


def _heard(ctx: Context, f: Field) -> Answer:
    v = ctx.val("standard", "how_did_you_hear")
    if not f.options:
        return Answer(v, "rule") if v else Answer(None, "skip")
    for want in (v, "Company careers page", "Company website", "Careers page", "Career site", "Website", "Job board",
                 "Job posting", "LinkedIn", "Search engine", "Google", "Online", "Internet", "Social media", "Other"):
        o = match_option(want, f.options) if want else None
        if o:
            return Answer(o, "rule")
    o = next((x for x in f.options if re.search(r"other|website|careers|job board|linkedin|online|search", x, re.I)), None)
    if o:
        return Answer(o, "rule")
    return Answer(f.options[-1], "assumed", "assumed: the last option of the list") if f.required else Answer(None, "skip")


def _consent(ctx: Context, f: Field) -> Answer:
    """Yes to the privacy policy, terms and accuracy statements an application needs; no to
    marketing, newsletters and job alerts (skipped when optional, 'No' when a form insists)."""
    if re.search(r"marketing|newsletter|promotional|job alerts|talent (community|network|pool)|future (opportunities|roles)|"
                 r"keep me (informed|updated)|send me|communications? (from|about)|contact me about|text messag|\bsms\b|texting|whatsapp", f.label, re.I):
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
    if "?" in f.label or len(f.label) > 45 or f.kind in ("number", "radio", "select", "combobox", "checkbox", "multiselect", "textarea"):
        return Answer(None, "unknown", "mentions a phone but is not a phone field")   # "...over the phone?" on the live Ramp form
    v = ctx.val("identity", "phone")
    cc = ctx.val("identity", "phone_country_code") or "+1"
    if re.search(r"country code|\+1|international", f.label.lower()) or f.kind == "tel" and re.search(r"intl|e\.?164", f.label.lower()):
        return Answer(f"{cc}{re.sub(r'[^0-9]', '', v)}", "rule")
    return Answer(v, "rule")


def _years(ctx: Context, f: Field) -> Answer:
    v = ctx.val("standard", "years_of_experience")
    if not v or v == "SET_ME":
        return Answer(None, "unknown")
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


RULES: list[tuple[str, object]] = [
    # names
    (r"^(legal )?first name|given name", lambda c, f: _text(c.val("identity", "first_name"))),
    (r"^(legal )?last name|surname|family name", lambda c, f: _text(c.val("identity", "last_name"))),
    (r"preferred (first )?name|chosen (first )?name|nickname|what (should|would you like) (we|us) (to )?call you", lambda c, f: _text(c.val("identity", "preferred_name") or c.val("identity", "first_name"))),
    (r"^(full )?(legal )?name$|^(full )?legal name|^your (full )?name|^name \(|^applicant('s)? (full )?name|^candidate name", lambda c, f: _text(f"{c.val('identity', 'first_name')} {c.val('identity', 'last_name')}")),
    (r"pronoun", lambda c, f: Answer(c.val("identity", "pronouns") or None, "rule" if c.val("identity", "pronouns") else "skip")),
    # contact
    (r"^(work |personal |preferred |primary |contact |your )?e-?mail( address)?\s*(\*|:|\(.*\))?\s*$|^e-?mail\b.{0,20}$", lambda c, f: _text(c.val("identity", "email"))),
    (r"phone|mobile|telephone|cell", _phone),
    (r"linkedin", lambda c, f: _text(c.val("identity", "linkedin"))),
    (r"github", lambda c, f: Answer(c.val("identity", "github") or None, "rule" if c.val("identity", "github") else "skip")),
    (r"twitter|x\.com|instagram|dribbble|behance", lambda c, f: Answer(None, "skip")),
    (r"portfolio|personal (web)?site|website|blog|url|\bother (url|link)", lambda c, f: Answer(c.val("identity", "website") or None, "rule" if c.val("identity", "website") else "skip")),
    # documents
    (r"resume|cv\b|curriculum", lambda c, f: Answer("__RESUME__", "rule")),
    (r"cover letter|additional (information|info|comments?)|anything else|message to the hiring", lambda c, f: Answer(None, "skip" if not f.required else "unknown")),
    # authorization (before education: "sponsorship" must not be read as a school question)
    (r"sponsor", lambda c, f: _auth(c, f, "needs_sponsorship")),
    (r"visa (status|type|support)|immigration|work permit|require .*visa", lambda c, f: _auth(c, f, "needs_sponsorship")),
    (r"authori[sz]ed|legally (able|eligible|permitted)|eligib(le|ility) to work|right to work|work authorization|lawfully", lambda c, f: _auth(c, f, "authorized")),
    (r"citizen|permanent resident|green card|national|u\.?s\.? person|export control", _citizenship),
    (r"security clearance|clearance", lambda c, f: _yesno(c, f, "No")),
    # location and address (street before city, country before location)
    (r"street|address line|^address$|mailing address|home address", _address),
    (r"zip|postal", _postal),
    (r"^country|country of residence|country/region|which country", _country_field),
    (r"(?<!united )\bstates?\b(?! of america)|\bprovince\b|^region\b|state/province", _state),
    (r"where (do|will|would|are) you (plan|intend|expect|want|like|going)\w* (on |to )?(work|be (based|located|working)|live|reside)|"
     r"working from|based out of|work location|^where will you", _location),   # "Where do you plan on working from (for payroll tax purposes)?"
    (r"^city|current (city|location)|where (are you|do you) (currently )?(located|live|based|reside)|your location|^location", _location),
    (r"relocat", lambda c, f: _yesno(c, f, c.val("location", "willing_to_relocate"))),
    (r"remote|hybrid|on-?site|in[- ]office|work (setting|arrangement|preference)|commute|work from", _work_setting),
    # EEO / demographics
    (r"hispanic|latin", lambda c, f: _eeo(c, f, "hispanic_latino")),
    (r"race|ethnic", lambda c, f: _eeo(c, f, "race_ethnicity")),
    (r"gender|sex\b", lambda c, f: _eeo(c, f, "gender")),
    (r"veteran|military|armed forces", lambda c, f: _eeo(c, f, "veteran")),
    (r"disabilit|handicap", lambda c, f: _eeo(c, f, "disability")),
    (r"sexual orientation|transgender|lgbt", lambda c, f: _eeo(c, f, "default")),
    (r"first[- ]generation|socio|household income|neurodiver", lambda c, f: _eeo(c, f, "default")),
    # education (the enrolled question first: it mentions 'degree' and 'university' too)
    (r"currently (a )?(student|enrolled)|enrolled|student status|are you a student|full[- ]time student", lambda c, f: _yesno(c, f, "Yes")),
    (r"school|university|college|institution|alma mater", _school),
    (r"degree (type|level)|highest (level of )?education|education level|level of (education|study)|^degree$|degree", _degree),
    (r"\bmajor\b(?! life)|field of study|discipline|concentration|program of study|area of study", lambda c, f: _text(c.val("education", "major"))),
    (r"minor", lambda c, f: Answer(c.val("education", "minor") or None, "rule" if c.val("education", "minor") else "skip")),
    (r"gpa|grade point|cgpa|average", _gpa),
    (r"(graduat\w*|completion|end|finish)\w*.*\bmonth|month.*\b(graduat|completion)", lambda c, f: _grad_part(c, f, "month")),
    (r"(graduat\w*|completion|end|finish)\w*.*\byear|year.*\b(graduat|completion)|class of", lambda c, f: _grad_part(c, f, "year")),
    (r"graduat|expected (completion|end date)|anticipated|when (do|will) you (expect to )?(graduate|finish|complete)", lambda c, f: _grad_part(c, f, "both")),
    (r"(start|begin|commence)\w* (date|month|year)|^start|available to start|availability|earliest|when (can|could|are) you (start|available)", _start_date),
    (r"year (of study|in school)|academic (year|standing|level)|what year|class (standing|level)|current (year|level)", lambda c, f: _yesno(c, f, c.val("education", "year_of_study"))),
    # standard questions
    (r"how did you (hear|find|learn)|^source|referr?al source|where did you (hear|see|find)|lead source", _heard),
    (r"referr?ed by|referrer|employee referral|who referred", lambda c, f: Answer(c.val("standard", "referred_by") or None, "rule" if c.val("standard", "referred_by") else "skip")),
    (r"previously (worked|been employed|employed)|former (employee|intern|contractor)|ever (been )?(worked|employed) (for|at|with|by)|"
     r"worked (here|at this company)|current or former|employment history|history with|been employed by", _employed_here),
    (r"contractor|contract (worker|employee|position)|consultant (for|to|with)|vendor|temporary (worker|employee)|staffing agency|"
     r"through an agency|intern(ed)? (here|for|with) (us|this company)", lambda c, f: _yesno(c, f, "No")),
    (r"know anyone|friends? or famil|relatives? (who |that )?(work|employ)|related to (an |any |a )?(employee|anyone|someone)|family member|"
     r"conflict of interest|relationship with (an |any )?(employee|director)|spouse|immediate family", lambda c, f: _yesno(c, f, "No")),
    (r"government (official|employee|relations|position)|politically exposed|public official|foreign official|state[- ]owned|fcpa|anti-?bribery|"
     r"elected office|political (party|office)", lambda c, f: _yesno(c, f, "No")),
    (r"convict|criminal|felony|misdemeanou?r|pending charges|offen[cs]e|arrest", lambda c, f: _yesno(c, f, "No")),
    (r"sanction|debarred|restricted part|denied part|excluded part|person of interest|export control list|watch ?list", lambda c, f: _yesno(c, f, "No")),
    (r"currently (work|employed) (for|by|at|with) a competitor|competitor", lambda c, f: _yesno(c, f, "No")),
    (r"essential functions|reasonable accommodation|physical (requirements|demands)|able to perform", lambda c, f: _yesno(c, f, "Yes")),
    (r"reliable (means of )?transportation|own transportation|commute to|able to travel|can you travel|willing to travel", lambda c, f: _yesno(c, f, "Yes")),
    (r"(willing|able|available|comfortable|prepared|commit|can you|could you|are you open)\b.{0,80}\b(work|start|attend|relocate|overtime|weekend|shift|"
     r"onsite|on-site|in[- ]person|full[- ]time|part[- ]time|program|term|hours|schedule|training|travel|location|office|hybrid|duration|dates)",
     lambda c, f: _yesno(c, f, "Yes")),
    (r"(sat|act|gre|gmat|lsat|mcat)\b.{0,30}score|standardized test", _test_score),
    (r"currently employed|employment status|are you (currently )?working", lambda c, f: _yesno(c, f, "Yes") if f.options else Answer(None, "skip")),
    (r"intern(ship)?\b.{0,60}\bor\b.{0,60}co-?op|co-?op\b.{0,60}\bor\b.{0,60}intern", _intern_or_coop),
    (r"rate your|how would you rate|familiarity|proficien|how (comfortable|experienced|confident|skilled)|level of (experience|comfort|expertise)|"
     r"on a scale", _self_rating),
    (r"previously applied|applied (to|with|for) .* before|applied before", lambda c, f: _yesno(c, f, c.val("standard", "previously_applied"))),
    (r"current (employer|company|organi[sz]ation)|^company$|^employer$|most recent (employer|company)", lambda c, f: _text(c.current_company())),
    (r"current (title|role|position|job title)|^title$|^job title|most recent (title|role)", lambda c, f: _text(c.current_title())),
    (r"years? of (relevant |professional |work |related )?experience|how many years|experience level", _years),
    (r"\b18\b|eighteen|legal age|age requirement|of age", lambda c, f: _yesno(c, f, c.val("standard", "over_18"))),
    (r"background check|drug (test|screen)|reference check", lambda c, f: _yesno(c, f, c.val("standard", "background_check_consent"))),
    (r"salary|compensation|pay (rate|expectation)|hourly rate|desired (pay|wage)|expected (pay|wage)", _salary),
    (r"non-?compete|restrictive covenant|bound by any agreement", lambda c, f: _yesno(c, f, "No")),
    (r"privacy|consent|acknowledge|agree|certif|terms|accurate|i confirm|opt[- ]in|data (retention|processing)|gdpr|keep (my|your) (data|information)|"
     r"marketing|newsletter|job alerts|talent (community|network|pool)|text messag|\bsms\b|texting|whatsapp", _consent),
]

_COMPILED = [(re.compile(p, re.I), fn) for p, fn in RULES]
EEO_PATTERNS = [re.compile(p, re.I) for p in (r"hispanic|latin", r"race|ethnic", r"gender|sex\b", r"veteran|military|armed forces",
                                              r"disabilit|handicap", r"sexual orientation|transgender|lgbt", r"first[- ]generation|socio|household income|neurodiver")]

# Questions that only answers.yaml may answer: work status and where he lives. They never go to Claude,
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


def answer(f: Field, ctx: Context) -> Answer:
    """Rule-based answer for one field. Unknown questions return source='unknown'."""
    label = " ".join((f.label or "").split())
    prot = is_protected(label)
    if f.section in ("eeo", "demographic") and not any(p.search(label) for p in EEO_PATTERNS):
        return _eeo(ctx, f, "default")
    for pat, fn in _COMPILED:
        if pat.search(label):
            try:
                a = fn(ctx, f)
            except Exception as e:  # noqa: BLE001
                a = Answer(None, "unknown", f"rule error: {type(e).__name__}: {e}")
            if a.value == "__RESUME__":
                return a
            if _has_set_me(a.value):   # a rule that pasted a SET_ME value (a name, the LinkedIn URL...) stops the application too
                return Answer(None, "set_me")
            if a.source == "unknown" and f.options and a.value is None and not a.note:
                a.note = "rule matched but no option fits"
            if (a.source in ("rule", "row") and f.kind in ("radio", "select", "multiselect") and f.options
                    and isinstance(a.value, str) and not match_option(a.value, f.options)):
                a = Answer(None, "unknown", "the rule's answer fits none of the options")   # let Claude or a person decide
            if prot and a.source not in ("rule", "row", "set_me", "skip"):
                return Answer(None, "protected", a.note or "only you answer this one")
            return a
    return Answer(None, "protected", "only you answer this one") if prot else Answer(None, "unknown")


def plan(fields: list[Field], ctx: Context) -> list[tuple[Field, Answer]]:
    ctx.address_block = any(re.search(r"street|address line|^address$|mailing address|home address", f.label or "", re.I)
                            for f in fields)
    return [(f, answer(f, ctx)) for f in fields]
