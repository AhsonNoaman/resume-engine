#!/usr/bin/env python3
"""Build one tailored, one-page resume in Jake's Resume LaTeX from bank.yaml.

    python engine/build.py --company Stripe --title "Strategy & Operations Intern" \
        --location "San Francisco, CA" --family strategy_ops [--jd jd.txt] [--out out]

Steps: pick and order bullets for the role, render the template, compile with
pdflatex, fit to exactly one page, then check the PDF the way an ATS reads it.
Nothing is written that is not in bank.yaml.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import unicodedata
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import os
import yaml
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "engine"

STOP = set("""a an and are as at be been by for from has have in into is it its of on or that the their this to was
were will with you your our we they them not but can all any more most other than then over under per via about
across after also both each who what when where which while work working role team teams including experience
ability strong skills years year new help using use used etc such well within must should able looking join
company business intern internship summer program candidates candidate student students degree currently""".split())

TAG_WORDS = {
    "sql": r"\bsql\b|\bquer(y|ies)\b|\bdatabricks\b|\bsnowflake\b",
    "analytics": r"\banaly(tics|sis|ze|tical)\b|\bdata[- ]driven\b|\binsights?\b",
    "dashboards": r"\bdashboards?\b|\btableau\b|\blooker\b|\breporting\b",
    "sizing": r"\bmarket siz\w+|\bopportunit(y|ies)\b|\bsizing\b|\btam\b",
    "strategy": r"\bstrateg(y|ic)\b|\brecommendations?\b",
    "ops": r"\boperations?\b|\boperational\b|\bprocess(es)?\b|\bworkflows?\b",
    "program": r"\bprogram manage\w+|\bproject manage\w+|\bmilestones?\b|\btimelines?\b|\bcross[- ]functional\b",
    "launch": r"\blaunch\w*\b|\bship\w*\b|\brollout\b",
    "product": r"\bproduct\b|\bfeatures?\b|\busers?\b|\bcustomers?\b",
    "prd": r"\bprds?\b|\brequirements\b|\bspecs?\b|\buser stor(y|ies)\b",
    "roadmap": r"\broadmaps?\b|\bprioriti[sz]\w+",
    "design": r"\bdesign\w*\b|\bfigma\b|\bux\b|\bprototyp\w+",
    "research": r"\bresearch\b|\binterviews?\b|\bdiscovery\b",
    "metrics": r"\bmetrics?\b|\bkpis?\b|\bokrs?\b|\bsuccess criteria\b",
    "experiment": r"\bexperiment\w*\b|\ba/b\b|\btest(s|ing)?\b|\bhypothes\w+",
    "growth": r"\bgrowth\b|\bacquisition\b|\bretention\b|\bfunnel\b|\bactivation\b",
    "gtm": r"\bgo[- ]to[- ]market\b|\bgtm\b|\bmarketing\b|\bcampaigns?\b",
    "sales_ops": r"\bsales\b|\bpipeline\b|\brevenue operations\b|\bcrm\b|\bsalesforce\b",
    "ai": r"\bai\b|\bllms?\b|\bgenerative\b|\bagents?\b|\bmachine learning\b|\bautomation\b",
    "automation": r"\bautomat\w+\b|\bpython\b|\bscripts?\b|\btooling\b",
    "risk": r"\brisk\b|\bcredit\b|\blosses\b|\bcollections?\b|\bunderwriting\b",
    "fraud": r"\bfraud\w*\b|\babuse\b|\btrust (&|and) safety\b|\bchargebacks?\b",
    "compliance": r"\bcompliance\b|\bregulat\w+\b|\blegal\b|\bpolicy\b|\bpolicies\b",
    "finance": r"\bfinanc\w+\b|\bp&l\b|\bbudget\w*\b|\bforecast\w*\b|\baccounting\b|\bfp&a\b",
    "modeling": r"\bmodel(s|ing|ling)?\b|\bdcf\b|\bvaluation\b",
    "investing": r"\binvest\w+\b|\bventure\b|\bportfolio\b|\bdiligence\b|\bthesis\b",
    "markets": r"\btrading\b|\bmarkets?\b|\bexchange\b|\bbrokerage\b|\bsettlement\b|\bclearing\b",
    "crypto": r"\bcrypto\w*\b|\bblockchain\b|\bonchain\b|\bstablecoins?\b|\bdefi\b|\bweb3\b",
    "consulting": r"\bconsult\w+\b|\bclients?\b|\bcase\b|\bframeworks?\b",
    "marketplace": r"\bmarketplace\b|\bsupply\b|\bdemand\b|\bdrivers?\b|\bcouriers?\b|\briders?\b|\bmobility\b|\bdelivery\b",
    "stakeholder": r"\bstakeholders?\b|\bleadership\b|\bexecutives?\b|\bpartner(s|ing)?\b|\balign\w*\b",
}

# The upcoming 1Password term is a finance job. It prints where it reads as a step toward the posting and stays off
# where it reads as moving away from it (a product, design, sales or growth job: Gemini PM, then finance, looks like
# leaving the field). A finance word in the title wins, so "Product Manager, Payments" keeps it.
FINANCE_TITLE = re.compile(r"\b(financ\w*|fin\s?ops|accounting|accountants?|fp&a|treasury|controllers?|billing|payments?|"
                           r"payroll|procure\w*|spend|tax|audit\w*|invest(ing|ments?|ors?)?|banking|credit|lending|"
                           r"underwrit\w*|rev\s?ops|revenue operations|deal desk|pricing|trading|traders?|markets|"
                           r"securities|equit(y|ies)|fixed income|commodit(y|ies)|derivatives|asset management|"
                           r"wealth management|capital|product control|valuation|m&a|corporate development)\b", re.I)
AWAY_TITLE = re.compile(r"\b(product|design(ers?|ing)?|ux|ui|user research|gtm|go[- ]to[- ]market|sales|growth|marketing|"
                        r"partners?|partnerships?|business development|biz\s?dev|account (executives?|manage\w*)|"
                        r"customer success|community|brand|communications|content|creative)\b", re.I)


# ------------------------------------------------------------------ helpers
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


def load_bank(path: Path | None = None) -> dict:
    """bank.yaml with its ${NAME} values read from the environment. A missing one stops the build loudly: a resume is
    never made without your phone or e-mail."""
    missing: list = []
    out = from_env(yaml.safe_load((path or ROOT / "bank.yaml").read_text()), missing)
    if missing:
        raise RuntimeError(f"bank.yaml needs {', '.join(sorted(set(missing)))}: add them as repository secrets "
                           "(Settings, Secrets and variables, Actions), or to .env on your Mac")
    return out


def tex(s: str) -> str:
    """Escape plain text for LaTeX (the default OT1 fonts Jake's template uses)."""
    s = str(s)
    out = []
    for ch in s:
        out.append({"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
                    "{": r"\{", "}": r"\}", "~": "about ", "^": r"\textasciicircum{}", "<": r"$<$", ">": r"$>$",
                    "|": r"$|$", "’": "'", "‘": "'", "“": "``", "”": "''"}.get(ch, ch))
    s = re.sub(r'"([^"]*)"', r"``\1''", "".join(out))
    return re.sub(r"-(?=-)", "-{}", s)   # "--" would print as an en dash: never let TeX form one


def norm_co(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\b(inc|llc|ltd|corp|co|technologies|labs|group)\b\.?", "", (s or "").lower()))


def numbers(text: str) -> set:
    """Every number-like token in a text, normalised: $165M, 15+, 60%, 8, 2026."""
    return {re.sub(r"[\s,]", "", m.group(0)).lower().rstrip(".")
            for m in re.finditer(r"\$?\d[\d,]*(?:\.\d+)?\s?(?:%|[kmb]\b|x\b)?\+?", text, re.I)}


def bank_text(bank: dict) -> str:
    return json.dumps(bank, ensure_ascii=False)


def fact_check(text: str, bank: dict, allowed: set | None = None) -> list[str]:
    """Problems with a piece of resume text: numbers the allowed set (the whole bank by default, one role's
    facts for a rewrite) does not contain, with their units ($165M is not 165 and not $165B), retired figures,
    banned words however they are spelt, dashes. An empty list means the text is clean."""
    problems = []
    ok = set(allowed) if allowed is not None else numbers(bank_text(bank))
    ok |= {"2027", "2028"}
    bare = {n.rstrip("+") for n in ok if n.endswith("+")}   # "15" may stand for "15+"; nothing else bends
    for n in numbers(text):
        if n in ok or (re.fullmatch(r"\d[\d.]*", n) and n in bare):
            continue
        problems.append(f"number not in bank.yaml: {n}")
    low = re.sub(r"[-_\s]+", " ", text.lower())
    for b in bank["rules"].get("retired_numbers", []):
        if re.sub(r"[-_\s]+", " ", str(b).lower()) in low:
            problems.append(f"retired figure: {b!r}")
    for b in bank["rules"]["banned"]:
        if re.sub(r"[-_\s]+", " ", b.lower()) in low:
            problems.append(f"banned: {b!r}")
    if "--" in text:
        problems.append("double hyphen")
    if re.search(r"[^\x00-\x7f]", text):
        problems.append("non-ASCII character")
    return problems


def home_city(bank: dict, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    for h in bank["home"]:
        if "until" not in h or today <= dt.date.fromisoformat(h["until"]):
            return h["city"]
    return bank["home"][-1]["city"]


CITY = {"NYC": "New York, NY", "SF": "San Francisco, CA", "LA": "Los Angeles, CA", "DC": "Washington, DC",
        "SEA": "Seattle, WA", "CHI": "Chicago, IL", "BOS": "Boston, MA", "ATL": "Atlanta, GA",
        "New York City": "New York, NY", "New York": "New York, NY", "San Francisco": "San Francisco, CA",
        "Seattle": "Seattle, WA", "Chicago": "Chicago, IL", "Boston": "Boston, MA", "Austin": "Austin, TX",
        "Toronto": "Toronto, ON", "Vancouver": "Vancouver, BC", "San Jose": "San Jose, CA", "Miami": "Miami, FL",
        "Los Angeles": "Los Angeles, CA", "Palo Alto": "Palo Alto, CA", "Mountain View": "Mountain View, CA",
        "Denver": "Denver, CO", "Atlanta": "Atlanta, GA", "Washington": "Washington, DC", "Montreal": "Montreal, QC",
        "South San Francisco": "South San Francisco, CA", "Santa Clara": "Santa Clara, CA", "Sunnyvale": "Sunnyvale, CA",
        "Menlo Park": "Menlo Park, CA", "Foster City": "Foster City, CA", "Salt Lake City": "Salt Lake City, UT",
        "Dallas": "Dallas, TX", "Houston": "Houston, TX", "Philadelphia": "Philadelphia, PA", "Waterloo": "Waterloo, ON",
        "Ottawa": "Ottawa, ON", "Calgary": "Calgary, AB", "San Diego": "San Diego, CA", "Costa Mesa": "Costa Mesa, CA"}
REGIONS = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH "
              "OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC ON BC QC AB MB SK NS NB".split())
STATE_NAMES = {"california": "CA", "new york": "NY", "texas": "TX", "washington": "WA", "illinois": "IL",
               "massachusetts": "MA", "florida": "FL", "georgia": "GA", "colorado": "CO", "virginia": "VA",
               "north carolina": "NC", "pennsylvania": "PA", "new jersey": "NJ", "utah": "UT", "arizona": "AZ",
               "ohio": "OH", "michigan": "MI", "tennessee": "TN", "oregon": "OR", "minnesota": "MN", "ontario": "ON",
               "british columbia": "BC", "quebec": "QC", "alberta": "AB", "district of columbia": "DC"}


AREA = {"san francisco bay area": "San Francisco, CA", "bay area": "San Francisco, CA", "sf bay area": "San Francisco, CA",
        "greater toronto area": "Toronto, ON", "gta": "Toronto, ON", "greater vancouver": "Vancouver, BC",
        "nyc metro": "New York, NY", "new york metro": "New York, NY", "greater seattle area": "Seattle, WA",
        "greater boston": "Boston, MA", "dc metro": "Washington, DC", "washington dc": "Washington, DC"}


def _city_from_segment(seg: str) -> str:
    """One location segment ("US-CA-San Francisco", "Canada - Toronto", "Montréal, Quebec, Canada") to "City, ST", or ''."""
    seg = unicodedata.normalize("NFKD", seg).encode("ascii", "ignore").decode()
    seg = re.sub(r"\(.*?\)", "", seg)
    seg = re.sub(r"\b(hybrid|remote|onsite|on-site|in-office|in office|hq|headquarters?|flexible|office)\b[\s:,-]*", "", seg, flags=re.I)
    seg = re.sub(r"^(usa?|united states( of america)?|can|canada|north america)\s*[-,:]\s*", "", seg.strip(" ,-"), flags=re.I)
    seg = re.sub(r",?\s*(united states( of america)?|usa|us|canada|can)\s*$", "", seg.strip(" ,-"), flags=re.I).strip(" ,-")
    if not seg:
        return ""
    if seg.lower() in AREA:
        return AREA[seg.lower()]
    city_st = re.compile(r"^([A-Za-z .']{2,30})\s*[-,]\s*([A-Z]{2})$")         # "San Jose, CA", "New York, NY", "Toronto - ON"
    m = city_st.match(seg)
    if m and m.group(2) in REGIONS:
        return f"{m.group(1).strip()}, {m.group(2)}"
    for name, ab in STATE_NAMES.items():                                       # "Costa Mesa, California" -> "Costa Mesa, CA"
        seg = re.sub(rf"([,-]\s*){name}\s*$", rf"\1{ab}", seg, flags=re.I)
    m = city_st.match(seg)
    if m and m.group(2) in REGIONS:
        return f"{m.group(1).strip()}, {m.group(2)}"
    for name, ab in STATE_NAMES.items():                                       # "California - San Francisco" -> "CA-San Francisco"
        seg = re.sub(rf"^{name}\s*[-,]\s*(?=[A-Za-z .']+$)", f"{ab}-", seg, flags=re.I)   # one city after the state
    m = re.match(r"^([A-Z]{2})\s*[-,]\s*([A-Za-z .']{2,30})$", seg)           # "CA-San Francisco", "CA, Santa Clara"
    if m and m.group(1) in REGIONS:
        return f"{m.group(2).strip()}, {m.group(1)}"
    for part in [x.strip() for x in re.split(r"\s+-\s+|,", seg) if x.strip()]:   # "New York, Seattle, ..." -> the first known city
        if part in CITY:
            return CITY[part]
    return ""


def header_city(bank: dict, location: str, title: str = "") -> str:
    """The posting's city for the header ("San Jose, CA"); the home city when the
    posting names no US or Canadian city."""
    if bank["rules"].get("location") != "posting_city":
        return home_city(bank)
    for seg in re.split(r"\s*(?:\||;|/|\bor\b)\s*", (location or "").strip()):
        city = _city_from_segment(seg)
        if city:
            return city
    m = re.search(r"\b([A-Z][A-Za-z .'-]{2,25}),\s*([A-Z]{2})\b", title or "")
    if m and m.group(2) in REGIONS:
        return f"{m.group(1).split(' - ')[-1].strip()}, {m.group(2)}"
    return home_city(bank)


def company_matches(name: str, company: str) -> bool:
    """True when a company name from the rules is the posting's company: the same name, or
    the same words in a row ("Epic Games" within "Epic Games, Inc."), never a substring
    ("Meta" is not "Metabase", "Bain" is not "Bainbridge")."""
    if norm_co(name) == norm_co(company):
        return True
    nw, cw = _co_words(name), _co_words(company)
    return bool(nw) and len(nw) <= len(cw) and any(cw[i:i + len(nw)] == nw for i in range(len(cw) - len(nw) + 1))


def _co_words(s: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).split()


def graduation(bank: dict, company: str) -> str:
    g = bank["rules"]["graduation"]
    for date, names in g.get("by_company", {}).items():
        if any(company_matches(n, company) for n in names):
            return date
    return g["default"]


# ---------------------------------------------------------------- selection
def upcoming_choice(bank: dict, family: str, title: str = "", company: str = "") -> dict:
    """Whether the upcoming role (1Password, a finance term) prints on this resume, and why.

    rules.upcoming_role: "helps" (the default) prints it only where it reads as a step toward the job: always when
    applying to that company itself or for a finance or markets title, never for a product, design, sales or growth
    title, otherwise as the family's preset says (`upcoming: false` on product, product_marketing and partnerships).
    "always" and "never" do what they say."""
    rules = bank["rules"]
    mode = str(rules.get("upcoming_role", "helps")).lower()
    if rules.get("include_upcoming_role") is False or mode in ("never", "false", "no", "off"):
        return {"show": False, "why": "off: upcoming_role is never"}
    if mode in ("always", "true", "yes", "on"):
        return {"show": True, "why": "on: upcoming_role is always"}
    for r in bank["roles"]:
        if r.get("upcoming") and company and company_matches(r["company"], company):
            return {"show": True, "why": f"on: the application is to {r['company']} itself"}
    if FINANCE_TITLE.search(title or ""):
        return {"show": True, "why": "on: a finance title, so the finance term reads as a step toward it"}
    m = AWAY_TITLE.search(title or "")
    if m:
        word = m.group(0).upper() if len(m.group(0)) <= 3 else m.group(0).lower()   # GTM, UX; product, sales
        a = "an" if word[0] in "aeiou" else "a"
        return {"show": False, "why": f"off: {a} {word} title, where a move to finance reads as moving away"}
    preset = bank["presets"].get(family) or bank["presets"]["strategy_ops"]
    if preset.get("upcoming", True) is False:
        return {"show": False, "why": f"off: {family} roles, where a move to finance reads as moving away"}
    return {"show": True, "why": f"on: {family} roles, where the finance term reads as adjacent"}


def jd_terms(jd: str) -> dict:
    tf: dict[str, int] = {}
    for w in re.findall(r"[a-z][a-z&/+-]{3,}", (jd or "").lower()):
        if w not in STOP:
            tf[w] = tf.get(w, 0) + 1
    return tf


def select(bank: dict, family: str, jd: str = "", company: str = "", title: str = "") -> dict:
    """Score every bullet for this role and return an ordered plan."""
    preset = bank["presets"].get(family) or bank["presets"]["strategy_ops"]
    weights = dict(preset["tags"])
    low = (jd or "").lower()
    for tag, pat in TAG_WORDS.items():
        hits = len(re.findall(pat, low))
        if hits:
            weights[tag] = min(4, weights.get(tag, 0) + (2 if hits >= 4 else 1))
    tf = jd_terms(jd)
    discreet = any(company_matches(x, company) for x in bank.get("discreet_companies", []))   # "RBC Capital Markets" is RBC

    def score(b):
        tagw = sorted((weights.get(t, 0) for t in b["tags"]), reverse=True)[:3]
        words = {w for w in re.findall(r"[a-z][a-z&/+-]{3,}", b["text"].lower()) if w not in STOP}
        overlap = sum(min(tf.get(w, 0), 2) for w in words)
        return round(b["w"] + 0.6 * sum(tagw) + min(2.0, 0.2 * overlap), 2)

    plan = {"family": family, "roles": {}, "extra": list(preset.get("extra", [])), "skills": list(preset["skills"]),
            "coursework": preset.get("coursework", "default"), "discreet": discreet, "weights": weights,
            "upcoming": upcoming_choice(bank, family, title, company),
            # a preset may print projects (deployment roles: the things he built and shipped), best fit first
            "projects": preset.get("projects"),
            "projects_order": sorted(bank.get("projects") or [], key=lambda p: -sum(sorted(
                (weights.get(t, 0) for t in p.get("tags", [])), reverse=True)[:3]))}
    for r in bank["roles"]:
        ranked = sorted(r["bullets"], key=score, reverse=True)
        plan["roles"][r["id"]] = [{"id": b["id"], "score": score(b), "short": b.get("short"),
                                   "text": b.get("discreet", b["text"]) if discreet else b["text"]} for b in ranked]
    # skills lines the posting clearly asks about
    for line, pat in (("Risk", r"\bfraud|\brisk\b|\bcollections?\b"), ("Finance", r"\bfinanc|\bfp&a\b|\bmodel(l)?ing\b"),
                      ("Markets", r"\bcrypto|\btrading\b|\bprediction markets?\b|\bonchain\b"),
                      ("Go-to-Market", r"\bgo[- ]to[- ]market\b|\bgtm\b|\bsales operations\b"),
                      ("Product", r"\bproduct manage|\bprds?\b|\broadmap")):
        if line not in plan["skills"] and re.search(pat, low) and len(re.findall(pat, low)) >= 3:
            plan["skills"].insert(1, line)
    plan["skills"] = plan["skills"][:4]
    return plan


def layout(bank: dict, plan: dict, counts: dict, job: dict) -> dict:
    """Turn a plan and per-role bullet counts into the template context."""
    roles = {r["id"]: r for r in bank["roles"]}
    dash = bank["rules"].get("date_dash", "-")
    entries = {"experience": [], "leadership": []}
    for r in bank["roles"]:
        n = counts.get(r["id"], 0)
        if n <= 0:
            continue
        entries[r["section"]].append({
            "a": tex(r["company"]), "b": tex(r["location"]), "c": tex(r["title"]),
            "d": tex(f"{r['start']} {dash} {r['end']}"),
            "bullets": [tex(b["text"]) for b in plan["roles"][r["id"]][:n]], "id": r["id"],
        })
    edu = bank["education"]
    degree = bank["rules"]["degree"]["default"]
    if any(company_matches(x, job.get("company", "")) for x in bank["rules"]["degree"].get("no_minor", [])):
        degree = degree.split(",")[0]
    course = edu["coursework"].get(plan["coursework"], edu["coursework"]["default"])
    awards = edu["awards"][: counts.get("_awards", 2)]
    edu_line = f"Coursework: {', '.join(course)}. " + "; ".join(awards) + "."
    sections = [{"title": "Experience", "kind": "entries", "entries": entries["experience"]}]
    if counts.get("_projects"):
        sections.append({"title": "Projects", "kind": "projects", "entries": [
            {"a": tex(p["name"]), "d": tex(p["when"]), "bullets": [tex(p["text"])]}
            for p in (plan.get("projects_order") or bank["projects"])[: counts["_projects"]]]})
    if entries["leadership"]:
        sections.append({"title": "Leadership", "kind": "entries", "entries": entries["leadership"]})
    sections.append({"title": "Education", "kind": "entries", "entries": [{
        "a": tex(edu["school"]), "b": tex(edu["location"]), "c": tex(degree),
        "d": tex(f"Expected {job['graduation']}"), "bullets": [tex(edu_line)]}]})
    sections.append({"title": "Skills", "kind": "skills",
                     "lines": [(tex(k), tex(bank["skills"][k])) for k in plan["skills"][: counts.get("_skills", 4)]]})
    p = bank["person"]
    site = p.get("site") if bank["rules"].get("site_in_header") else ""
    return {"name": tex(p["name"]), "city": tex(job["city"]), "phone": tex(p["phone"]), "email": tex(p["email"]),
            "email_raw": p["email"], "linkedin": tex(p["linkedin"]), "linkedin_raw": p["linkedin"],
            "site": tex(site or ""), "site_raw": site or "",
            "sections": sections,
            "target": tex(f"{job.get('company', '')}, {job.get('title', '')}, {job['city']}")}


# ------------------------------------------------------------------ compile
_env = Environment(loader=FileSystemLoader(str(ENGINE)), block_start_string="((*", block_end_string="*))",
                   variable_start_string="(((", variable_end_string=")))", comment_start_string="((#",
                   comment_end_string="#))", trim_blocks=True, lstrip_blocks=True, autoescape=False)


def render(ctx: dict) -> str:
    return _env.get_template("template.tex.j2").render(**ctx)


def compile_tex(source: str, workdir: Path) -> dict:
    """Run pdflatex, as Overleaf does. Returns pages and how full the page is."""
    (workdir / "resume.tex").write_text(source)
    if not shutil.which("pdflatex"):
        raise RuntimeError("pdflatex not found. Install TeX Live (see README).")
    cmd = ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "resume.tex"]
    r = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=180)
    log = (workdir / "resume.log").read_text(errors="replace") if (workdir / "resume.log").exists() else r.stdout
    if r.returncode != 0 or not (workdir / "resume.pdf").exists():
        tail = "\n".join(l for l in log.splitlines() if l.startswith("!") or "Error" in l)[-800:]
        raise RuntimeError(f"LaTeX failed:\n{tail or log[-800:]}")
    m = re.search(r"RESUMEFILL:([\d.]+)pt:([\d.]+)pt", log)
    pages = int(re.search(r"\((\d+) pages?", log).group(1)) if re.search(r"\((\d+) pages?", log) else 1
    return {"pages": pages, "fill": (float(m.group(1)) / float(m.group(2))) if m else 0.0,
            "overfull": len(re.findall(r"Overfull \\hbox", log))}


