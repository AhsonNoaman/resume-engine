#!/usr/bin/env python3
"""Unit tests for the apply engine's logic (no browser, no network).

    python3 tests/test_engine.py          # or: pytest tests/test_engine.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

from engine.apply import answers as A, forms, policy  # noqa: E402
from engine.apply.adapters.base import Field  # noqa: E402

ANS = A.load_answers(ROOT / "apply" / "answers.yaml")


def fld(label, kind="text", options=None, required=True, section="main", id=None):
    return Field(id=id or forms.norm(label)[:30], label=label, kind=kind, required=required,
                 options=list(options or []), section=section)


def row(**kw):
    base = {"key": "gh:1", "company": "Acme", "title": "Strategy Intern", "location": "Toronto, Canada", "country": "CA",
            "city": "Toronto, ON", "graduation": "Dec 2027", "status": "ready", "notes": [], "tier": 0, "url": "https://x"}
    base.update(kw)
    return base


def test_match_option():
    assert forms.match_option("Yes", ["Yes", "No"]) == "Yes"
    assert forms.match_option("No", ["Yes", "No", "Prefer not to say"]) == "No"
    assert forms.match_option("I don't wish to answer", ["Male", "Female", "Decline To Self Identify"]) == "Decline To Self Identify"
    assert forms.match_option("December", ["Jan", "Feb", "Dec"]) in ("Dec",)
    assert forms.match_option("Canada", ["United States", "Canada", "Other"]) == "Canada"
    assert forms.match_option("Toronto", ["Vancouver", "Montreal"]) is None
    assert forms.parse_month_year("Dec 2027") == (12, 2027)
    assert forms.parse_month_year("2027-12") == (12, 2027)
    assert forms.phone_digits("212-555-0147") == "2125550147"


def test_rules_canada_posting():
    ctx = A.Context(ANS, row())
    checks = {
        "First Name": "Ahson", "Last Name": "Noaman", "Email": ANS["identity"]["email"],
        "Are you legally authorized to work in Canada?": "Yes",
        "Will you now or in the future require sponsorship for employment visa status in Canada?": "No",
        "LinkedIn Profile": "https://linkedin.com/in/ahson-noaman",
        "School": "Wilfrid Laurier University",
    }
    for label, want in checks.items():
        a = A.answer(fld(label), ctx)
        assert a.value == want, (label, a)
    a = A.answer(fld("Expected graduation month", "select", ["January", "May", "December"]), ctx)
    assert a.value == "December", a
    a = A.answer(fld("Expected graduation year", "select", ["2026", "2027", "2028"]), ctx)
    assert a.value == "2027", a
    a = A.answer(fld("Resume/CV", "file"), ctx)
    assert a.value == "__RESUME__", a
    a = A.answer(fld("Gender", "select", ["Male", "Female", "Decline To Self Identify"], section="eeo"), ctx)
    assert "decline" in a.value.lower(), a
    a = A.answer(fld("Are you a protected veteran?", "select", ["I am a protected veteran", "I am not a protected veteran", "I don't wish to answer"], section="eeo"), ctx)
    assert a.value == "I am not a protected veteran", a


def _with(answers, **over):
    """A copy of answers.yaml with some leaves replaced ("work_authorization.us.authorized": "SET_ME")."""
    import copy
    a = copy.deepcopy(answers)
    for path, value in over.items():
        d = a
        keys = path.split(".")
        for k in keys[:-1]:
            d = d.setdefault(k, {})
        d[keys[-1]] = value
    return a


def test_rules_us_posting_stops_on_set_me():
    unset = _with(ANS, **{"work_authorization.us.authorized": "SET_ME", "work_authorization.us.needs_sponsorship": "SET_ME"})
    ctx = A.Context(unset, row(location="New York, NY", country="US", city="New York, NY"))
    a = A.answer(fld("Are you legally authorized to work in the United States?", "select", ["Yes", "No"]), ctx)
    assert a.source == "set_me", a
    assert ctx.set_me_hits, "a SET_ME answer must be recorded"
    a = A.answer(fld("State", "select", ["New York", "Ontario", "Texas"]), ctx)
    assert a.source in ("set_me", "skip", "unknown", "rule"), a  # never a guessed state
    # the shipped file: authorized in the US, sponsorship still his call
    ctx = A.Context(ANS, row(location="New York, NY", country="US", city="New York, NY"))
    assert A.answer(fld("Are you legally authorized to work in the United States?", "select", ["Yes", "No"]), ctx).value == "Yes"
    assert A.answer(fld("Will you now or in the future require sponsorship?", "select", ["Yes", "No"]), ctx).value == "No"


def test_rules_never_invent_address():
    unset = _with(ANS, **{"location.street_address": "SET_ME", "location.postal_code": "SET_ME"})
    ctx = A.Context(unset, row())
    a = A.answer(fld("Street Address"), ctx)
    assert a.source == "set_me" and not a.value, a
    a = A.answer(fld("Postal Code"), ctx)
    assert a.source == "set_me" and not a.value, a
    ctx = A.Context(ANS, row())   # the real address: only when a form insists
    assert A.answer(fld("Street Address", required=False), ctx).source == "skip"
    assert A.answer(fld("Street Address", required=True), ctx).value == ANS["location"]["street_address"]


def test_location_follows_the_posting():
    """current_city / country = POSTING: a standalone location question gets the posting's city and country;
    the City, State and Country that belong to a street address get the real address."""
    ca = A.Context(ANS, row(location="Toronto, ON", country="CA", city="Toronto, ON"))
    us = A.Context(ANS, row(location="San Jose, CA", country="US", city="San Jose, CA"))
    assert A.answer(fld("Location (City)"), ca).value == "Toronto, ON"
    assert A.answer(fld("Location (City)"), us).value == "San Jose, CA"
    assert A.answer(fld("Country", "select", ["Canada", "United States", "Other"]), ca).value == "Canada"
    assert A.answer(fld("Country", "select", ["Canada", "United States", "Other"]), us).value == "United States"
    assert A.answer(fld("State", "select", ["California", "New York", "Ontario"]), us).value == "California"
    assert A.answer(fld("Province", "select", ["Ontario", "Quebec"]), ca).value == "Ontario"
    assert A.answer(fld("State"), us).value == "CA"
    fields = [fld("Street Address", required=True), fld("City", required=True), fld("State", "select", ["California", "New York"]),
              fld("Zip Code", required=True), fld("Country", "select", ["Canada", "United States"]), fld("Location (City)")]
    got = {f.label: a for f, a in A.plan(fields, us)}
    assert got["Street Address"].value == ANS["location"]["street_address"]
    assert got["City"].value == "New York, NY" and got["State"].value == "New York" and got["Zip Code"].value == ANS["location"]["postal_code"]
    assert got["Country"].value == "United States" and got["Location (City)"].value == "San Jose, CA"


def test_heard_and_employed():
    ctx = A.Context(ANS, row(company="Uber"))
    a = A.answer(fld("How did you hear about this job?", "select", ["LinkedIn", "Company website", "Referral", "Other"]), ctx)
    assert a.value == "Company website", a
    a = A.answer(fld("Have you previously been employed by Uber?", "select", ["Yes", "No"]), ctx)
    assert a.value == "Yes", a
    ctx = A.Context(ANS, row(company="Acme"))
    a = A.answer(fld("Have you ever worked for Acme before?", "radio", ["Yes", "No"]), ctx)
    assert a.value == "No", a


def test_policy():
    today = dt.date(2026, 12, 9)
    led = []
    d = policy.precheck(row(), ANS, led, today)
    assert d.proceed and d.submit, d
    d = policy.precheck(row(company="Ramp"), ANS, led, today)
    assert d.proceed and not d.submit, d
    d = policy.precheck(row(company="Coinbase"), ANS, led, today)
    assert not d.proceed and d.status_if_blocked == "capped", d
    d = policy.precheck(row(notes=["posting asks for an MBA"]), ANS, led, today)
    assert d.proceed and d.submit, d          # notes_block_submit is false: a flagged posting is still submitted
    strict = {**ANS, "policy": {**ANS["policy"], "notes_block_submit": True}}
    d = policy.precheck(row(notes=["posting asks for an MBA"]), strict, led, today)
    assert d.proceed and not d.submit, d
    d = policy.precheck(row(status="check"), ANS, led, today)
    assert d.proceed and not d.submit, d
    led = [{"key": "gh:1", "company": "Acme", "title": "Strategy Intern", "status": "submitted", "at": "2026-12-01T10:00"}]
    d = policy.precheck(row(), ANS, led, today)
    assert not d.proceed and d.status_if_blocked == "duplicate", d
    led = [{"key": f"gh:{i}", "company": f"C{i}", "title": "X", "status": "submitted", "at": "2026-12-09T0%d:00" % (i % 10)} for i in range(30)]
    d = policy.precheck(row(key="gh:99"), ANS, led, today)
    assert not d.proceed and d.status_if_blocked == "deferred", d


def test_inbox_pending():
    import inbox
    now = time.time()
    hits = [
        {"job": {"key": "gh:1", "url": "u1"}, "decision": {"priority": 1}, "found": now - 60},
        {"job": {"key": "gh:2", "url": "u2"}, "decision": {"priority": 3}, "found": now - 60},
        {"job": {"key": "gh:3", "url": "u3", "posted": now - 10 * 86400}, "decision": {"priority": 3, "late": True, "priority_fresh": 2}, "found": now - 60},
        {"job": {"key": "gh:4", "url": "u4", "posted": now - 20 * 86400}, "decision": {"priority": 3, "late": True, "priority_fresh": 1}, "found": now - 60},
        {"job": {"key": "gh:5", "url": "u5"}, "decision": {"priority": 1}, "found": now - 100 * 3600},
        {"job": {"key": "gh:6", "url": "u6"}, "decision": {"priority": 1}, "found": now - 30},
    ]
    keys = [j["key"] for j in inbox.pending(hits, {"gh:6"}, 2, 48, 16)]
    assert keys == ["gh:1", "gh:3"], keys   # P1 first; gh:4 too old to apply late; gh:5 outside the window; gh:6 known
    hits = [{"job": {"key": f"x:{i}", "url": f"u{i}", "ats": "workday", "posted": now - i * 3600}, "decision": {"priority": 2}, "found": now - 60}
            for i in range(20)]
    hits += [{"job": {"key": "gh:p1", "url": "p1", "ats": "greenhouse", "posted": now - 90000}, "decision": {"priority": 1}, "found": now - 60},
             {"job": {"key": "lv:p2", "url": "p2", "ats": "lever", "posted": now - 90000}, "decision": {"priority": 2}, "found": now - 60}]
    keys = [j["key"] for j in inbox.pending(hits, set(), 2, 48, 5)]
    assert keys[0] == "gh:p1" and keys[1] == "lv:p2" and len(keys) == 5, keys   # the limit cuts the tail, never the strongest


def test_tailor_record():
    import tailor as T
    with tempfile.TemporaryDirectory() as tmp:
        T.ROOT = Path(tmp)
        (T.ROOT / "out").mkdir()
        (T.ROOT / "apply").mkdir()
        pdf = T.ROOT / "out" / "A_Resume_Co_Role.pdf"
        pdf.write_bytes(b"%PDF")
        rep = {"pdf": str(pdf), "city": "Toronto, ON", "graduation": "Dec 2027", "ok": True, "family": "risk"}
        job = {"key": "lv:1", "company": "Co", "title": "Role", "url": "https://jobs.lever.co/co/8f3c2a1b-1234-4abc-9def-0123456789ab",
               "ats": "lever", "country": "CA", "tier": 1, "priority": 1}
        r = T.record(rep, job, ["note"], jd="JD " * 10)
        assert r["apply_url"].endswith("/apply") and r["status"] == "ready" and r["jd"].startswith("JD")
        assert (T.ROOT / "out" / "A_Resume_Co_Role.jd.txt").exists()
        rows = json.loads((T.ROOT / "apply" / "queue.json").read_text())
        rows[0]["status"] = "submitted"
        (T.ROOT / "apply" / "queue.json").write_text(json.dumps(rows))
        assert T.record(rep, job, [])["status"] == "submitted", "a rebuild never reopens a finished row"
        held = T.record(rep, dict(job, key="lv:2"), [], hold=True)   # tailor.py --hold: built on request, never applied
        assert held["status"] == "needs_you" and "made on request" in held["note"] and "mark lv:2 ready" in held["note"]
        from engine.apply import board
        assert board.reason(held) == "resume made on request: not applied yet"
        assert T.record(rep, job, [], hold=True)["status"] == "submitted", "a hold never reopens a finished row either"
    T.ROOT = Path(__file__).resolve().parent.parent


def test_ai_refine_rejects_bad_rewrites():
    """A Claude rewrite only lands when every number is in bank.yaml and no banned
    word, dash or first-person pronoun appears. Everything else keeps the original."""
    from engine import build as B, tailor
    llm = tailor.llm   # the module object tailor actually calls
    bank = B.load_bank()
    plan = B.select(bank, "strategy_ops", "", "Acme")
    rid, bullet = next((r, bl[0]) for r, bl in plan["roles"].items() if r in ("gemini", "uber") and bl)
    original = bullet["text"]
    good = "Sized a negative-balance book of about $165M in Databricks SQL and wrote the PRD for the rebuild of the recovery service."
    fake = {"order": {}, "angle": "ops", "skills": [],
            "rewrites": {bullet["id"]: "Grew revenue 400% to $12B/yr and led a 50-person team for the niffler launch."}}
    saved = llm.complete_json
    try:
        llm.complete_json = lambda *a, **k: fake
        out = tailor.ai_refine(bank, plan, {"company": "Acme", "title": "Strategy Intern"}, "")
        assert out["roles"][rid][0]["text"] == original, "invented numbers and a codename must be rejected"
        fake["rewrites"] = {bullet["id"]: "Sized the book \u2014 about $165M \u2014 in Databricks SQL and wrote the PRD."}
        out = tailor.ai_refine(bank, plan, {"company": "Acme", "title": "Strategy Intern"}, "")
        assert out["roles"][rid][0]["text"] == original, "em dashes must be rejected"
        fake["rewrites"] = {bullet["id"]: "I sized a negative-balance book of about $165M in Databricks SQL and wrote the PRD."}
        out = tailor.ai_refine(bank, plan, {"company": "Acme", "title": "Strategy Intern"}, "")
        assert out["roles"][rid][0]["text"] == original, "first person must be rejected"
        fake["rewrites"] = {bullet["id"]: good}
        out = tailor.ai_refine(bank, plan, {"company": "Acme", "title": "Strategy Intern"}, "")
        assert out["roles"][rid][0]["text"] == good, "a clean rewrite with bank numbers must be used"
        llm.complete_json = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        out = tailor.ai_refine(bank, plan, {"company": "Acme", "title": "Strategy Intern"}, "")
        assert out is plan, "an LLM failure keeps the rule-based plan"
    finally:
        llm.complete_json = saved
    assert B.fact_check("Recovered $7.6M/yr", bank) == []
    assert any("not in bank" in p for p in B.fact_check("Recovered $99.9M/yr", bank))
    assert any("banned" in p for p in B.fact_check("the incoming intern", bank))


def test_upcoming_role_only_where_it_helps():
    """The 1Password finance term prints where it reads as a step toward the job and stays off where Gemini PM, then
    finance, would read as moving away: finance titles on, product, design, sales and growth titles off, else the preset."""
    import copy
    from engine import build as B
    bank = B.load_bank()
    show = lambda fam, title, b=bank: B.upcoming_choice(b, fam, title)["show"]  # noqa: E731
    assert not show("product", "Product Manager Intern")
    assert not show("product", "Technical Program Manager Intern")
    assert not show("strategy_ops", "GTM Strategy & Operations Associate"), "the watcher calls it strategy_ops; the title is GTM"
    assert not show("partnerships", "Business Development Intern")
    assert not show("analytics", "Marketing Analytics Intern")
    assert show("product", "Product Manager Intern, Payments"), "a finance word in the title wins"
    assert show("finance", "Finance Operations Intern") and show("strategy_ops", "Strategic Finance Intern")
    assert show("strategy_ops", "Special Projects") and show("strategy_ops", "Chief of Staff Intern")
    assert show("risk", "Risk Strategy Intern") and show("markets", "Trading Operations Intern")
    assert not show("partnerships", "Partner Programs Intern") and not show("partnerships", "Alliances Intern")
    assert show("markets", "Sales & Trading Summer Analyst"), "a markets title keeps it even with Sales in it"
    assert show("gtm", "Growth Equity Intern") and show("markets", "Designated Market Maker Trading Intern")
    assert show("gtm", "Pricing Analyst Intern") and show("gtm", "Deployment Strategist Intern")
    assert show("finance", "Product Control Summer Analyst")
    assert B.upcoming_choice(bank, "product", "Product Manager Intern", "1Password")["show"], "applying to 1Password itself"
    assert "an account manager title" in B.upcoming_choice(bank, "gtm", "Account Manager Intern")["why"]
    for mode, want in (("always", True), ("never", False)):
        b = copy.deepcopy(bank)
        b["rules"]["upcoming_role"] = mode
        assert show("product", "Product Manager Intern", b) is want and show("finance", "Finance Intern", b) is want
    b = copy.deepcopy(bank)
    b["rules"]["include_upcoming_role"] = False   # the old switch still turns it off
    assert not show("finance", "Finance Intern", b)
    upcoming = {r["id"] for r in bank["roles"] if r.get("upcoming")}
    assert upcoming == {"onepassword"}
    pm = B.select(bank, "product", "", "Pinterest", "Product Manager Intern")
    ops = B.select(bank, "strategy_ops", "", "Solcoa", "Special Projects")
    assert pm["upcoming"]["why"].startswith("off") and ops["upcoming"]["why"].startswith("on")
    assert "onepassword" not in B.start_counts(bank, pm) and B.start_counts(bank, ops)["onepassword"] == 1
    from engine.apply import brain   # an answer never mentions the job the resume left off
    q = [{"id": "q1", "label": "Tell us about yourself", "kind": "textarea"}]
    off = brain.build_prompt({"company": "Pinterest", "title": "PM Intern", "upcoming": pm["upcoming"]["why"]}, q, {}, "")
    on = brain.build_prompt({"company": "Solcoa", "title": "Special Projects", "upcoming": ops["upcoming"]["why"]}, q, {}, "")
    assert "Do not mention 1Password" in off and "Do not mention 1Password" not in on


def test_education_dates_and_enrolled():
    """Education rows ask for the degree's start date, not the day he can start work; MM inputs get
    numeric months; 'currently enrolled' is a yes/no question even though it mentions a degree."""
    ctx = A.Context(ANS, row())
    def ask(label, kind="text", options=None, id="x", raw=None):
        return A.answer(Field(id=id, label=label, kind=kind, options=list(options or []), raw=raw or {}), ctx)
    assert ask("Are you currently enrolled in a degree program?", "select", ["Yes", "No"]).value == "Yes"
    assert ask("Are you currently enrolled at a university?", "radio", ["Yes", "No"]).value == "Yes"
    assert ask("Start Date Month", id="start-month--0", raw={"placeholder": "MM"}).value == "09"
    assert ask("Start Date Year", id="start-year--0", raw={"placeholder": "YYYY"}).value == "2023"
    assert ask("End Date Month", id="end-month--0", raw={"placeholder": "MM"}).value == "12"
    assert ask("End Date Year", id="end-year--0").value == "2027"
    assert ask("Education start date", "select", ["Sep 2023", "Sep 2024"], id="edu_start").value == "Sep 2023"
    assert ask("Expected graduation month", "select", ["Jan", "Feb", "Dec"]).value == "Dec"
    assert ask("Graduation month", id="grad_month").value == "December"
    a = ask("Earliest start date", id="q1")
    assert a.value == "May 03, 2027" and a.source == "rule"
    assert ask("When can you start?", "date", id="q2", raw={"type": "date"}).value == "2027-05-03"
    assert ask("Degree", "select", ["High School", "Bachelor's Degree", "Master's Degree"], id="degree--0").value == "Bachelor's Degree"
    for label in ("Twitter URL", "Instagram", "X.com profile"):
        assert ask(label, id="urls").source == "skip", label
    assert ask("I agree to the privacy policy", "checkbox", id="c1").value is True
    assert ask("I consent to receive marketing communications from Acme", "checkbox", id="c2").source == "skip"
    f = Field(id="c3", label="I would like to join the talent community", kind="checkbox", required=True)
    assert A.answer(f, ctx).value is False
    assert ask("Do you consent to the processing of your data?", "radio", ["Yes", "No"], id="c4").value == "Yes"
    sms = ["Yes - I consent to receiving SMS text messages", "No - I do not consent to receiving SMS text messages"]
    f = Field(id="smsConsent", label="SMS", kind="radio", options=sms, required=True)
    assert A.answer(f, ctx).value == sms[0]   # texts about the application are welcome (recruiters reach him faster)
    f = Field(id="waConsent", label="WhatsApp", kind="radio", options=["Yes - I consent", "No - I do not consent"], required=True)
    assert A.answer(f, ctx).value == "Yes - I consent"
    f = Field(id="mk", label="SMS marketing messages about new openings", kind="radio", options=["Yes - I consent", "No - I do not consent"], required=True)
    assert A.answer(f, ctx).value == "No - I do not consent"
    assert ask("Phone", "tel", id="p1").value and ask("Current phone", id="p2").value
    assert ask("On a scale of 1-10, how confident are you in handling live customer conversations over the phone?", "number", id="p3").value != ANS["identity"]["phone"]
    assert ask("This role is primarily phone-based. Are you comfortable with that?", "radio", ["Yes", "No"], id="p4").value != ANS["identity"]["phone"]
    assert ask("Where do you plan on working from (for payroll tax purposes)?", "combobox", id="loc").source in ("rule", "set_me")
    assert ask("First Name", "radio", ["Alpha", "Beta"], id="odd").source == "unknown"


def test_protected_questions_and_set_me():
    """Work status and address questions are answered by the rules or by nobody; a SET_ME value that a rule
    pasted stops the application; Claude's text may not carry a banned word."""
    from engine.apply import brain
    ctx = A.Context(ANS, row())
    def ask(label, kind="text", options=None, id="x"):
        return A.answer(Field(id=id, label=label, kind=kind, options=list(options or [])), ctx)
    assert ask("Are you a U.S. citizen?", "radio", ["Yes", "No"]).value == "Yes"   # from identity.citizenship, never Claude
    assert ask("Current Address", id="addr").source == "protected"
    assert ask("Residential address line 1", id="addr1").source == "skip"          # optional: nothing typed
    unset = A.Context(_with(ANS, **{"location.street_address": "SET_ME"}), row())
    assert A.answer(Field(id="addr2", label="Residential address line 1", kind="text", required=True), unset).source == "set_me"
    assert ask("Email address", "email", id="em").value == ANS["identity"]["email"]
    assert ask("Are you legally authorized to work in Canada?", "radio", ["Yes", "No"]).value == "Yes"   # a rule answer stays
    assert A.is_protected("Will you now or in the future require sponsorship?") and not A.is_protected("LinkedIn URL")
    set_me = {**ANS, "identity": {**ANS["identity"], "linkedin": "SET_ME", "phone": "SET_ME"}}
    c2 = A.Context(set_me, row())
    assert A.answer(Field(id="li", label="LinkedIn Profile", kind="text"), c2).source == "set_me"
    assert A.answer(Field(id="ph", label="Phone", kind="tel"), c2).source == "set_me"
    assert A.answer(Field(id="n", label="Full legal name", kind="text"), ctx).value.split()[0] == ANS["identity"]["first_name"]
    assert A.answer(Field(id="n", label="Your full name", kind="text"), ctx).source == "rule"
    assert brain.banned_in("I led the Consumer Operations team") and brain.banned_in("the incoming intern")
    assert not brain.banned_in("Sized a book of about $165M in Databricks SQL")
    assert brain.clean_freetext("Sized the book \u2014 about $165M \u2014 in SQL.") == "Sized the book, about $165M, in SQL."