def orphans(workdir: Path) -> list[int]:
    """Indexes (in page order) of bullets whose last line is a short stub."""
    txt = subprocess.run(["pdftotext", "-layout", str(workdir / "resume.pdf"), "-"], capture_output=True, text=True).stdout
    lines = [l.rstrip() for l in txt.splitlines() if l.strip()]
    width = max((len(l) for l in lines), default=100)
    out, idx, i = [], -1, 0
    while i < len(lines):
        if lines[i].lstrip().startswith("\u2022"):
            idx += 1
            j, indent = i, len(lines[i]) - len(lines[i].lstrip())
            while j + 1 < len(lines) and not lines[j + 1].lstrip().startswith("\u2022") and \
                    len(lines[j + 1]) - len(lines[j + 1].lstrip()) > indent:
                j += 1
            if j > i and len(lines[j].strip()) < 0.36 * width:
                out.append(idx)
            i = j
        i += 1
    return out


def tighten(bank: dict, plan: dict, counts: dict, workdir: Path) -> bool:
    """Swap any bullet that ends in a stub line for its shorter wording."""
    order = [(r["id"], k) for r in bank["roles"] for k in range(counts.get(r["id"], 0))]
    changed = False
    for i in orphans(workdir):
        if i < len(order):
            b = plan["roles"][order[i][0]][order[i][1]]
            if b.get("short") and b["text"] != b["short"]:
                b["text"], changed = b["short"], True
    return changed


def start_counts(bank: dict, plan: dict) -> dict:
    """Bullets per role before fitting: the upcoming role only where the plan says it helps."""
    extra = [x for x in plan["extra"] if x in plan["roles"]]
    counts = {"gemini": 5, "uber": 5, "fund": 1, "_skills": 4, "_awards": 2,
              "_projects": plan["projects"] if plan.get("projects") is not None else (3 if bank["rules"].get("include_projects") else 0)}
    if (plan.get("upcoming") or upcoming_choice(bank, plan.get("family", ""))).get("show"):
        for r in bank["roles"]:
            if r.get("upcoming"):
                counts[r["id"]] = 1
    for i, rid in enumerate(extra[:2]):
        counts[rid] = 2 if i == 0 and len(plan["roles"][rid]) > 1 else 1
    return counts


def fit(bank: dict, plan: dict, job: dict, workdir: Path, target_fill: float = 0.985) -> tuple[dict, dict, str]:
    """Find the fullest set of bullets that still fits on exactly one page."""
    extra = [x for x in plan["extra"] if x in plan["roles"]]
    counts = start_counts(bank, plan)

    def attempt(c):
        src = render(layout(bank, plan, c, job))
        return compile_tex(src, workdir), src

    # "Fits" means one page at natural spacing, not one page with the gaps squeezed.
    over = lambda i: i["pages"] > 1 or i["fill"] > 1.0  # noqa: E731

    info, src = attempt(counts)
    for _ in range(3):  # shorter wording first: it frees whole lines without losing a point
        if not tighten(bank, plan, counts, workdir):
            break
        info, src = attempt(counts)
    # too long: take away the least valuable line until it fits
    drop_order = ([(e, 1) for e in reversed(extra[:2])] + [("gemini", 4), ("uber", 4)] +
                  [(e, 0) for e in reversed(extra[:2])] + [("_skills", 3), ("gemini", 3), ("uber", 3), ("fund", 0)])
    guard = 0
    while over(info) and guard < 30:
        guard += 1
        for rid, floor in drop_order:
            if counts.get(rid, 0) > floor:
                # between Gemini and Uber, drop whichever next bullet scores lower
                if rid in ("gemini", "uber"):
                    other = "uber" if rid == "gemini" else "gemini"
                    if counts.get(other, 0) > floor and \
                            plan["roles"][other][counts[other] - 1]["score"] < plan["roles"][rid][counts[rid] - 1]["score"]:
                        rid = other
                counts[rid] -= 1
                break
        else:
            raise RuntimeError("Cannot fit one page even at the minimum content.")
        info, src = attempt(counts)
    # room left: add the best remaining line while it still fits
    tried = set()
    while info["fill"] < target_fill:
        options = []
        for rid, cap in (("gemini", 7), ("uber", 7)):
            n = counts.get(rid, 0)
            if n < min(cap, len(plan["roles"][rid])) and (rid, n) not in tried:
                options.append((plan["roles"][rid][n]["score"], rid))
        for rid in extra[:3]:
            n = counts.get(rid, 0)
            if n < min(2, len(plan["roles"][rid])) and (rid, n) not in tried:
                options.append((plan["roles"][rid][n]["score"] - (1.5 if n == 0 else 0.5), rid))
        if counts["_awards"] < len(bank["education"]["awards"]) and ("_awards", counts["_awards"]) not in tried:
            options.append((0.5, "_awards"))
        if not options:
            break
        _, rid = max(options)
        trial = dict(counts)
        trial[rid] = trial.get(rid, 0) + 1
        tried.add((rid, counts.get(rid, 0)))
        t_info, t_src = attempt(trial)
        if not over(t_info) and tighten(bank, plan, trial, workdir):
            t_info, t_src = attempt(trial)
        if over(t_info):  # try the new line in its shorter wording before giving up on it
            nb = plan["roles"][rid][trial[rid] - 1] if rid in plan["roles"] else None
            if nb and nb.get("short") and nb["text"] != nb["short"]:
                keep = nb["text"]
                nb["text"] = nb["short"]
                t_info, t_src = attempt(trial)
                if over(t_info):
                    nb["text"] = keep
        if not over(t_info):
            counts, info, src = trial, t_info, t_src
    info, src = attempt(counts)  # the last trial may have left a longer PDF on disk
    info["counts"] = {k: v for k, v in counts.items() if v}
    return info, counts, src