def test_assumed_answers():
    """The standard eligibility questions get the answers he gives every time; the last-resort assumption only
    touches a Yes/No choice and never a protected question."""
    ctx = A.Context(ANS, row(location="Austin, TX", country="US", city="Austin, TX"))
    yn = ["Yes", "No"]
    def ask(label, kind="select", options=yn, req=True):
        return A.answer(Field(id="q", label=label, kind=kind, options=list(options or []), required=req), ctx)
    for label in ("Have you ever been employed by Anduril or any company that Anduril has acquired?", "SpaceX Employment History",
                  "Do you know anyone who works at Smartsheet?", "CONFLICT OF INTEREST", "Have you ever been convicted of a felony?",
                  "Are you a current or former government official?", "Are you currently employed by a competitor?"):
        assert ask(label).value == "No", label
    for label in ("Can you perform all of the essential functions of this role with or without reasonable accommodation?",
                  "If hired, would you have a reliable means of transportation to and from work?", "Are you able to commit to the full program?",
                  "Are you willing to work weekends?", "Are you available to start in May 2027?"):
        assert ask(label).value == "Yes", label
    assert ask("SAT Score", "text", None).value == "N/A" and ask("ACT Score", "text", None, req=False).source == "skip"
    # the same answers worded as sentences
    assert ask("Are you a current contractor for Lucid, or any of its entities?", "select", ["I am", "I am not"]).value == "I am not"
    assert ask("Have you previously worked for Lucid, or any of its entities, as a contractor?", "radio", ["Yes", "No, I have not"]).value == "No, I have not"
    assert ask("Would you like to receive communications via SMS and/or WhatsApp to the number provided?", "radio", ["Opt in", "Opt out"]).value == "Opt in"
    assert ask("Are you able to work weekends?", "select", ["I am", "I am not"]).value == "I am"
    assert A.assume_default("Any history with this company?", ["Currently", "Previously", "Never"]) == "Never"
    assert forms.match_option("No", ["I agree", "I do not agree"]) == "I do not agree" and forms.match_option("Yes", ["I agree", "I do not agree"]) == "I agree"
    assert forms.match_option("Yes", ["Opt in", "Opt out"]) == "Opt in" and forms.match_option("No", ["Option A", "Option B"]) is None
    a = ask("Would you like to receive communications via SMS and/or WhatsApp to the phone number provided? Message and data rates may apply. You can also reach us via email at jobs@lucid.com.", "radio", ["Yes", "No"])
    assert a.value == "Yes" and a.source == "rule", a
    assert ask("Do you have a disability or chronic condition (physical, visual, auditory, cognitive, mental, emotional, or other) that substantially limits one or more of your major life activities?", "select", ["Yes", "No", "I don't wish to answer"]).value == "I don't wish to answer"
    assert ask("Chosen Name", "text", None).value == ANS["identity"].get("preferred_name") or ask("Chosen Name", "text", None).value == ANS["identity"]["first_name"]
    assert ask("How did you hear about Bevi?", "select", ["LinkedIn", "Indeed", "Referral", "Other"]).value == "LinkedIn"
    assert ask("Email", "email", None).value == ANS["identity"]["email"] and ask("Work Email Address", "email", None).value == ANS["identity"]["email"]
    assert ask("Major", "text", None).value == ANS["education"]["major"]
    assert ask("GRE Score", "select", ["N/A", "300-310"]).value == "N/A"
    assert A.assume_default("HISTORY WITH ANDURIL", yn) == "No" and A.assume_default("Are you open to a hybrid schedule?", yn) == "Yes"
    assert A.assume_default("What is your favourite colour?", yn) == "Yes" and A.assume_default("Do you have a visa?", ["A", "B"]) is None
    assert A.assume_default("Have you ever been terminated from a job?", yn) == "No" and A.assume_default("Have you read the job description?", yn) == "Yes"
    assert A.assume_default("Do you have a valid driver's license?", yn) == "Yes" and A.assume_default("Were you referred by an employee?", yn) == "No"
    # the live SpaceX form (Dec 2026): sentence options, a citizenship picker, a worded authorization question
    hist = ["I have never worked for SpaceX, SpaceXAI/SI, xAI, X, or Twitter", "I am a former SpaceX, SpaceXAI/SI, xAI, X, or Twitter employee",
            "I am a current SpaceX employee", "I am a current or former SpaceX, SpaceXAI/SI, xAI, X, or Twitter Intern",
            "I am currently working or have worked at a SpaceX, SpaceXAI/SI, xAI, X, or Twitter facility for another employer (i.e. contracted by a third-party employer)"]
    assert ask("SpaceX & SpaceXAI/SI Employment History", "combobox", hist).value == hist[0]
    auth = ["I am authorized to work in the United States for any employer", "I am authorized to work in the United States for my present employer only",
            "I require sponsorship to work in the United States", "I am not authorized to work in the United States", "My status to work in the United States is unknown"]
    assert ask("Are you legally authorized to work in the United States?", "combobox", auth).value == auth[0]
    cit = ["(a) U.S. citizen or national of the United States", "(b) U.S. lawful permanent resident", "(c) Refugee under 8 U.S.C. 1157",
           "(d) Asylee under 8 U.S.C. 1158", "(e) Authorized to work in the United States under the Deferred Action for Childhood Arrivals (DACA) program", "(f) Other (please explain)"]
    assert ask("Citizenship Status", "combobox", cit).value == cit[0]
    assert ask("U.K. WORK AUTHORIZATION - Anduril has a legal responsibility to ensure that all its employees have the right to work in the UK. Do you have the right to work in the UK?").value == "No"
    assert ask("Do you hold a STEM Degree?").value == "No"
    assert ask("Please confirm you've reviewed the salary information in the job posting.").value == "Yes"
    assert ask("Active Security Clearance(s)", "multiselect", ["Top Secret", "Secret", "Never held a clearance", "Do not wish to disclose"]).value == "Never held a clearance"
    # the last resort: anything required gets an answer that keeps the application moving, never a protected question
    la = lambda label, kind="select", options=None: A.assume_any(ctx, Field(id="q", label=label, kind=kind, options=list(options or []), required=True))
    assert la("Which office would you prefer?", "select", ["New York", "Austin", "Remote"]).value == "Austin"
    assert la("Which term are you applying for?", "select", ["Fall 2026", "Summer 2027", "Winter 2027"]).value == "Summer 2027"
    assert la("Years of relevant experience", "select", ["5+ years", "2-4 years", "Less than 2 years"]).value == "Less than 2 years"
    assert la("What is your T-shirt size?", "select", ["S", "M", "L"]).value == "S"
    assert la("Please specify", "text").value == "N/A" and la("Hours per week you can work", "number").value == "40"
    assert la("I certify that the information above is accurate", "checkbox").value is True
    assert la("Earliest start", "date").value == ANS["availability"]["start_date"]
    assert la("Are you legally authorized to work in Germany?") is None
    assert forms.match_place("Austin, TX", ["Austin, Texas, United States", "Austintown, Ohio, United States", "Austin, Minnesota, United States"]) == "Austin, Texas, United States"
    assert forms.match_place("Toronto, ON", ["Toronto, Ohio, United States", "Toronto, Ontario, Canada"]) == "Toronto, Ontario, Canada"
    assert forms.match_place("Springfield", ["Springfield, Illinois, United States", "Springfield, Missouri, United States"]) == "Springfield, Illinois, United States"
    assert ask("Are you a U.S. citizen?").value == "Yes"           # from identity.citizenship, never assumed
    assert ask("Are you a Canadian citizen?").value == "No"
    assert ask("The following question is asked for the purpose of ensuring compliance with U.S. export control laws. Are you a U.S. person (citizen, permanent resident, asylee or refugee)?").value == "Yes"
    assert ask("Country of citizenship", "select", ["Canada", "United States of America", "Other"]).value == "United States of America"
    unset = A.Context(_with(ANS, **{"identity.citizenship": "SET_ME"}), row(country="US"))
    assert A.answer(Field(id="c", label="Are you a U.S. citizen?", kind="select", options=yn, required=True), unset).source == "set_me"
    a = ask("Are you interested in an Intern position (3 months) or a Co-op position (4 or more months)?", "select", ["Intern (3 months)", "Co-op (4+ months)"])
    assert a.value == "Intern (3 months)" and a.source == "assumed"
    assert ask("How would you rate your overall familiarity with AI tools?", "select", ["Beginner", "Intermediate", "Advanced", "Expert"]).value == "Advanced"
    assert ask("On a scale of 1-5, how comfortable are you with SQL?", "select", ["1", "2", "3", "4", "5"]).value == "4"


def test_writer_drafts():
    """The built-in writer: a bank-only paragraph under the word limit for every common question type, nothing
    for questions it cannot frame."""
    from engine.apply import writer, brain
    from engine import build as B
    bank = B.load_bank()
    r = {"company": "Acme Robotics", "title": "Intern - Business Strategy - Summer 2027", "family": "strategy_ops",
         "graduation": "Dec 2027", "city": "Austin, TX"}
    for q, kind in [("Please tell us what interested you to apply to Acme", "why"), ("Tell us about yourself", "about"),
                    ("Tell us about a time you made a meaningful impact for a customer", "achievement"), ("Why should we hire you?", "fit"),
                    ("What are your career goals?", "goals"), ("Describe your experience with data analysis", "experience")]:
        assert writer.kind_of(q) == kind, q
        d = writer.draft(q, r, ANS, bank)
        assert 40 <= len(d.split()) <= 150, (q, len(d.split()))
        assert B.fact_check(d, bank) == [] and not brain.banned_in(d), q
        assert "Acme Robotics" in d or kind in ("achievement", "experience"), q
    assert len(writer.draft("In 100 words or less, why this role?", r, ANS, bank).split()) <= 100
    assert writer.draft("Anything else?", r, ANS, bank) == "" and writer.draft("LinkedIn URL", r, ANS, bank) == ""
    assert writer._role("Intern - Business Strategy - Summer 2027") == "Business Strategy Intern"
    assert writer._role("Product Management Intern (2027) - Austin, TX") == "Product Management Intern"


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"ok   {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL {t.__name__}: {e}")
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())