# ---------------------------------------------------------------- ATS check
def ats_check(pdf: Path, ctx_bullets: list[str], bank: dict, headers: list[str]) -> dict:
    """Read the PDF back the way a parser does and look for anything that breaks."""
    out = {"ok": True, "problems": []}

    def bad(msg):
        out["ok"] = False
        out["problems"].append(msg)

    txt = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
    try:
        from pypdf import PdfReader
        txt2 = "\n".join((pg.extract_text() or "") for pg in PdfReader(str(pdf)).pages)
        out["pages"] = len(PdfReader(str(pdf)).pages)
    except Exception as e:  # noqa: BLE001
        txt2, out["pages"] = "", None
        bad(f"pypdf could not read the file: {e}")
    if out.get("pages") != 1:
        bad(f"page count is {out.get('pages')}, not 1")
    squash = lambda s: re.sub(r"[^a-z0-9$%+&]+", "", s.lower())  # noqa: E731
    for label, t in (("pdftotext", txt), ("pypdf", txt2)):
        if re.search(r"[ﬀ-ﬆ]", t):
            bad(f"{label}: ligature characters in the text layer")
        if re.search(r"[\u2013\u2014\u2212]", t):
            bad(f"{label}: dash characters in the text layer")
        if "�" in t or re.search(r"[-]", t):
            bad(f"{label}: unreadable characters in the text layer")
        s = squash(t)
        p = bank["person"]
        if not s.startswith(squash(p["name"])):
            bad(f"{label}: the name is not the first thing read")
        for need in (p["email"], p["phone"], p["linkedin"]):
            if squash(need) not in s:
                bad(f"{label}: cannot read {need}")
        pos = -1
        for h in headers:
            i = s.find(squash(h), pos + 1)
            if i < 0:
                bad(f"{label}: section heading {h!r} missing or out of order")
            else:
                pos = i
        pos, missing = -1, 0
        for b in ctx_bullets:
            key = squash(" ".join(b.split()[:7]))
            i = s.find(key, max(pos, 0))
            if i < 0:
                missing += 1
            else:
                pos = i
        if missing:
            bad(f"{label}: {missing} bullet(s) not found in reading order")
    fonts = subprocess.run(["pdffonts", str(pdf)], capture_output=True, text=True).stdout.splitlines()[2:]
    if any("Type 3" in f for f in fonts):
        bad("bitmap (Type 3) fonts in the PDF")
    if any(len(f.split()) > 4 and f.split()[-5] != "yes" for f in fonts if f.strip()):
        bad("a font is not embedded")
    out["fonts"] = len(fonts)
    out["words"] = len(txt.split())
    out["text"] = txt
    return out