def test_apply_one_never_stops_on_a_question(monkeypatch):
    """A required question no rule knows gets an assumed answer, a required open box gets a draft, a required
    'Please specify' gets N/A, and the application reaches the submit step (here: a rehearsal, 'filled')."""
    from playwright.sync_api import sync_playwright
    from engine.apply import run as R
    monkeypatch.setenv("NO_AI", "1")
    monkeypatch.setenv("APPLY_FORCE_ADAPTER", "greenhouse")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    pdf = ROOT / "out" / "test.pdf"
    if not pdf.exists():
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
    url = (ROOT / "tests" / "fixtures" / "greenhouse" / "assume.html").as_uri()
    row = {"key": "test:assume", "url": url, "apply_url": url, "company": "Test Co", "title": "Strategy Intern, Summer 2027",
           "city": "Toronto, ON", "country": "CA", "graduation": "Dec 2027", "resume": "out/test.pdf", "status": "ready", "ats": "greenhouse"}
    with sync_playwright() as pw:
        entry = R.apply_one(pw, row, ANS, "cloud", dry_run=True, led=[])
    by_label = {a["label"]: a for a in entry["answers"]}
    assert entry["status"] == "filled", entry
    fan = by_label["Are you a fan of our cold brew?"]
    assert fan["source"] == "assumed" and fan["value"] in ("I am a fan", "I am not a fan"), fan
    assert by_label["Describe your ideal workspace"]["source"] == "draft" and len(by_label["Describe your ideal workspace"]["value"]) > 40
    assert by_label["Please specify"]["value"] == "N/A"
    assert by_label["Are you legally authorized to work in Canada?"]["source"] == "rule"
    assert "questions I could not answer" not in entry["note"]


def test_more_eligibility_defaults():
    ctx = A.Context(ANS, row(location="Austin, TX", country="US", city="Austin, TX"))
    yn = ["Yes", "No"]
    ask = lambda label: A.answer(Field(id="q", label=label, kind="select", options=yn, required=True), ctx).value
    assert ask("Do you require an accommodation to complete this application?") == "No"
    assert ask("Can you perform the essential functions of the job with or without reasonable accommodation?") == "Yes"
    assert ask("Will you require relocation assistance?") == "No"
    assert ask("Are you willing to relocate?") == "Yes"
    assert ask("Will you have graduated before the internship start date?") == "No"
    assert ask("Are you currently enrolled in a degree program?") == "Yes"


def test_review_round_findings():
    """What the second review round found: terms options worded 'Do not accept', a former intern is never a current
    employee, a US citizen picks the citizen option, combined citizen/permanent-resident options, graduation pickers
    without his year, graduation-by-date questions, long phone labels."""
    ctx = A.Context(ANS, row(location="Austin, TX", country="US", city="Austin, TX", graduation="Dec 2027"))
    def ask(label, kind="select", options=("Yes", "No"), req=True):
        return A.answer(Field(id="q", label=label, kind=kind, options=list(options or []), required=req), ctx)
    assert forms.match_option("Yes", ["Accept", "Do not accept"]) == "Accept" and forms.match_option("No", ["Accept", "Do not accept"]) == "Do not accept"
    assert ask("I have read and accept the terms", "radio", ["Accept", "Do not accept"]).value == "Accept"
    uber = A.Context(ANS, row(company="Uber", location="New York, NY", country="US", city="New York, NY"))
    a = A.answer(Field(id="q", label="Uber Employment History", kind="select", required=True,
                       options=["I am a current employee", "I am a former employee or intern", "I have never been employed by Uber"]), uber)
    assert a.value == "I am a former employee or intern", a
    assert ask("Uber Employment History", "select", ["I am a current employee", "I am a former employee", "I have never been employed by Uber"]).value == "I have never been employed by Uber"
    sp = ["I am a U.S. citizen or permanent resident and do not need sponsorship", "Visa holder - will not require sponsorship", "I will need sponsorship now or in the future"]
    assert ask("Will you now or in the future require sponsorship?", "select", sp).value == sp[0]
    assert ask("Citizenship Status", "select", ["U.S. Citizen / Permanent Resident", "Non-U.S. Citizen", "Other"]).value == "U.S. Citizen / Permanent Resident"
    la = lambda label, kind="select", options=None: A.assume_any(ctx, Field(id="q", label=label, kind=kind, options=list(options or []), required=True))
    assert la("Expected graduation year", "select", ["2024", "2025", "2026", "Other"]).value == "Other"
    assert la("Expected graduation year", "select", ["2026", "2027", "2028"]).value == "2027"
    assert la("Expected graduation year", "select", ["2025", "2026", "2028", "2029"]).value == "2028"
    assert ask("Will you have graduated by June 2028?").value == "Yes"
    assert ask("Will you have graduated by June 2027?").value == "No"
    assert ask("Will you have graduated before the internship start date?").value == "No"
    assert ask("Phone number (we will only use this to contact you about your application)", "text", None).value == ANS["identity"]["phone"]
    assert ask("Mobile phone", "tel", None).value == ANS["identity"]["phone"]
    assert ask("Would you be comfortable taking customer calls over the phone?", "radio").source == "unknown"   # not the phone field
    assert la("Would you be comfortable taking customer calls over the phone?", "radio", ["Yes", "No"]).value == "Yes"   # the last resort