# --------------------------------------------------------------------- main
def slug(s: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", s or "")).strip("_")[:60]


def build(job: dict, jd: str = "", out_dir: Path | None = None, bank: dict | None = None, plan: dict | None = None) -> dict:
    """job needs company, title, location, family. Returns a report dict."""
    bank = bank or load_bank()
    out_dir = Path(out_dir or ROOT / "out")
    out_dir.mkdir(parents=True, exist_ok=True)
    job = dict(job)
    job["city"] = job.get("city") or header_city(bank, job.get("location", ""), job.get("title", ""))
    job["graduation"] = job.get("graduation") or graduation(bank, job.get("company", ""))
    plan = plan or select(bank, job.get("family", "strategy_ops"), jd, job.get("company", ""), job.get("title", ""))
    hand = job.get("upcoming")   # a hand build may decide for itself (build.py --upcoming yes|no, or JOBS_JSON)
    if isinstance(hand, str):
        hand = {"yes": True, "true": True, "on": True, "no": False, "false": False, "off": False}.get(hand.strip().lower())
    if isinstance(hand, bool):
        plan["upcoming"] = {"show": hand, "why": f"{'on' if hand else 'off'}: set by hand"}
    with tempfile.TemporaryDirectory() as tmp:
        info, counts, src = fit(bank, plan, job, Path(tmp))
        name = f"{slug(bank['person']['name'])}_Resume_{slug(job.get('company', 'Company'))}_{slug(job.get('title', 'Role'))}"
        pdf, texf = out_dir / f"{name}.pdf", out_dir / f"{name}.tex"
        shutil.copy(Path(tmp) / "resume.pdf", pdf)
        texf.write_text(src)
    ctx = layout(bank, plan, counts, job)
    plain = []
    for r in bank["roles"]:
        plain += [b["text"] for b in plan["roles"][r["id"]][: counts.get(r["id"], 0)]]
    headers = [s["title"] for s in ctx["sections"]]
    ats = ats_check(pdf, plain, bank, headers)
    facts = []
    for b in plain:
        facts += fact_check(b, bank)
    report = {
        "pdf": str(pdf), "tex": str(texf), "company": job.get("company"), "title": job.get("title"),
        "city": job["city"], "graduation": job["graduation"], "family": plan["family"],
        "pages": info["pages"], "fill": round(info["fill"], 3), "overfull_lines": info["overfull"],
        "bullets": {k: [b["id"] for b in plan["roles"][k][:v]] for k, v in counts.items() if k in plan["roles"] and v},
        "skills": plan["skills"], "ats_ok": ats["ok"], "ats_problems": ats["problems"],
        "fact_problems": facts, "words": ats["words"], "angle": plan.get("angle", ""),
        "upcoming": (plan.get("upcoming") or {}).get("why", ""),
        "ok": ats["ok"] and not facts and info["pages"] == 1,
    }
    (out_dir / f"{name}.json").write_text(json.dumps(report, indent=1))
    report["text"] = ats["text"]
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--company", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--location", default="")
    ap.add_argument("--family", default="strategy_ops")
    ap.add_argument("--jd", help="path to a text file with the job description")
    ap.add_argument("--graduation", help='override, e.g. "Apr 2028"')
    ap.add_argument("--upcoming", choices=["auto", "yes", "no"], default="auto",
                    help="print the upcoming 1Password term: auto (where it helps, the default), yes or no")
    ap.add_argument("--out", default=str(ROOT / "out"))
    a = ap.parse_args(argv)
    jd = Path(a.jd).read_text() if a.jd else ""
    job = {"company": a.company, "title": a.title, "location": a.location, "family": a.family}
    if a.graduation:
        job["graduation"] = a.graduation
    if a.upcoming != "auto":
        job["upcoming"] = a.upcoming == "yes"
    rep = build(job, jd, Path(a.out))
    rep.pop("text", None)
    print(json.dumps(rep, indent=1))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