def test_verification_codes_in_mail():
    from engine.apply import verify
    assert verify.codes_in("Enter the following code to verify your email: K7P2QW9X. This code expires in 10 minutes.")[0] == "K7P2QW9X"
    assert verify.codes_in("Your verification code is\n\nABCD1234\n\nThank you for applying")[0] == "ABCD1234"
    assert verify.codes_in("SECURITY REQUIRED COMPLETE nothing") == []
    assert verify.codes_in("Subject: Verify your email\n\nUse code 12345678 to continue; reference 87654321")[0] == "12345678"


def test_status_board_publish(monkeypatch):
    """The pinned applications.csv: posted and pinned once, then edited in place; nothing posted when the chat
    cannot be read; a board that cannot be pinned is taken back and the old one stays."""
    from engine.apply import board as B
    rows = [{"key": "gh:1", "priority": 1, "status": "submitted", "company": "Acme, Inc.", "title": 'Ops "Intern"',
             "city": "New York, NY", "posted": 1797000000, "updated": "2026-12-11T19:44:01Z", "url": "https://x.test/1"},
            {"key": "gh:2", "priority": 2, "status": "needs_you", "company": "Beta", "title": "PM", "location": "Austin, TX",
             "built": "2026-12-10T08:00", "url": "https://x.test/2", "note": "workday: no automatic adapter, and the cloud"},
            {"key": "gh:3", "priority": 2, "status": "needs_you", "company": "Gamma", "title": "PM", "submit_pressed": "2026-12-11",
             "note": "submit did not confirm: " + "x" * 300 + "; the button WAS pressed"},
            {"key": "gh:4", "priority": 2, "status": "needs_local", "company": "Delta", "title": "PM",
             "note": "fields the cloud browser could not fill: Location; your computer can do this one"}]
    log = [{"key": "gh:gone", "status": "submitted", "company": "Old Co", "title": "Analyst", "url": "https://x.test/g",
            "at": "2026-11-01T10:00:00Z"}, {"key": "gh:1", "status": "submitted", "at": "2026-12-11T19:44:00Z"}]
    all_rows = B.rows_for_board(rows, log)
    assert [r["key"] for r in all_rows] == ["gh:1", "gh:2", "gh:3", "gh:4", "gh:gone"]
    import csv as _csv, io as _io
    parsed = {r["key"]: r for r in _csv.DictReader(_io.StringIO(B.build_csv(all_rows)))}
    assert parsed["gh:1"]["company"] == "Acme, Inc." and parsed["gh:1"]["title"] == 'Ops "Intern"' and parsed["gh:1"]["updated"] == "2026-12-11T19:44"
    assert parsed["gh:2"]["reason"] == "Workday: apply by hand" and parsed["gh:2"]["city"] == "Austin, TX"
    assert parsed["gh:3"]["reason"].startswith("submit was pressed") and parsed["gh:4"]["reason"].startswith("a field the cloud")
    assert parsed["gh:gone"]["status"] == "submitted" and parsed["gh:gone"]["updated"] == "2026-11-01T10:00"
    assert "1 applied" in B.caption(rows) and "2 need you" in B.caption(rows)
    calls, pinned, fail_pin = [], {}, []
    def api(token, method, data=None, files=None, timeout=60):
        calls.append(method)
        if method == "getChat":
            return {"ok": True, "result": {"pinned_message": dict(pinned)} if pinned else {}}
        if method == "sendDocument":
            assert files["document"][0] == "applications.csv" and data["disable_notification"] == "true"
            return {"ok": True, "result": {"message_id": 41 + len([c for c in calls if c == "sendDocument"])}}
        if method == "pinChatMessage":
            if fail_pin:
                return {"ok": False, "description": "Too Many Requests"}
            pinned.update({"message_id": data["message_id"], "from": {"is_bot": True}, "caption": "x",
                           "document": {"file_name": "applications.csv", "file_id": "F", "file_unique_id": "U"}})
        if method == "editMessageMedia":
            assert data["message_id"] == 42 and '"attach://document"' in data["media"]
            if fail_pin:
                return {"ok": False, "description": "Bad Gateway"}
        return {"ok": True, "result": True}
    monkeypatch.setattr(B, "_api", api)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "555")
    assert B.publish(rows).startswith("posted") and calls == ["getChat", "sendDocument", "pinChatMessage"]
    calls.clear()
    assert B.publish(rows).startswith("updated") and calls == ["getChat", "editMessageMedia"]
    calls.clear()
    fail_pin.append(1)   # the edit fails, a new board is posted, its pin fails: it is taken back, the old one stays
    assert B.publish(rows).startswith("failed: pin") and calls[-1] == "deleteMessage" and "unpinChatMessage" not in calls
    assert pinned["message_id"] == 42
    calls.clear()
    fail_pin.clear()
    # the waiting line goes on and comes off the caption
    edits = []
    monkeypatch.setattr(B, "_api", lambda t, m, data=None, files=None, timeout=60: (
        edits.append((m, data)), {"ok": True, "result": {"pinned_message": dict(pinned)} if m == "getChat" else True})[1])
    assert B.waiting(True, until=1797000000)
    assert edits[-1][0] == "editMessageCaption" and B.WAITING in edits[-1][1]["caption"]
    pinned["caption"] = edits[-1][1]["caption"]
    assert B.waiting(False) and B.WAITING not in edits[-1][1]["caption"]
    monkeypatch.setattr(B, "_api", lambda *a, **k: {"ok": False, "description": "Timeout"})
    assert B.publish(rows).startswith("skipped")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    assert B.publish(rows) == "no Telegram bot"


def test_telegram_code_reader_never_confirms(monkeypatch):
    """The engine reads codes from the same Telegram queue as the watcher's bot: never with an offset (that
    would delete the bot's commands), only replies sent after the ask, never a bot command; it puts the
    waiting line on the board while it waits and takes it off after."""
    from engine.apply import verify as V, board as B
    now = time.time()
    seen, signals = [], []
    script = [[{"update_id": 5, "message": {"chat": {"id": 555}, "date": now - 100, "text": "OLD12345"}}],
              [{"update_id": 5, "message": {"chat": {"id": 555}, "date": now - 100, "text": "OLD12345"}},
               {"update_id": 6, "message": {"chat": {"id": 555}, "date": now + 1, "text": "applied 30"}},
               {"update_id": 7, "message": {"chat": {"id": 999}, "date": now + 1, "text": "ZZ99ZZ99"}}],
              [{"update_id": 8, "message": {"chat": {"id": 555}, "date": now + 2, "text": "Qwertyu1"}}]]
    def tg(method, **params):
        seen.append(params)
        return {"ok": True, "result": script.pop(0) if script else []}
    monkeypatch.setattr(V, "_tg", tg)
    monkeypatch.setattr(V.notify, "send", lambda *a, **k: True)
    monkeypatch.setattr(B, "waiting", lambda on, until=None: (signals.append(on), True)[1])
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "555")
    code, how = V.from_telegram("ask", timeout=30, poll=0.01)
    assert (code, how) == ("QWERTYU1", "telegram") and signals == [True, False]
    assert all("offset" not in p for p in seen)
    assert [V.code_in(x) for x in ("ab12 cd34", "applied 3", "recent 3d", "Qwertyui", "AB12CD3", "status")] == \
        ["AB12CD34", None, None, "QWERTYUI", None, None]



def test_code_ask_needs_the_board_signal(monkeypatch):
    """No waiting line on a board means the bot could take his reply: post a board and try again, else do not ask."""
    from engine.apply import verify as V, board as B
    asked = []
    monkeypatch.setattr(V, "_tg", lambda method, **p: {"ok": True, "result": []})
    monkeypatch.setattr(V.notify, "send", lambda *a, **k: (asked.append(1), True)[1])
    monkeypatch.setattr(B, "waiting", lambda on, until=None: False)
    monkeypatch.setattr(B, "publish", lambda *a, **k: "failed: x")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "555")
    code, how = V.from_telegram("ask", timeout=5, poll=0.01)
    assert code is None and "no pinned board" in how and asked == []
    signals = []
    monkeypatch.setattr(B, "waiting", lambda on, until=None: (signals.append(on), True)[1])
    monkeypatch.setattr(V.notify, "send", lambda *a, **k: False)
    code, how = V.from_telegram("ask", timeout=5, poll=0.01)
    assert code is None and "could not be sent" in how and signals == [True, False]
    assert B.reason({"status": "error"}).startswith("the engine gave up")
