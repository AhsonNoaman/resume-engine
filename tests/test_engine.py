#!/usr/bin/env python3
"""Unit tests for the apply engine's logic (no browser, no network).

    python3 tests/test_engine.py          # or: pytest tests/test_engine.py
"""
from __future__ import annotations

import datetime as dt
import inspect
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


def test_location_is_home_and_the_country_follows_the_posting():
    """Where you live is location.current_city, whatever city the posting is in. A plain Country picker follows the posting
    (country = POSTING); the City, State and Country that belong to a street address get the real address."""
    ca = A.Context(ANS, row(location="Toronto, ON", country="CA", city="Toronto, ON"))
    us = A.Context(ANS, row(location="San Jose, CA", country="US", city="San Jose, CA"))
    home = "Waterloo, Ontario, Canada"
    assert ANS["location"]["current_city"] == home
    for ctx in (ca, us):
        for label in ("Location (City)", "Current location", "Where are you currently located?"):
            assert A.answer(fld(label), ctx).value == home, label
        assert A.answer(fld("Current city"), ctx).value == "Waterloo"
        assert A.answer(fld("What city and state do you live in?"), ctx).value == "Waterloo, Ontario"
        assert A.answer(fld("Which country do you live in?", "select", ["Canada", "United States"]), ctx).value == "Canada"
        assert A.answer(fld("State", "select", ["California", "New York", "Ontario"]), ctx).value == "Ontario"
    assert A.answer(fld("Country", "select", ["Canada", "United States", "Other"]), ca).value == "Canada"
    assert A.answer(fld("Country", "select", ["Canada", "United States", "Other"]), us).value == "United States"
    # the place typeahead: home among the suggestions, never the nearest-sounding one
    assert A.answer(fld("Location", "select", ["Waterloo, Iowa, United States", "Waterloo, ON, Canada"]), us).value == "Waterloo, ON, Canada"
    fields = [fld("Street Address", required=True), fld("City", required=True), fld("State", "select", ["California", "New York"]),
              fld("Zip Code", required=True), fld("Country", "select", ["Canada", "United States"]), fld("Location (City)")]
    got = {f.label: a for f, a in A.plan(fields, us)}
    assert got["Street Address"].value == ANS["location"]["street_address"]
    assert got["City"].value == "New York" and got["State"].value == "New York" and got["Zip Code"].value == ANS["location"]["postal_code"]
    assert got["Country"].value == "United States" and got["Location (City)"].value == home


def test_plain_united_states():
    """Every spelling of the country, and never "United States Minor Outlying Islands"."""
    isles = "United States Minor Outlying Islands"
    for opts, want in ((["United Kingdom", isles, "United States"], "United States"), ([isles, "United States of America"], "United States of America"),
                       ([isles, "USA"], "USA"), ([isles, "Virgin Islands, U.S.", "United States +1"], "United States +1"), ([isles, "Uruguay"], None),
                       (["Outside the United States", "United States (USA)"], "United States (USA)")):
        assert forms.pick_country("United States", opts) == want and forms.match_option("United States", opts) == want, opts
    assert forms.pick_shown("United States", [isles]) is None and forms.pick_shown("Company careers page", ["Careers"]) == "Careers"
    us = A.Context(ANS, row(country="US", city="Austin, TX"))
    assert A.answer(fld("Country", "select", ["Canada", isles, "United States of America"]), us).value == "United States of America"
    assert A.answer(fld("Phone country code", "select", ["Canada (+1)", isles + " (+1)", "United States (+1)"]), us).value != isles + " (+1)"


def test_living_and_working_somewhere():
    """Living in the posting's area: no. Moving there, commuting, onsite, hybrid, remote: yes. Sanctioned countries: no."""
    ctx = A.Context(ANS, row(location="San Francisco, CA", country="US", city="San Francisco, CA"))
    ask = lambda label, options=("Yes", "No"), kind="select": A.answer(fld(label, kind, options), ctx).value
    for label in ("Do you currently live in the San Francisco Bay Area?", "Are you local to the Bay Area?", "Are you currently based in the United States?",
                  "Do you reside in or maintain an established permanent residence in any of the following countries: Cuba, Iran, North Korea, Syria?",
                  "Are you a citizen or resident of, or ordinarily located in, Iran, Cuba, North Korea, Syria or the Crimea region?",
                  "Are you currently subject to any sanctions or connected to a sanctioned country?"):
        assert ask(label) == "No", label
    for label in ("Are you willing to relocate to the Bay Area?", "Are you willing to relocate?", "Are you open to working onsite in San Francisco five days a week?",
                  "Are you able to work a hybrid schedule?", "Are you comfortable working remotely?", "Are you able to commute to our San Francisco office?"):
        assert ask(label) == "Yes", label
    assert ask("This role is based out of our Headquarters in SF and has a 5 days in-office expectation. Are you comfortable with this schedule?",
               ["Yes", "No", "No, due to reasonable accommodations"]) == "Yes"
    assert ask("Do you live in or are you willing to relocate to this job's location?", ["I currently live in this job's location.",
               "I am willing to relocate to this job's location.", "I am not willing to relocate."]) == "I am willing to relocate to this job's location."
    assert ask("What is your preferred work setting?", ["Remote", "Hybrid", "Onsite", "No preference"]) == "No preference"


def test_heard_and_employed():
    ctx = A.Context(ANS, row(company="Uber"))
    a = A.answer(fld("How did you hear about this job?", "select", ["LinkedIn", "Company website", "Referral", "Other"]), ctx)
    assert a.value == "Company website", a
    a = A.answer(fld("Have you previously been employed by Uber?", "select", ["Yes", "No"]), ctx)
    assert a.value == "Yes", a
    ctx = A.Context(ANS, row(company="Acme"))
    a = A.answer(fld("Have you ever worked for Acme before?", "radio", ["Yes", "No"]), ctx)
    assert a.value == "No", a
    # worked here before: yes for the four past employers only
    for company, want in (("Gemini", "Yes"), ("Uber", "Yes"), ("HotTakes", "Yes"), ("ArenaX Labs", "Yes"), ("1Password", "No"), ("Stripe", "No")):
        at = A.Context(ANS, row(company=company))
        assert A.answer(fld("Have you worked here before?", "select", ["Yes", "No"]), at).value == want, company
        assert A.answer(fld(f"Have you previously been employed by {company}?", "select", ["Yes", "No"]), at).value == want, company
        assert A.answer(fld(f"Are you currently employed by {company}?", "select", ["Yes", "No"]), at).value == "No", company
    # how did you hear: the careers page, or Other when the list has nothing like it
    assert A.answer(fld("How did you hear about us?"), ctx).value == "Company careers page"
    assert A.answer(fld("How did you hear about us?", "select", ["LinkedIn", "Indeed", "Other"]), ctx).value == "Other"


def test_employer_and_title_boxes_get_a_name_and_a_title():
    """Never a paragraph, not even where the box is large or the writer has something to say."""
    from engine.apply import run as R
    os.environ["NO_AI"] = "1"
    past = {e["company"]: e["title"] for e in ANS["experience"]}
    assert past == {"Gemini": "Product Manager Intern", "Uber": "Strategy & Operations Intern", "HotTakes": "Product Operations & Strategy Intern",
                    "ArenaX Labs": "AI Operations & Automation Analyst"}
    ctx = A.Context(ANS, row(), today=dt.date(2026, 12, 26))
    names, titles = set(past) | {ANS["education"]["school"]}, set(past.values()) | {"Student (BBA)"}
    ask = [("Employer", names), ("Company name", names), ("Most recent employer", names), ("Current or most recent company", names), ("Current employer", names),
           ("Who is your current or previous employer?", names), ("Job title", titles), ("Most recent job title", titles), ("Current title", titles),
           ("What is your current or previous job title?", titles)]
    for kind in ("text", "textarea"):
        fields = [Field(id=str(i), label=q, kind=kind, required=True) for i, (q, _) in enumerate(ask)]
        decided, _ = R.decide_answers(fields, ctx, row(), ANS)
        for (q, ok), (_, a) in zip(ask, decided):
            assert a.value in ok, (kind, q, a)


def test_policy():
    today = dt.date(2026, 12, 9)
    led = []
    d = policy.precheck(row(), ANS, led, today)
    assert d.proceed and d.submit, d
    for name in ("Ramp", "Stripe", "Figure AI", "Palantir Technologies", "Robinhood", "Uber", "Kalshi", "Polymarket"):
        d = policy.precheck(row(company=name), ANS, led, today)
        assert not d.proceed and not d.submit and d.status_if_blocked == "needs_you" and "never-submit" in d.reasons[0], (name, d)
    for name in ("Stripes Group", "Trampoline", "Configure", "Acme"):   # only the company itself
        assert not policy.never_submit(row(company=name), ANS), name
    for url in ("https://stripe.com/jobs/listing/intern/123", "https://jobs.ashbyhq.com/ramp/1f", "https://job-boards.greenhouse.io/figureai/jobs/1"):
        assert bool(policy.never_submit(row(company="", url=url), ANS)) == ("figureai" not in url), url   # no company name on the row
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


def test_one_job_on_two_boards(monkeypatch):
    """Dalio Family Office posts each opening on its own board and on DFO Referrals (AEG Worldwide and AXS the same):
    two post ids, one Greenhouse internal_job_id. The second post of a job already applied to is a duplicate."""
    from engine.apply import jobid, run as R
    real_fetch = jobid._fetch
    monkeypatch.setattr(jobid, "_misses", 0)
    monkeypatch.setattr(jobid, "_pause_until", 0.0)
    internal = {"dforeferrals/6307979004": 5258655004, "marinomanagementllc/6307977004": 5258655004,
                "dforeferrals/6308076004": 5258660004, "marinomanagementllc/6308074004": 5258660004,
                "marinomanagementllc/6307423004": 5258544004,
                "axs/8971826002": 6595899002, "aegworldwide/8971827002": 6595899002}
    asked = []

    def fake(url):
        asked.append(url)
        tail = url.split("/v1/boards/")[-1].replace("/jobs/", "/")
        return {"id": int(tail.split("/")[-1]), "internal_job_id": internal[tail]} if tail in internal else None
    monkeypatch.setattr(jobid, "_fetch", fake)
    monkeypatch.setattr(jobid, "_cache", {})

    def gh(board, jid, **kw):
        return row(key=f"gh:{jid}", ats="greenhouse", board=board, url=f"https://job-boards.greenhouse.io/{board}/jobs/{jid}",
                   apply_url=f"https://job-boards.greenhouse.io/{board}/jobs/{jid}", **kw)
    dfo = gh("dforeferrals", "6307979004", company="DFO Referrals", title="Global Real Estate Operations Intern", priority=2, posted=1798666306.0)
    dalio = gh("marinomanagementllc", "6307977004", company="Dalio Family Office", title="Global Real Estate Operations Intern", priority=2, posted=1798666304.0)
    assert jobid.opening(dfo) == jobid.opening(dalio) == "greenhouse:5258655004"
    assert jobid.opening(gh("axs", "8971826002")) == jobid.opening(gh("aegworldwide", "8971827002")) == "greenhouse:6595899002"
    n = len(asked)
    jobid.opening(dfo)
    assert len(asked) == n   # once per run
    lever = row(key="lv:abc", ats="lever", board="acme", url="https://jobs.lever.co/acme/abc")
    assert jobid.opening(lever) == "" and len(asked) == n   # not a Greenhouse posting: no lookup at all
    assert jobid.opening(gh("gone", "1")) == ""             # the board did not answer: nothing changes
    assert jobid.opening(row(key="gh:6308076004", ats="greenhouse", board="dforeferrals",
                             url="https://dalio.example/careers?gh_jid=6308076004")) == "greenhouse:5258660004"   # embedded board

    today = dt.date(2026, 12, 31)
    dfo["opening"], dalio["opening"] = jobid.opening(dfo), jobid.opening(dalio)
    sent = {"key": dalio["key"], "company": "Dalio Family Office", "title": dalio["title"], "url": dalio["url"],
            "status": "submitted", "at": "2026-12-31T00:44:32Z", "opening": dalio["opening"]}
    d = policy.precheck(dfo, ANS, [sent], today)
    assert not d.proceed and d.status_if_blocked == "duplicate" and "another of its postings" in d.reasons[0], d
    d = policy.precheck(dfo, ANS, [{**sent, "status": "needs_you"}], today)
    assert d.proceed, d                                      # stopped before the submit: the other post may still go
    d = policy.precheck(dfo, ANS, [{**sent, "status": "needs_you", "submit_pressed": True}], today)
    assert not d.proceed and d.status_if_blocked == "duplicate", d   # the button was pressed there: never again here
    d = policy.precheck(dalio, ANS, [sent], today)
    assert not d.proceed and d.reasons == ["already submitted to this posting"], d
    d = policy.precheck({**dfo, "opening": "greenhouse:1"}, ANS, [sent], today)
    assert d.proceed, d                                      # another opening at the same company: the usual rules

    # an application from before the ledger kept openings is looked up when its title is close, and only then
    old = {k: v for k, v in sent.items() if k != "opening"}
    far = {"key": "gh:6308074004", "company": "Dalio Family Office", "title": "Office of the CEO Intern",
           "url": "https://job-boards.greenhouse.io/marinomanagementllc/jobs/6308074004", "status": "submitted", "at": "2026-12-30T22:46:46Z"}
    led = [old, far]
    asked.clear()
    monkeypatch.setattr(jobid, "_cache", {})
    assert jobid.fill_in(led, dfo) == 1 and old["opening"] == "greenhouse:5258655004" and "opening" not in far
    assert len(asked) == 1 and "6307977004" in asked[0]
    assert jobid.fill_in(led, dfo) == 0 and len(asked) == 1   # once per run
    d = policy.precheck(dfo, ANS, led, today)
    assert not d.proceed and d.status_if_blocked == "duplicate", d
    near = {**far, "key": "gh:6307423004", "title": "Philanthropies Programs and Operations Intern - Summer 2027",
            "url": "https://job-boards.greenhouse.io/marinomanagementllc/jobs/6307423004"}
    programs = gh("dforeferrals", "6307425004", title="Programs and Operations Intern - Summer 2027", opening="greenhouse:5258544004")
    assert jobid.fill_in([near], programs) == 1 and near["opening"] == "greenhouse:5258544004"   # one board adds a word
    d = policy.precheck(programs, ANS, [near], today)
    assert not d.proceed and d.status_if_blocked == "duplicate", d   # the December 30 pair would have stopped here
    assert jobid.fill_in([dict(old)], {**dfo, "opening": ""}) == 0           # no opening on the row: nothing looked up

    # the company's own board goes before its referrals board; priority still comes first
    rows = sorted([dfo, dalio], key=R.order)
    assert [r["company"] for r in rows] == ["Dalio Family Office", "DFO Referrals"], rows
    assert sorted([{**dfo, "priority": 1}, dalio], key=R.order)[0]["company"] == "DFO Referrals"

    # Greenhouse down: three lookups without an answer, then none for a minute; the next answer starts the count again. A
    # post that is gone (404) is an answer, so a run of closed posts never pauses the lookups. No answer is never kept.
    calls = []
    monkeypatch.setattr(jobid, "_cache", {})
    monkeypatch.setattr(jobid, "_fetch", lambda url: calls.append(url) or None)
    assert [jobid.lookup(gh("down", str(100 + i))) for i in range(5)] == [None] * 5 and len(calls) == 3, calls
    assert jobid._cache == {}                                # asked again later, never remembered as "no opening"
    monkeypatch.setattr(jobid, "_pause_until", 0.0)          # the minute is over
    monkeypatch.setattr(jobid, "_fetch", lambda url: calls.append(url) or {})
    calls.clear()
    assert [jobid.lookup(gh("closed", str(200 + i))) for i in range(5)] == [""] * 5 and len(calls) == 5 and jobid._misses == 0
    import io
    import urllib.error

    def refused(code):
        def fn(req, timeout=0):
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b""))
        return fn

    def offline(req, timeout=0):
        raise urllib.error.URLError("no route")
    for fn, want in ((refused(404), {}), (refused(410), {}), (refused(403), None), (refused(429), None), (refused(503), None), (offline, None)):
        monkeypatch.setattr(jobid.urllib.request, "urlopen", fn)
        assert real_fetch("https://boards-api.greenhouse.io/v1/boards/x/jobs/1") == want, fn

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    urls = []

    def answer(req, timeout=0):
        urls.append(req.full_url)
        return Reply(b'{"id": 6307979004, "internal_job_id": 5258655004, "title": "Global Real Estate Operations Intern"}')
    monkeypatch.setattr(jobid.urllib.request, "urlopen", answer)
    monkeypatch.setattr(jobid, "_fetch", real_fetch)
    monkeypatch.setattr(jobid, "_cache", {})
    assert jobid.lookup(gh("dforeferrals", "6307979004")) == "greenhouse:5258655004"
    eu = row(key="gh:42", ats="greenhouse", url="https://job-boards.eu.greenhouse.io/acme/jobs/42")
    assert jobid.lookup(eu) == "greenhouse:5258655004"
    assert urls == ["https://boards-api.greenhouse.io/v1/boards/dforeferrals/jobs/6307979004",
                    "https://boards-api.eu.greenhouse.io/v1/boards/acme/jobs/42"], urls
    monkeypatch.setattr(jobid.urllib.request, "urlopen", lambda req, timeout=0: Reply(b"[1, 2]"))
    monkeypatch.setattr(jobid, "_cache", {})
    assert jobid.lookup(gh("odd", "7")) is None              # a reply that is not a job record is no answer

    # an application made through a careers page names no board: nothing to ask, unless the ledger kept the board
    careers = {"key": "gh:5290803007", "title": "Global Real Estate Operations Intern", "status": "submitted",
               "url": "https://careers.example.com/search/5290803007?gh_jid=5290803007"}
    calls.clear()
    monkeypatch.setattr(jobid, "_fetch", lambda url: calls.append(url) or {"internal_job_id": 1})
    monkeypatch.setattr(jobid, "_cache", {})
    assert jobid.fill_in([careers], dfo) == 0 and careers["opening"] == "" and calls == []
    kept = {**{k: v for k, v in careers.items() if k != "opening"}, "board": "acme"}
    assert jobid.fill_in([kept], dfo) == 1 and kept["opening"] == "greenhouse:1" and "boards/acme/jobs/5290803007" in calls[0]

    # an earlier application whose lookup went unanswered keeps a close-title row waiting; one looked up does not
    pending_old = {"key": "gh:6307977004", "title": "Global Real Estate Operations Intern", "status": "submitted", "_unanswered": True}
    assert jobid.unresolved([pending_old], dfo) and not jobid.unresolved([{**pending_old, "opening": "greenhouse:1"}], dfo)
    assert not jobid.unresolved([{**pending_old, "title": "Risk Intern"}], dfo) and not jobid.unresolved([{**pending_old, "_unanswered": False}], dfo)
    # a possible twin (a close title waiting or applied to), and the employers its openings join
    assert jobid.possible_twin(dfo, [dfo, dalio], []) and not jobid.possible_twin(dfo, [dfo, row(key="gh:9", title="Risk Intern")], [])
    assert jobid.possible_twin(dfo, [], [sent]) and not jobid.possible_twin(dfo, [], [{**sent, "status": "needs_you"}])
    sib = jobid.siblings([{"company": "Dalio Family Office", "opening": "greenhouse:1"}, {"company": "DFO Referrals", "opening": "greenhouse:1"},
                          {"company": "DFO Referrals", "opening": "greenhouse:2"}, {"company": "Marino Management", "opening": "greenhouse:2"},
                          {"company": "Acme", "opening": "greenhouse:3"}, {"company": "Acme", "opening": "greenhouse:3"}])
    assert sib == {"dalio family office": {"dfo referrals", "marino management"}, "dfo referrals": {"dalio family office", "marino management"},
                   "marino management": {"dalio family office", "dfo referrals"}}, sib
    # the same employer's other board counts for the day; another company does not
    today_sent = {**sent, "at": "2026-12-31T00:44:32Z", "opening": "greenhouse:77"}
    other = gh("dforeferrals", "6301925004", company="DFO Referrals", title="Office of the CEO Intern", opening="greenhouse:78")
    d = policy.precheck({**other, "siblings": ["dalio family office"]}, ANS, [today_sent], today)
    assert not d.proceed and d.status_if_blocked == "deferred" and "through Dalio Family Office" in d.reasons[0], d
    assert policy.precheck(other, ANS, [today_sent], today).proceed
    # "Preferred" is not a referrals board
    assert R.order(row(company="Preferred Networks", priority=2))[1] is False and R.order(row(board="dforeferrals", priority=2))[1] is True


def test_run_applies_once_to_a_job_on_two_boards(monkeypatch):
    """run.main() itself, on the two posts of one Dalio opening due on Jan 1, 2027 and on a DFO Referrals post whose twin
    went out before the ledger kept openings: the company's own post is submitted, the other two are duplicates, in one
    run or across runs (the opening is kept in apply/log.jsonl)."""
    from engine.apply import jobid, ledger, notify, run as R, tap
    real_apply_one = R.apply_one
    internal = {"dforeferrals/6307979004": 5258655004, "marinomanagementllc/6307977004": 5258655004,
                "dforeferrals/6307425004": 5258544004, "marinomanagementllc/6307423004": 5258544004}

    def fetch(url):
        tail = url.split("/v1/boards/")[-1].replace("/jobs/", "/")
        return {"internal_job_id": internal[tail]} if tail in internal else {}

    def stand_in(pw, row, answers, where, dry_run=False, headed=None, led=None):   # apply_one without a browser
        d = policy.precheck(row, answers, led)
        return {"key": row["key"], "company": row["company"], "title": row["title"], "url": row["url"], "where": where,
                "status": "submitted" if d.proceed else d.status_if_blocked, "note": "; ".join(d.reasons), "answers": [], "shots": []}

    def gh(board, jid, company, title, posted):
        url = f"https://job-boards.greenhouse.io/{board}/jobs/{jid}"
        return row(key=f"gh:{jid}", company=company, title=title, ats="greenhouse", board=board, url=url, apply_url=url,
                   priority=2, posted=posted, built="2026-12-30T22:43")
    monkeypatch.setattr(jobid, "_fetch", fetch)
    monkeypatch.setattr(R, "apply_one", stand_in)
    monkeypatch.setattr(notify, "send", lambda *a, **k: True)
    monkeypatch.setattr(R, "launch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a browser was opened")))
    monkeypatch.setattr(R.verify, "imap_configured", lambda: False)
    for k in ("APPLY_DRY_RUN", "APPLY_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(sys, "argv", ["run"])
    estate = "Global Real Estate Operations Intern"
    earlier = {"at": "2026-12-30T22:46:46Z", "key": "gh:6307423004", "company": "Dalio Family Office", "status": "submitted",
               "title": "Philanthropies Programs and Operations Intern - Summer 2027",
               "url": "https://job-boards.greenhouse.io/marinomanagementllc/jobs/6307423004"}   # no "opening": from before
    for limit in (9, 1):
        tmp = Path(tempfile.mkdtemp())
        monkeypatch.setattr(ledger, "APPLY", tmp)
        monkeypatch.setattr(tap, "TAPS", tmp / "taps.json")
        monkeypatch.setattr(jobid, "_cache", {})
        monkeypatch.setattr(jobid, "_misses", 0)
        (tmp / "log.jsonl").write_text(json.dumps(earlier) + "\n")
        ledger.write_queue([gh("dforeferrals", "6307979004", "DFO Referrals", estate, 1798666306.0),
                            gh("marinomanagementllc", "6307977004", "Dalio Family Office", estate, 1798666304.0),
                            gh("dforeferrals", "6307425004", "DFO Referrals", "Programs and Operations Intern - Summer 2027", 1798600000.0)])
        for _ in range(3 if limit == 1 else 1):
            monkeypatch.setattr(jobid, "_cache", {})   # each run starts with nothing looked up
            assert R.main(["--where", "cloud", "--limit", str(limit)]) == 0
        status = {r["key"]: r["status"] for r in ledger.read_queue()}
        assert status == {"gh:6307977004": "submitted", "gh:6307979004": "duplicate", "gh:6307425004": "duplicate"}, (limit, status)
        log = {e["key"]: e for e in ledger.read_ledger()}
        assert log["gh:6307977004"]["opening"] == "greenhouse:5258655004", log   # kept for the runs after this one
        assert log["gh:6307977004"]["board"] == "marinomanagementllc", log
        assert "another of its postings" in log["gh:6307979004"]["note"] and "another of its postings" in log["gh:6307425004"]["note"], log

    def fresh(queue, log=()):
        tmp = Path(tempfile.mkdtemp())
        monkeypatch.setattr(ledger, "APPLY", tmp)
        monkeypatch.setattr(tap, "TAPS", tmp / "taps.json")
        monkeypatch.setattr(jobid, "_cache", {})
        monkeypatch.setattr(jobid, "_misses", 0)
        monkeypatch.setattr(jobid, "_pause_until", 0.0)
        (tmp / "log.jsonl").write_text("".join(json.dumps(e) + "\n" for e in log))
        ledger.write_queue(queue)
        return tmp
    dalio = gh("marinomanagementllc", "6307977004", "Dalio Family Office", estate, 1798666304.0)
    dfo = gh("dforeferrals", "6307979004", "DFO Referrals", estate, 1798666306.0)

    # Greenhouse does not answer about the Dalio post: it waits for a later run, the DFO post goes, and the Dalio post is
    # then a duplicate. Never both.
    monkeypatch.setattr(jobid, "_fetch", lambda url: None if "marinomanagementllc" in url else fetch(url))
    fresh([dalio, dfo])
    assert R.main(["--where", "cloud"]) == 0
    status = {r["key"]: r["status"] for r in ledger.read_queue()}
    assert status == {"gh:6307977004": "ready", "gh:6307979004": "submitted"}, status
    assert "did not answer" in [e for e in ledger.read_ledger() if e["key"] == "gh:6307977004"][-1]["note"]
    monkeypatch.setattr(jobid, "_fetch", fetch)
    for name, value in (("_cache", {}), ("_misses", 0), ("_pause_until", 0.0)):   # the next run is a new process
        monkeypatch.setattr(jobid, name, value)
    assert R.main(["--where", "cloud"]) == 0
    assert {r["key"]: r["status"] for r in ledger.read_queue()} == {"gh:6307977004": "duplicate", "gh:6307979004": "submitted"}
    # no answer and nothing with a close title: it goes as before (a lookup that fails must not stall every application)
    monkeypatch.setattr(jobid, "_fetch", lambda url: None)
    fresh([gh("acme", "11", "Acme", "Risk Intern", 1798600000.0)])
    assert R.main(["--where", "cloud"]) == 0
    assert [r["status"] for r in ledger.read_queue()] == ["submitted"]
    monkeypatch.setattr(jobid, "_fetch", fetch)

    # two Dalio openings waiting on both boards: one application to the employer today, on its own board; the referrals
    # post of the other opening waits like the own-board one instead of going out through the side door
    internal.update({"marinomanagementllc/6301920001": 5258000001, "dforeferrals/6301920002": 5258000001})
    ops_dalio = gh("marinomanagementllc", "6301920001", "Dalio Family Office", "Business Operations Intern", 1798666000.0)
    ops_dfo = gh("dforeferrals", "6301920002", "DFO Referrals", "Business Operations Intern", 1798666001.0)
    fresh([dalio, dfo, ops_dalio, ops_dfo])
    assert R.main(["--where", "cloud"]) == 0
    status = {r["key"]: r["status"] for r in ledger.read_queue()}
    assert status == {"gh:6307977004": "submitted", "gh:6307979004": "duplicate", "gh:6301920001": "ready", "gh:6301920002": "ready"}, status
    notes = {e["key"]: e["note"] for e in ledger.read_ledger()}
    assert "through Dalio Family Office" in notes["gh:6301920002"], notes

    # the Dalio post stopped earlier for a question (on the to-do list); the DFO post goes: the Dalio row leaves the list
    fresh([{**dalio, "status": "needs_you", "note": "questions I could not answer: X"}, dfo])
    assert R.main(["--where", "cloud"]) == 0
    status = {r["key"]: r["status"] for r in ledger.read_queue()}
    assert status == {"gh:6307977004": "duplicate", "gh:6307979004": "submitted"}, status
    assert "through another of its postings (DFO Referrals" in next(r for r in ledger.read_queue() if r["key"] == "gh:6307977004")["note"]
    # a rehearsal changes nothing
    fresh([{**dalio, "status": "needs_you"}, dfo])
    assert R.main(["--where", "cloud", "--dry-run"]) == 0
    assert {r["key"]: r["status"] for r in ledger.read_queue()} == {"gh:6307977004": "needs_you", "gh:6307979004": "ready"}

    # the DFO post's own lookup answers, but Greenhouse does not answer about the Dalio post applied to before the ledger
    # kept openings: the DFO post waits instead of going out unchecked, and is a duplicate once Greenhouse answers
    old_dalio = {"at": "2026-12-30T23:00:00Z", "key": "gh:6307977004", "company": "Dalio Family Office", "title": estate,
                 "status": "submitted", "url": "https://job-boards.greenhouse.io/marinomanagementllc/jobs/6307977004"}
    monkeypatch.setattr(jobid, "_fetch", lambda url: None if "marinomanagementllc" in url else fetch(url))
    fresh([dfo], [old_dalio])
    assert R.main(["--where", "cloud"]) == 0
    assert [r["status"] for r in ledger.read_queue()] == ["ready"]
    assert "did not answer" in ledger.read_ledger()[-1]["note"], ledger.read_ledger()[-1]
    # ... and a rehearsal in the same state neither stamps nor announces the held row
    sent_msgs = []
    monkeypatch.setattr(notify, "send", lambda text, **k: sent_msgs.append(text) or True)
    assert R.main(["--where", "cloud", "--dry-run"]) == 0
    assert "rehearsed" not in ledger.read_queue()[0] and sent_msgs == [], (ledger.read_queue()[0], sent_msgs)
    monkeypatch.setattr(notify, "send", lambda *a, **k: True)
    monkeypatch.setattr(jobid, "_fetch", fetch)
    for name, value in (("_cache", {}), ("_misses", 0), ("_pause_until", 0.0)):   # the next run is a new process
        monkeypatch.setattr(jobid, name, value)
    assert R.main(["--where", "cloud"]) == 0
    assert [r["status"] for r in ledger.read_queue()] == ["duplicate"]

    # one form named by its address: a rehearsal says what the real run would do, and both say it is the same posting
    applied = {**old_dalio, "opening": "greenhouse:5258655004"}
    for dry in (["--dry-run"], []):
        fresh([], [applied])
        sent_msgs.clear()
        monkeypatch.setattr(notify, "send", lambda text, **k: sent_msgs.append(text) or True)
        monkeypatch.setattr(R, "launch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a browser was opened")))
        monkeypatch.setattr(R, "apply_one", real_apply_one)   # the real one: a duplicate never reaches a browser
        assert R.main(["--where", "cloud", "--url", applied["url"]] + dry) == 0
        assert len(ledger.read_ledger()) == (1 if dry else 2), ledger.read_ledger()   # a rehearsal records nothing
        assert any("already submitted to this posting" in m for m in sent_msgs) or not dry, sent_msgs
    assert ledger.read_ledger()[-1]["status"] == "duplicate" and ledger.read_ledger()[-1]["note"] == "already submitted to this posting"
    monkeypatch.setattr(R, "apply_one", stand_in)   # back to the stand-in for the rest

    # applied by hand from the to-do list and recorded with `ledger mark`: the opening is kept, and the next run takes the
    # job's other posting off the to-do list (AXS and AEG Worldwide, one job)
    internal.update({"axs/8971826002": 6595899002, "aegworldwide/8971827002": 6595899002})
    eeo = "questions I could not answer: Equal Employment Opportunity Statement"
    axs = {**gh("axs", "8971826002", "AXS", "Spring Intern, Product Knowledge (AXS)", 1798647933.0), "status": "needs_you", "note": eeo}
    aeg = {**gh("aegworldwide", "8971827002", "AEG Worldwide", "Spring Intern, Product Knowledge (AXS)", 1798647959.0), "status": "needs_you", "note": eeo}
    fresh([axs, aeg])
    assert ledger.mark("gh:8971826002", "submitted", "applied by hand")
    marked = next(e for e in ledger.read_ledger() if e["key"] == "gh:8971826002")
    assert marked["opening"] == "greenhouse:6595899002" and marked["board"] == "axs", marked
    status = {r["key"]: r["status"] for r in ledger.read_queue()}
    assert status == {"gh:8971826002": "submitted", "gh:8971827002": "duplicate"}, status   # right away, before any run
    assert R.main(["--where", "cloud"]) == 0
    assert {r["key"]: r["status"] for r in ledger.read_queue()} == status
    # one opening posted for two cities, the city in the title (titles not close): still one job
    internal.update({"acme/501": 9000001, "acme/502": 9000001})
    ny = {"at": "2026-12-31T10:00:00Z", "key": "gh:501", "company": "Acme", "title": "Strategy & Operations Intern - New York",
          "status": "submitted", "url": "https://job-boards.greenhouse.io/acme/jobs/501", "opening": "greenhouse:9000001"}
    to = {**gh("acme", "502", "Acme", "Strategy & Operations Intern - Toronto", 1798600000.0), "status": "needs_you"}
    assert not jobid.close_titles(ny["title"], to["title"])
    fresh([to], [ny])
    assert R.main(["--where", "cloud"]) == 0 and ledger.read_queue()[0]["status"] == "duplicate"
    # a retirement whose lookup goes unanswered is simply tried again on the next run
    monkeypatch.setattr(jobid, "_fetch", lambda url: None if "/acme/" in url else fetch(url))
    fresh([to], [ny])
    assert R.main(["--where", "cloud"]) == 0 and ledger.read_queue()[0]["status"] == "needs_you"
    monkeypatch.setattr(jobid, "_fetch", fetch)
    for name, value in (("_cache", {}), ("_misses", 0), ("_pause_until", 0.0)):   # the next run is a new process
        monkeypatch.setattr(jobid, name, value)
    assert R.main(["--where", "cloud"]) == 0 and ledger.read_queue()[0]["status"] == "duplicate"
    # a rehearsal retires nothing
    fresh([to], [ny])
    assert R.main(["--where", "cloud", "--dry-run"]) == 0 and ledger.read_queue()[0]["status"] == "needs_you"
    # Greenhouse does not answer about the Toronto post: the New York application (same board, titles not close) holds it
    # back; after six hours of holds it goes as before, so no row waits forever
    monkeypatch.setattr(jobid, "_fetch", lambda url: None)
    fresh([{**to, "status": "ready"}], [{**ny, "at": "2026-12-20T10:00:00Z"}])   # not today: the daily rule stays out of it
    for i in range(6):
        for name, value in (("_cache", {}), ("_misses", 0), ("_pause_until", 0.0)):
            monkeypatch.setattr(jobid, name, value)
        assert R.main(["--where", "cloud"]) == 0
        assert ledger.read_queue()[0]["status"] == "ready" and ledger.read_ledger()[-1]["note"].startswith("Greenhouse did not answer"), i
    assert R.main(["--where", "cloud"]) == 0 and ledger.read_queue()[0]["status"] == "submitted"
    monkeypatch.setattr(jobid, "_fetch", fetch)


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


def test_queue_cap_keeps_rows_still_in_flight():
    """The 300-row cap drops only rows with nothing left to do, oldest first. A row waiting for your tap (an RBC Workday row
    was dropped this way on Dec 28), one that failed, one still to apply or by hand, stays however old it is."""
    import tailor as T
    root, keep = T.ROOT, T.QUEUE_KEEP
    open_ = ["ready", "check", "needs_you", "needs_local", "awaiting_tap", "error", "filled", "deferred"]
    done = sorted(T.DONE_STATUSES)
    assert set(done) == {"submitted", "closed", "duplicate", "skipped", "capped"}
    mk = lambda key, status, built: {"key": key, "status": status, "company": "Co", "title": "Role", "built": built, "city": "",
                                     "graduation": "", "resume": f"out/{key}.pdf", "url": "https://x"}
    rows = ([mk(f"old-{s}", s, "2026-12-01T00:00") for s in done] + [mk(f"open-{s}", s, "2026-12-02T00:00") for s in open_]
            + [mk(f"new-{s}", s, "2026-12-03T00:00") for s in done])
    try:
        with tempfile.TemporaryDirectory() as tmp:
            T.ROOT, T.QUEUE_KEEP = Path(tmp), len(rows) + 1 - len(done)   # the new row pushes out exactly len(done) rows
            (T.ROOT / "out").mkdir()
            (T.ROOT / "apply").mkdir()
            (T.ROOT / "apply" / "queue.json").write_text(json.dumps(rows))
            pdf = T.ROOT / "out" / "New.pdf"
            pdf.write_bytes(b"%PDF")
            T.record({"pdf": str(pdf), "city": "Toronto, ON", "graduation": "Dec 2027", "ok": True},
                     {"key": "new", "company": "Co", "title": "New role", "url": "https://y"}, [])
            keys = [r["key"] for r in json.loads((T.ROOT / "apply" / "queue.json").read_text())]
            assert not [k for k in keys if k.startswith("old-")], keys                      # the oldest finished rows went
            assert all(f"open-{s}" in keys for s in open_), keys                            # nothing still in flight did
            assert all(f"new-{s}" in keys for s in done) and "new" in keys, keys            # nor the newer finished ones
    finally:
        T.ROOT, T.QUEUE_KEEP = root, keep


def test_merge_state_keeps_the_side_that_changed_a_row():
    """A rebase conflict in apply/queue.json: a row only one side changed comes from that side (the Mac's card waiting for a
    tap is not turned back into the cloud's untouched hand-over); a row both changed goes to the side further along."""
    sys.path.insert(0, str(ROOT / "engine"))
    import merge_state as M
    hand = {"key": "wd:rbc:1", "status": "needs_you", "note": "workday: no automatic adapter", "built": "2026-12-22T17:42"}
    card = dict(hand, status="awaiting_tap", note="waiting for your tap", tap_fp="78596b24")
    gh_base = {"key": "gh:2", "status": "ready", "built": "2026-12-27T00:00"}
    base = json.dumps([hand, gh_base])
    cloud = json.dumps([hand, dict(gh_base, status="submitted")])
    mac = json.dumps([card, dict(gh_base, status="needs_local")])
    for a, b in ((cloud, mac), (mac, cloud)):   # either side of the rebase
        out = {r["key"]: r for r in json.loads(M.merge_queue(a, b, base))}
        assert out["wd:rbc:1"]["status"] == "awaiting_tap" and out["wd:rbc:1"]["tap_fp"] == "78596b24", out
        assert out["gh:2"]["status"] == "submitted", out
    out = {r["key"]: r for r in json.loads(M.merge_queue(cloud, mac))}   # no base: the side further along, as before
    assert out["gh:2"]["status"] == "submitted" and out["wd:rbc:1"]["status"] == "awaiting_tap", out
    assert {r["key"] for r in json.loads(M.merge_queue("not json", cloud, base))} == {"wd:rbc:1", "gh:2"}   # a broken side loses nothing


def test_merge_state_in_a_real_rebase():
    """Two clones commit apply/ at the same time, as the cloud run and the Mac do; the second's `git pull --rebase` stops on
    queue.json, taps.json and a screenshot both wrote, and engine/merge_state.py (stages 1, 2 and 3 as git gives them)
    finishes it: the Mac's card, both submissions and the new tap survive, and a screenshot no longer stops the merge."""
    import shutil
    import subprocess
    if not shutil.which("git"):
        return
    def git(cwd, *args, check=True):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, capture_output=True, text=True, check=check)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        git(tmp, "init", "-q", "--bare", "-b", "main", "origin.git")
        git(tmp, "clone", "-q", str(tmp / "origin.git"), "a")
        a = tmp / "a"
        (a / "engine").mkdir()
        shutil.copy(ROOT / "engine" / "merge_state.py", a / "engine" / "merge_state.py")
        (a / "apply" / "evidence").mkdir(parents=True)
        q = lambda *rows: json.dumps(list(rows), indent=1)
        hand = {"key": "wd:rbc:1", "status": "needs_you", "note": "workday: no automatic adapter", "built": "2026-12-01T00:00"}
        gh_a, gh_c = {"key": "gh:A", "status": "ready", "built": "2026-12-03T00:00"}, {"key": "gh:C", "status": "ready", "built": "2026-12-04T00:00"}
        (a / "apply" / "queue.json").write_text(q(hand, gh_a, gh_c))
        (a / "apply" / "taps.json").write_text(json.dumps({"wd:used:0": {"action": "submit", "fp": "11111111", "at": "2026-12-01T00:00Z"}}))
        (a / "apply" / "evidence" / "gh_C_error.png").write_bytes(b"\x89PNG base")
        git(a, "add", "-A")
        git(a, "commit", "-q", "-m", "base")
        git(a, "push", "-q", "origin", "HEAD:main")
        git(tmp, "clone", "-q", str(tmp / "origin.git"), "b")
        b = tmp / "b"
        # the Mac (b): the RBC card goes out, gh:C submitted, the used tap is consumed, its screenshot
        (b / "apply" / "queue.json").write_text(q(dict(hand, status="awaiting_tap", note="waiting for your tap", tap_fp="78596b24"),
                                                   gh_a, dict(gh_c, status="submitted")))
        (b / "apply" / "taps.json").write_text("{}")
        (b / "apply" / "evidence" / "gh_C_error.png").write_bytes(b"\x89PNG mac \xff\xfe")
        git(b, "commit", "-qam", "mac")
        git(b, "push", "-q", "origin", "HEAD:main")
        # the cloud (a), from the old base: gh:A submitted, a new row, a new tap arrives, another screenshot
        (a / "apply" / "queue.json").write_text(q(hand, dict(gh_a, status="submitted"), gh_c, {"key": "gh:D", "status": "ready", "built": "2026-12-05T00:00"}))
        (a / "apply" / "taps.json").write_text(json.dumps({"wd:used:0": {"action": "submit", "fp": "11111111", "at": "2026-12-01T00:00Z"},
                                                           "wd:rbc:1": {"action": "submit", "fp": "78596b24", "at": "2026-12-28T00:00Z"}}))
        (a / "apply" / "evidence" / "gh_C_error.png").write_bytes(b"\x89PNG cloud \xff\xfd")
        git(a, "commit", "-qam", "cloud")
        assert git(a, "pull", "-q", "--rebase", check=False).returncode != 0, "the test needs a conflict"
        r = subprocess.run([sys.executable, "engine/merge_state.py"], cwd=a, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert git(a, "-c", "core.editor=true", "rebase", "--continue", check=False).returncode == 0
        rows = {x["key"]: x for x in json.loads((a / "apply" / "queue.json").read_text())}
        assert rows["wd:rbc:1"]["status"] == "awaiting_tap" and rows["wd:rbc:1"]["tap_fp"] == "78596b24", rows
        assert rows["gh:A"]["status"] == "submitted" and rows["gh:C"]["status"] == "submitted" and "gh:D" in rows, rows
        taps = json.loads((a / "apply" / "taps.json").read_text())
        assert "wd:rbc:1" in taps and "wd:used:0" not in taps, taps
        assert (a / "apply" / "evidence" / "gh_C_error.png").read_bytes() == b"\x89PNG mac \xff\xfe"   # the upstream copy, as before


def test_local_sh_merges_every_unpushed_commit():
    """The Mac keeps a commit when its push fails ("goes out next run"). With two such commits, a pull --rebase stops on each
    one; apply/local.sh's merge_or_abort merges every stop, not only the first (with one, the Mac stayed stuck for good)."""
    import re as _re
    import shutil
    import subprocess
    if not shutil.which("git") or not shutil.which("bash"):
        return
    body = _re.search(r"^merge_or_abort\(\) \{.*?^\}", (ROOT / "apply" / "local.sh").read_text(), _re.S | _re.M).group(0)
    def git(cwd, *args, check=True):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, capture_output=True, text=True, check=check)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        git(tmp, "init", "-q", "--bare", "-b", "main", "origin.git")
        git(tmp, "clone", "-q", str(tmp / "origin.git"), "mac")
        mac = tmp / "mac"
        (mac / "engine").mkdir()
        shutil.copy(ROOT / "engine" / "merge_state.py", mac / "engine" / "merge_state.py")
        (mac / "apply").mkdir()
        # one line, so that every change conflicts and each unpushed commit stops the rebase in turn
        rows = lambda **st: json.dumps([{"key": k, "status": v, "built": f"2026-12-0{i + 1}T00:00"} for i, (k, v) in enumerate(st.items())])
        (mac / "apply" / "queue.json").write_text(rows(a="ready", b="ready", c="ready"))
        git(mac, "add", "-A")
        git(mac, "commit", "-q", "-m", "base")
        git(mac, "push", "-q", "origin", "HEAD:main")
        git(tmp, "clone", "-q", str(tmp / "origin.git"), "cloud")
        cloud = tmp / "cloud"
        for st in ({"a": "submitted", "b": "ready", "c": "ready"}, {"a": "submitted", "b": "awaiting_tap", "c": "ready"}):   # two unpushed Mac commits
            (mac / "apply" / "queue.json").write_text(rows(**st))
            git(mac, "commit", "-qam", "mac")
        (cloud / "apply" / "queue.json").write_text(rows(a="ready", b="ready", c="submitted"))
        git(cloud, "commit", "-qam", "cloud")
        git(cloud, "push", "-q", "origin", "HEAD:main")
        assert git(mac, "pull", "-q", "--rebase", check=False).returncode != 0, "the test needs a conflict"
        ident = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        r = subprocess.run(["bash", "-c", f"set -euo pipefail\n{body}\nmerge_or_abort"], cwd=mac, capture_output=True, text=True,
                           env={**os.environ, **ident})   # the Mac commits as its owner; a CI runner has no git identity of its own
        assert r.returncode == 0, r.stdout + r.stderr
        out = {x["key"]: x["status"] for x in json.loads((mac / "apply" / "queue.json").read_text())}
        assert out == {"a": "submitted", "b": "awaiting_tap", "c": "submitted"}, out
        assert git(mac, "push", "-q", "origin", "HEAD:main", check=False).returncode == 0


def _decide(ctx, label, kind="select", options=("Yes", "No"), required=True):
    """What run.decide_answers ends with when Claude is off: the rule, else the assumed answer, else STOP."""
    f = Field(id="q", label=label, kind=kind, options=list(options or []), required=required)
    a = A.plan([f], ctx)[0][1]
    if a.value not in (None, "") and a.source not in ("unknown", "protected", "set_me"):
        return a.value
    b = A.assume_any(ctx, f) if required else None
    return b.value if b is not None and b.value not in (None, "") else "STOP"


def test_work_status_narrow_corrections():
    """Narrow corrections to the rule that takes a work-status question, each only when the WHOLE label is one known wording
    and the options are a bare Yes and No (or a box or text): "will you need ... work authorization?" is a need (super{set},
    Dec 28), "are you authorized to work ... without sponsorship?" is his status (Vocca, Dec 14, had No), "I will not require
    sponsorship" swaps yes and no, and "would you need CPT/OPT?" is the sponsorship question. Sentence options keep the rules'
    reading, plus "No authorization needed" among options that name needs, and the one option that says he is authorized or
    needs nothing when the rules' lists find none (they picked "I require a Visa" and "...but will require sponsorship").
    Anything else keeps the rules' answer: six review rounds found that reading more of a label broke more forms than it fixed."""
    us = A.Context(ANS, row(location="San Francisco, CA", country="US", city="San Francisco, CA"))
    ca = A.Context(ANS, row())
    uk = A.Context(ANS, row(location="London, United Kingdom", country="GB", city="London"))
    ss = ["No authorization needed", "Need CPT/OPT, university has confirmed", "Need CPT/OPT, still confirming with my university",
          "Need other authorization", "Not sure"]
    yn = None
    cases = [
        # fixed
        (us, "To do this internship in the US, will you need university or other work authorization?", "select", ss, "No authorization needed"),
        (us, "To do this internship in the US, will you need university or other work authorization?", "combobox", ss, "No authorization needed"),
        (us, "Work authorization", "select", ss, "No authorization needed"),
        (us, "Will you need work authorization to work in the US?", "select", yn, "No"),
        (ca, "Do you require authorization to work in Canada?", "select", yn, "No"),
        (us, "Will you need work authorization to work in the US?", "radio", ["I have work authorization", "I will need work authorization"], "I have work authorization"),
        (us, "Do you require authorization to work in the US?", "select", ["Yes, I am authorized to work in the US", "No, I require sponsorship"],
         "Yes, I am authorized to work in the US"),
        (us, "Are you legally authorized to work in the United States without requiring visa sponsorship, now or in the future?", "radio", yn, "Yes"),
        (us, "Are you currently authorized to work in the U.S. on a full-time basis without the need for employer sponsorship?", "select", yn, "Yes"),
        (us, "Are you able to work in the US without visa sponsorship?", "select", yn, "Yes"),
        (ca, "Are you eligible to work in Canada without sponsorship?", "select", yn, "Yes"),
        (us, "I confirm that I will not require visa sponsorship to work in the United States", "select", yn, "Yes"),
        (us, "Can you confirm that you will not now or in the future require visa sponsorship?", "select", yn, "Yes"),
        (us, "I will not require sponsorship to work in the US", "checkbox", [], "Yes"),
        (us, "Would you need CPT/OPT to work in the US?", "select", yn, "No"),
        (us, "Will you need CPT/OPT authorization to complete this internship?", "select", yn, "No"),
        (us, "You will not need sponsorship now or in the future, correct?", "select", yn, "Yes"),
        (us, "I will not require sponsorship (H-1B, TN, etc.) to work in the U.S.", "select", yn, "Yes"),
        (us, "I will not require sponsorship now or in the future to work in the US.", "select", ["True", "False"], "True"),
        (us, "I will not require sponsorship to work in the United States.", "select", ["Yes, I will require sponsorship", "No, I will not require sponsorship"],
         "No, I will not require sponsorship"),
        (us, "Are you authorized to work in the United States?", "select", ["Yes, but I don't know my exact visa category", "No"],
         "Yes, but I don't know my exact visa category"),
        # sentence options where the rules' lists found nothing: the one option that says he is authorized or needs nothing
        (ca, "What is your current work authorization status in Canada?", "select",
         ["I am legally authorized to work in Canada and do not require sponsorship.", "I require employer sponsorship."],
         "I am legally authorized to work in Canada and do not require sponsorship."),
        (us, "What best describes your right to work status?", "select",
         ["I would require sponsorship to work in this country", "I don't currently require sponsorship, but will do in the future",
          "I already have the right to work in this country / I do not require sponsorship"],
         "I already have the right to work in this country / I do not require sponsorship"),
        (us, "Do you have the right to work in the location where the position is based or do you require a Visa?", "select",
         ["I have the Right to Work in the location where the position is based", "I require a Visa"],
         "I have the Right to Work in the location where the position is based"),
        (us, "Please select the option that best describes your current U.S. work authorization status:", "select",
         ["I am currently authorized to work in the United States and do not require employer sponsorship now or in the future.",
          "I am currently authorized to work in the United States but will require employer sponsorship in the future (e.g., visa transfer or new sponsorship).",
          "I am not currently authorized to work in the United States and would require employer sponsorship to begin employment."],
         "I am currently authorized to work in the United States and do not require employer sponsorship now or in the future."),
        (us, "If you require work authorization, what kind? (If you do not require work authorization sponsorship please select Not Applicable.)", "select",
         ["CPT", "OPT", "H-1B", "E-3/H-1B1", "TN", "J-1", "Other", "I don't know", "Not Applicable"], "Not Applicable"),
        (us, "Are you legally authorised to work in the location you are applying to?", "select",
         ["I have the legal right to work in Lithuania and do not require sponsorship."], "STOP"),
        (us, "Will you require visa sponsorship?", "select",
         ["I am authorized to work in the US (requires employer sponsorship)", "Unrestricted work authorization", "Other"], "Unrestricted work authorization"),
        (us, "What is your work authorization status for the country where this role is based?", "select",
         ["Authorized to work without employer sponsorship", "Authorized to work now, but will require employer sponsorship in the future (e.g. on a time-limited visa)",
          "Not currently authorized to work and would require employer sponsorship to begin working"], "Authorized to work without employer sponsorship"),
        (us, "Work authorization", "select", ["Authorized (no sponsorship required)", "Does not require sponsorship (TN/E-3)", "Requires sponsorship"],
         "Authorized (no sponsorship required)"),
        (us, "Will you need CPT or OPT for this internship?", "radio", ["Yes - CPT", "Yes - OPT", "No"], "No"),
        # the rules' own pick stays unless it claims a need or a doubt; an option with a status, a limit or a second country is never his
        (us, "Are you legally authorized to work in the United States?", "radio", ["Yes, I am.", "No, I don't have work authorization."], "Yes, I am."),
        (ca, "Are you legally eligible to work in Canada?", "select", ["Eligible \u2013 no permit required", "Permit required (I don't have the right to work in Canada)"],
         "Eligible \u2013 no permit required"),
        (us, "Do you have the right to work in the US and/or the UK?", "select",
         ["I have the right to work in the US only", "I have the right to work in both the US and the UK", "I have the right to work in the UK only", "Neither"],
         "I have the right to work in the US only"),
        (ca, "Do you require a work permit to work in Canada?", "select",
         ["Canadian Citizen", "Permanent Resident", "I am permitted to work up to 20 hours per week off-campus", "I will need a work permit"], "STOP"),
        (us, "Will you need CPT or OPT?", "radio", ["Yes, I will need CPT/OPT (F-1 student, non-US citizen)", "No, I am a US citizen or permanent resident"], "STOP"),
        (us, "Will you need work authorization from your university?", "select", ["Need CPT", "Need OPT", "Not required (green card holder)", "No authorization needed"],
         "No authorization needed"),
        # review round 8: the option says which country, "USA", a list number, a negated need inside the pick
        (us, "Are you eligible to work in the US?", "select", ["1. Yes - No Visa required to work in the US.",
         "2. No - Currently on a visa but will need Duco to renew/re-sponsor for me to work in the US.",
         "3. No - New Visa sponsorship is required for me to work in the US."], "1. Yes - No Visa required to work in the US."),
        (us, "Are you legally authorized to work in the United States?", "select", ["Yes, no visa/sponsorship required", "Yes, but I will require sponsorship",
         "No \u2013 I am authorized to work in Canada and do not require sponsorship", "No"], "Yes, no visa/sponsorship required"),
        (ca, "What is your current work authorization status?", "select", ["I am authorized to work in the U.S. and do not require sponsorship",
         "I am authorized to work in Canada and do not require sponsorship", "I require sponsorship to work in the U.S.", "I require sponsorship to work in Canada"],
         "I am authorized to work in Canada and do not require sponsorship"),
        (us, "Which of the following best describes your work authorization?", "select", ["Authorized to work in Canada (no sponsorship required)",
         "Authorized to work in the USA (no sponsorship required)", "Sponsorship required"], "Authorized to work in the USA (no sponsorship required)"),
        (us, "Work authorization", "select", ["Yes, I am authorized; I will need no sponsorship", "No, I will need sponsorship"],
         "Yes, I am authorized; I will need no sponsorship"),
        (ca, "What is your work authorization status in Canada?", "select", ["I will require a work permit or sponsorship",
         "I am authorized to work in Canada and do not require sponsorship", "I have permanent work authorization in Canada and do not require sponsorship",
         "I hold a valid work permit"], "I am authorized to work in Canada and do not require sponsorship"),
        (us, "Are you legally authorized to work in Barcelona?", "select", ["I will require sponsorship or a work permit", "Authorized - no sponsorship needed", "Not sure"],
         "I will require sponsorship or a work permit"),
        (us, "Will you need CPT/OPT to work in this country?", "radio", ["CPT", "OPT", "Neither", "Not sure"], "Neither"),
        (ca, "Would you need CPT or OPT to accept this internship?", "radio", ["Yes, I am a foreign national and will need CPT", "No, I am authorized to work in the US"],
         "No, I am authorized to work in the US"),
        (us, "Will you need CPT/OPT to work in the US?", "select", ["CPT", "OPT", "I am authorized to work in Canada"], "STOP"),
        # review round 9: negated lists are no need; a pick that misstates his status gives way to the true option
        (us, "Are you legally authorized to work in the United States?", "radio", ["Yes \u2013 no visa or employer sponsorship required",
         "Yes \u2013 but I will require sponsorship now or in the future", "No"], "Yes \u2013 no visa or employer sponsorship required"),
        (us, "Are you legally authorized to work in the U.S.?", "radio", ["Yes; neither immigration nor employer sponsorship is needed",
         "Yes; I will need employer sponsorship", "No"], "Yes; neither immigration nor employer sponsorship is needed"),
        (us, "Are you authorized to work in the U.S.?", "select", ["Yes \u2013 no U.S. visa sponsorship required", "Yes \u2013 U.S. visa sponsorship required", "No"],
         "Yes \u2013 no U.S. visa sponsorship required"),
        (us, "Will you need CPT/OPT?", "radio", ["CPT/OPT N/A \u2013 US citizen", "CPT", "OPT"], "CPT/OPT N/A \u2013 US citizen"),
        (us, "Will you require visa sponsorship?", "select", ["Yes", "No, neither now nor in the future will I require sponsorship"],
         "No, neither now nor in the future will I require sponsorship"),
        (us, "Are you legally authorized to work in the United States for any employer, and will you now or in the future require visa sponsorship "
             "(e.g., H-1B, F-1 OPT, etc.) to continue working in the U.S.?", "select",
         ["Yes - I am legally authorized to work in the U.S. and do not require sponsorship in the future.",
          "I am authorized to work in the U.S. but will require sponsorship in the future.",
          "No - I am not currently authorized to work in the U.S. and would require sponsorship."],
         "Yes - I am legally authorized to work in the U.S. and do not require sponsorship in the future."),
        (us, "Do you require a visa or work permit to carry out this role in the advertised location?", "select",
         ["No, I require a visa to work in this location but already have my own.", "No, I already have the necessary right to work in this location.",
          "I would need Omnea to provide a visa or other work authorisation support. (Please tell us more in the free text field lower down!)"],
         "No, I already have the necessary right to work in this location."),
        (us, "Are you a current holder of a J-1 Student Visa seeking primary or secondary sponsorship?", "select",
         ["Current J-1 Visa Holder | Seeking Primary Sponsorship", "Current J-1 Visa Holder | Seeking Secondary Employment", "Not a J-1 Visa Holder"],
         "Not a J-1 Visa Holder"),
        (ca, "Will you now or in the future require sponsorship for employment visa status (e.g. h-1b, opt, F-1, etc.)?", "select",
         ["No, I\u2019m a US Citizen or Green Card Holder or eligible for a TN Visa", "Yes, I\u2019ll need visa sponsorship (examples: H1-B, F-1, EAD, OPT, H1-B1, H4, etc.)"],
         "No, I\u2019m a US Citizen or Green Card Holder or eligible for a TN Visa"),
        # kept as the rules answer them (review rounds 2 to 6 found these broken by broader readings)
        (us, "Would you need work authorization to work in New Mexico?", "select", yn, "No"),
        (us, "Will you need work authorization to work from our Lagos office?", "select", yn, "Yes"),
        (us, "Will you require work authorization to work outside North America?", "select", yn, "Yes"),
        (us, "Would you need work authorization to work in Lagos and New York?", "select", yn, "Yes"),
        (us, "Do you require work authorization to work in the US? (i.e., are you legally authorized to work in the US?)", "select", yn, "Yes"),
        (us, "Are you authorized to work in the US without sponsorship only while on OPT or CPT?", "select", yn, "No"),
        (us, "I do not require visa sponsorship now or in the future.", "radio", ["Yes (I require sponsorship)", "No (I do not require sponsorship)"],
         "No (I do not require sponsorship)"),
        (us, "Can you work in the US without visa sponsorship?", "select", ["Yes, I will need sponsorship", "No"], "No"),
        (us, "Will you require authorization to work with us in Germany?", "select", yn, "Yes"),
        (uk, "Can you start working for us in the UK without sponsorship?", "select", yn, "No"),
        (us, "Will you require work authorization to work in our Lagos office?", "select", yn, "Yes"),
        (us, "Are you legally authorized to work for us at Beth Israel Deaconess Medical Center?", "select", yn, "Yes"),
        (us, "Are you legally authorized to work for us in the country where this role is based (e.g., the UK for London roles)?", "select", yn, "Yes"),
        (us, "I will not require sponsorship until my OPT expires.", "select", yn, "No"),
        (us, "I will not require sponsorship. Select Yes if you will require sponsorship, No otherwise.", "select", yn, "No"),
        (us, "I will not require sponsorship to work in our London office.", "checkbox", [], False),
        (us, "U.S. work authorization is required for this role. Are you legally authorized to work in the United States?", "select", yn, "Yes"),
        (us, "If you are not a U.S. citizen or permanent resident, will you require visa sponsorship now or in the future?", "select", yn, "No"),
        (us, "This role is not eligible for visa sponsorship. Will you now or in the future require sponsorship?", "select", yn, "No"),
        (us, "No sponsorship available for this role. Will you require sponsorship to work in the US?", "select", yn, "No"),
        (us, "Will you require sponsorship to work in the US (select No if you do not require sponsorship)?", "select", yn, "No"),
        (us, "Will you require sponsorship to be able to work in the US?", "select", yn, "No"),
        (us, "Are you currently authorized to work in the United States (whether as a citizen, permanent resident, or on OPT/CPT)?", "select", yn, "Yes"),
        (us, "Are you a U.S. Citizen? (H-1B and OPT candidates should select No)", "select", yn, "Yes"),
        (us, "Do you have the right to work in the US, or will you need a visa?", "select", yn, "Yes"),
        (us, "Will you now or in the future require sponsorship?", "select",
         ["I am a U.S. citizen or permanent resident and do not need sponsorship", "Visa holder - will not require sponsorship", "I will need sponsorship now or in the future"],
         "I am a U.S. citizen or permanent resident and do not need sponsorship"),
        (us, "Are you legally authorized to work in the United States?", "combobox",
         ["I am authorized to work in the United States for any employer", "I am authorized to work in the United States for my present employer only",
          "I require sponsorship to work in the United States", "I am not authorized to work in the United States"], "I am authorized to work in the United States for any employer"),
        (us, "Gender (you may opt not to answer)", "select", ["Male", "Female", "Decline to self-identify"], "Decline to self-identify"),
    ]
    # a posting abroad (his city on the row, the job in Plovdiv): a label with no place keeps the rules' answer
    abroad = A.Context(ANS, row(location="Plovdiv, BG", city="Toronto, ON", country="", geo="UNKNOWN"))
    cases += [(abroad, "Are you legally authorized to work without sponsorship?", "select", yn, "No"),
              (abroad, "Will you require work authorization?", "radio", yn, "Yes")]
    # a posting abroad named by its code ("Berlin, DE" is not Delaware), and "this country" on one, keep the rules' answer
    berlin = A.Context(ANS, row(location="Berlin, DE", city="Toronto, ON", country="", geo="UNKNOWN"))
    london = A.Context(ANS, row(location="London, United Kingdom", city="New York, NY", country="", geo="OTHER"))
    cases += [(berlin, "Do you currently have the right to work in the country where this role is based?", "select",
               ["Yes, but I will require a visa", "I am authorized to work without sponsorship", "No"], "Yes, but I will require a visa"),
              (london, "Will you require sponsorship to work at Bank of America?", "select", ["I am authorized to work in this country", "I will need sponsorship"], "STOP"),
              (abroad, "I will not require sponsorship to work in the US, and I am authorized to work in this country.", "radio", yn, "No")]
    for ctx, label, kind, options, want in cases:
        got = _decide(ctx, label, kind, ("Yes", "No") if options is None else options)
        assert got == want or (want == "Yes" and got is True) or (want is False and got in (False, "No", "STOP")), (label, options, got, want)
    # never "Not sure" or a need he does not have when the options do not say what answers.yaml says: the form stops instead
    got = _decide(us, "Will you need work authorization to work in the US?", "select", ["Will need CPT/OPT", "Will need H-1B", "Not sure"])
    assert got == "STOP", got


def test_consent_to_future_roles_that_mentions_skills():
    """super{set} (Dec 28): "Do you consent to being considered for future opportunities ... that may align with your skills and
    experience?" stopped the form as a skills question. It is the opt-in to future roles: No when required, left when optional.
    A claim stays a claim."""
    us = A.Context(ANS, row(location="San Francisco, CA", country="US", city="San Francisco, CA"))
    consent = ("Do you consent to being considered for future opportunities at super{set} and its portfolio companies "
               "that may align with your skills and experience?")
    assert _decide(us, consent) == "No"
    assert _decide(us, consent, required=False) == "STOP"
    for claim in ("Do you have 2+ years of experience in Python? Do you agree to a coding test?", "I agree that I have 2+ years of experience in SQL",
                  "Do you agree you're proficient in Java?", "Do you agree that your experience includes SQL and could be applied to future roles at Acme?"):
        assert _decide(us, claim) in ("No", "STOP"), claim
    assert _decide(us, "Do you have experience with SQL?") == "Yes"
    # an agreement the application needs is never turned into a No by a side sentence about future roles, and only a label
    # that is nothing but the opt-in gets the opt-in answer
    assert _decide(us, "Do you agree to our privacy policy? We may also contact you about future roles that match your skills.") != "No"
    for more in ("Do you consent to being considered for future opportunities that match your skills? Selecting No closes your application.",
                 "Do you consent to being considered for future roles and to Acme keeping your application, skills and experience on file?",
                 "Do you agree to be considered for other positions in this internship cohort that match your skills?"):
        assert _decide(us, more) != "No", more
    # options other than a bare Yes and No keep the old answer (an option can carry an opt-out note or a condition)
    for opts in (["Yes, I consent (you may opt out at any time)", "I do not consent"], ["Yes - consider me for other roles", "No - this role only"],
                 ["No objection", "I object"], ["Yes, contact me", "Not sure yet", "Do not contact me"]):
        assert _decide(us, consent, "select", opts) == "STOP", opts
    assert _decide(us, "Do you consent to being considered for other roles at Acme (No withdraws this application) that may align with your "
                       "skills and experience?") != "No"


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
    """The standard eligibility questions get the same answers every time; the last-resort assumption builds only on what is
    saved, and never touches a protected question."""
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
    assert ask("How did you hear about Bevi?", "select", ["LinkedIn", "Indeed", "Referral", "Other"]).value == "Other"
    assert ask("Email", "email", None).value == ANS["identity"]["email"] and ask("Work Email Address", "email", None).value == ANS["identity"]["email"]
    assert ask("Major", "text", None).value == ANS["education"]["major"]
    assert ask("GRE Score", "select", ["N/A", "300-310"]).value == "N/A"
    assert A.assume_default("HISTORY WITH ANDURIL", yn) == "No" and A.assume_default("Are you open to a hybrid schedule?", yn) == "Yes"
    assert A.assume_default("What is your favourite colour?", yn) is None and A.assume_default("Do you have a visa?", ["A", "B"]) is None
    assert A.assume_default("Have you ever been terminated from a job?", yn) is None and A.assume_default("Have you read the job description?", yn) == "Yes"
    assert A.assume_default("Do you have a valid driver's license?", yn) is None and A.assume_default("Were you referred by an employee?", yn) == "No"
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
    assert ask("Years of relevant experience", "select", ["5+ years", "2-4 years", "Less than 2 years"]).value == "Less than 2 years"
    assert la("What is your T-shirt size?", "select", ["S", "M", "L"]) is None   # nothing saved says it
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


def test_apply_one_stops_only_on_a_fact_nothing_saved_answers(monkeypatch):
    """A required open box gets a draft, a required 'Please specify' gets N/A, work status comes from the file, and a
    required question about you that nothing saved answers is left open and named: nothing is guessed."""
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
    fan = by_label["Are you a fan of our cold brew?"]
    assert fan["source"] == "unknown" and not fan["value"], fan
    assert "questions I could not answer" in entry["note"] and "cold brew" in entry["note"], entry["note"]
    assert by_label["Describe your ideal workspace"]["source"] == "draft" and len(by_label["Describe your ideal workspace"]["value"]) > 40
    assert by_label["Please specify"]["value"] == "N/A"
    assert by_label["Are you legally authorized to work in Canada?"]["source"] == "rule"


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
    history = lambda name: ["I am a current employee", "I am a former employee", f"I have never been employed by {name}"]
    assert ask("Lyft Employment History", "select", history("Lyft")).value == "I have never been employed by Lyft"
    assert ask("Uber Employment History", "select", history("Uber")).value == "I am a former employee"   # a past employer, whoever asks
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
    """No waiting line on a board means the bot could take the reply: post a board and try again, else do not ask."""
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


def test_degree_certifications_and_gpa():
    """The BBA with a Computer Science minor, not a double degree; the four certifications and no other; a GPA only where the
    form requires one."""
    from engine.apply import writer
    ctx = A.Context(ANS, row(location="Austin, TX", country="US", city="Austin, TX"))
    ask = lambda label, kind="text", options=None, req=True: A.answer(Field(id="q", label=label, kind=kind, options=list(options or []), required=req), ctx)
    yn = ["Yes", "No"]
    assert ask("Are you pursuing a double degree?", "select", yn).value == "No"
    assert ask("School").value == "Wilfrid Laurier University" and ask("Minor").value == "Computer Science"
    assert ask("What degree are you pursuing?").value == "Bachelor of Business Administration"
    certs = ask("Please list any certifications you hold").value
    assert all(c in certs for c in ("SQL (TestDome)", "Blue Prism RPA Professional", "Google Analytics", "TCPS 2")), certs
    for label, want in (("Are you Google Analytics certified?", "Yes"), ("Are you certified in Blue Prism?", "Yes"), ("Do you have any certifications?", "Yes"),
                        ("Do you have a certification in SQL?", "Yes"), ("Do you hold a CPA?", "No"), ("Are you a licensed CFA charterholder?", "No"),
                        ("Do you have an active PMP certification?", "No"), ("Do you have a Microsoft SQL Server certification?", "No"),
                        ("Do you hold the certifications listed in the job description?", None), ("Are you pursuing the CFA?", None)):
        assert ask(label, "select", yn).value == want, label
    assert ask("GPA", req=False).source == "skip" and not ask("Cumulative GPA (optional)", req=False).value
    assert ask("GPA").value == str(ANS["education"]["gpa_4"]) or ask("GPA").value == str(ANS["education"]["gpa"])
    assert ask("What is your cumulative GPA in percentage?", "select", ["60% to 69%", "80% to 89%"]).value is None   # not saved: not guessed
    for text in [writer.draft(q, row(family="strategy_ops"), ANS) for q in ("Tell us about yourself", "Why should we hire you?")]:
        assert "GPA" not in text and "double degree" not in text.lower(), text


def test_salary():
    """Blank when optional; required: the midpoint of the posted range, Negotiable without one, and a number-only box with
    no range is yours."""
    def ask(label, kind="text", req=True, posting="", options=None):
        ctx = A.Context(ANS, row(location="Austin, TX", country="US", city="Austin, TX"))
        ctx.posting = posting
        return A.answer(Field(id="q", label=label, kind=kind, options=list(options or []), required=req), ctx)
    hourly = "The base pay range for this internship is $28.00 - $36.00 per hour, plus housing."
    yearly = "Compensation: the expected salary range is $80,000 to $100,000 per year."
    assert ask("What are your salary expectations?", req=False, posting=hourly).value in (None, "")
    assert ask("What are your salary expectations?", posting=hourly).value == "$32 per hour"
    assert ask("Desired salary", posting=yearly).value == "$90,000 per year"
    assert ask("Desired salary", "number", posting=yearly).value == "90000"
    assert ask("What are your salary expectations?").value == "Negotiable"
    assert ask("Desired salary", "number").value in (None, "")
    assert ask("What are your salary expectations?", posting="We raised $50M and serve 3,000,000 customers.").value == "Negotiable"


def test_facts_about_you_are_never_assumed():
    """A required question about your history, skills, credentials or home that nothing saved settles: no answer, no guess,
    no paragraph. The same question is answered once its line in answers.yaml is filled in."""
    from engine.apply import run as R
    os.environ["NO_AI"] = "1"
    yn = ["Yes", "No"]
    asks = [("Are you at least 21 years old?", "select", yn), ("Do you have a valid driver's license?", "select", yn),
            ("Have you ever served in the military?", "select", yn), ("Have you ever been fired or asked to resign from a job?", "select", yn),
            ("What languages do you speak fluently?", "text", []), ("Do you have experience with nonprofit work?", "select", yn),
            ("Do you have at least 3 years of experience in body shop repair?", "select", yn), ("What is your favourite colour?", "text", []),
            ("What is your T-shirt size?", "select", ["S", "M", "L"])]
    ctx = A.Context(ANS, row(country="US", city="Austin, TX"))
    decided, _ = R.decide_answers([Field(id=str(i), label=q, kind=k, options=o, required=True) for i, (q, k, o) in enumerate(asks)], ctx, row(), ANS)
    for (q, _, _), (_, a) in zip(asks, decided):
        assert a.value in (None, "", "No") and (a.value != "No" or "3 years" in q), (q, a)
    filled = _with(ANS, **{"standard.over_21": "Yes", "standard.drivers_license": "No", "standard.military_service": "No", "standard.ever_dismissed": "No",
                           "standard.languages": ["English", "French"]})
    ctx = A.Context(filled, row(country="US", city="Austin, TX"))
    got = [A.answer(Field(id="q", label=q, kind=k, options=o, required=True), ctx).value for q, k, o in asks[:5]]
    assert got == ["Yes", "No", "No", "No", "English, French"], got


def test_declining_is_not_self_describing():
    opts = ["Male", "Female", "I prefer to self-describe", "I don't wish to answer"]
    assert forms.match_option("Decline to self-identify", opts) == "I don't wish to answer"
    assert forms.match_option("Decline to self-identify", ["Male", "Female", "I prefer to self-describe"]) is None


def test_paragraphs_only_for_open_questions():
    from engine.apply import writer
    for q in ("Why do you want to work here?", "Tell us about a project you are proud of", "Describe a time you led a team"):
        assert writer.wants_sentences(q, "textarea") and writer.wants_sentences(q, "text"), q
    for q in ("Employer", "Most recent job title", "Who is your current or previous employer?", "How did you hear about us?", "If other, please specify",
              "What is your expected graduation date?", "Please list your certifications", "Who referred you?"):
        assert not writer.wants_sentences(q, "text") and not writer.wants_sentences(q, "textarea"), q


def test_never_submit_companies_are_announced_and_never_opened(monkeypatch):
    """A real run takes every waiting row of a never-submit company off the list before a browser is up: one Telegram
    message with the link each, once. A rehearsal and a row asked for by key open nothing either."""
    from engine.apply import ledger, notify, run as R, tap
    tmp = Path(tempfile.mkdtemp())
    sent = []
    monkeypatch.setattr(ledger, "APPLY", tmp)
    monkeypatch.setattr(tap, "TAPS", tmp / "taps.json")
    monkeypatch.setattr(notify, "send", lambda text, **kw: sent.append((text, kw.get("url"))) or True)
    monkeypatch.setattr(R, "launch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a browser was opened")))
    monkeypatch.setattr(R.verify, "imap_configured", lambda: False)
    for k in ("APPLY_DRY_RUN", "APPLY_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    handed = {"note": "workday: no automatic adapter, and the cloud browser is blocked there; apply by hand with the PDF"}
    queue = [row(key="gh:1", company="Stripe", url="https://stripe.com/jobs/1"), row(key="gh:2", company="Ramp", status="needs_local", url="https://ramp.com/2"),
             row(key="gh:3", company="Coinbase", url="https://coinbase.com/3"), row(key="wd:4", company="Figure", status="needs_you", url="https://figure.ai/4", **handed)]
    ledger.write_queue(queue)
    assert [r["key"] for r in R.pick_rows(R.argparse.Namespace(url=None, key=None, status=None, where="local", tap=True, all=True, dry_run=False, limit=9), ANS)
            if r["key"] == "wd:4"] == [], "a handed-over row of such a company is not taken by the tap run"
    monkeypatch.setattr(sys, "argv", ["run"])
    assert R.main(["--where", "cloud", "--dry-run"]) == 0
    assert [u for t, u in sent if "REHEARSAL" not in t] == [], "a rehearsal announces nothing"
    sent.clear()
    assert R.main(["--where", "cloud"]) == 0
    status = {r["key"]: r["status"] for r in ledger.read_queue()}
    assert status == {"gh:1": "needs_you", "gh:2": "needs_you", "gh:3": "capped", "wd:4": "needs_you"}, status
    assert sorted(u for t, u in sent if "never-submit" in t) == ["https://ramp.com/2", "https://stripe.com/jobs/1"], sent
    sent.clear()
    assert R.main(["--where", "local", "--tap", "--all"]) == 0 and sent == [], "announced once"
    assert R.main(["--where", "local", "--key", "gh:1"]) == 0
    assert next(r for r in ledger.read_queue() if r["key"] == "gh:1")["status"] == "needs_you"


def test_statements_only_to_acknowledge():
    """A required statement whose only option acknowledges it is acknowledged, even when its words made it look like a
    work-status question (AEG's EEO statement says "Company-sponsored educational programs"; AXS and AEG stopped on it).
    Never when the statement has the applicant claim a status answers.yaml does not hold, and never a statement about AI."""
    ctx = A.Context(ANS, row(country="US", location="Los Angeles, CA", city="Los Angeles, CA"))

    def got(label, options, kind="select"):
        a = A.plan([fld(label, kind, options)], ctx)[0][1]
        return a.value, a.source
    aeg = ("Equal Employment Opportunity Statement AEG believes in equal employment opportunities for all, regardless of race, color, "
           "religion, sex, gender, national origin, age, sexual orientation, disability, veteran status, genetic information or any other "
           "legally-protected classification. This policy governs employment and all the Company's terms and conditions of employment, "
           "including recruitment, hiring, promotion, compensation, benefits, Company-sponsored educational programs, and all other aspects "
           "of employment.")
    assert got(aeg, ["Yes, I acknowledge."]) == ("Yes, I acknowledge.", "rule")
    important = ("Important: Candidates must be authorized to work in the United States and provide valid work authorization documentation "
                 "throughout their employment in accordance with U.S. immigration requirements. 4D Molecular Therapeutics welcomes candidates "
                 "who require nonimmigrant visa transfers or extensions; however, the company does not sponsor new nonimmigrant visa status petitions.")
    assert got(important, ["Acknowledged"]) == ("Acknowledged", "rule")
    certify = "I certify that all information I have provided regarding my work authorization and sponsorship needs is true and complete."
    assert got(certify, ["I agree"]) == ("I agree", "rule")
    assert got(aeg, ["Yes, I acknowledge."], "multiselect") == (["Yes, I acknowledge."], "rule")
    # the applicant would claim something answers.yaml does not hold: it stops, as before
    for label in ("I acknowledge that I will require visa sponsorship to work in the United States.",
                  "I acknowledge that I will now or in the future require sponsorship for employment visa status.",
                  "I acknowledge that I am a citizen of the United Kingdom.",
                  "I hold a green card and acknowledge the company's sponsorship policy.",
                  "I have read and acknowledge that if I am not a citizen of the country in which this role is posted and I am currently in "
                  "possession of an expired H1-B visa or expired Greencard, that I am ineligible for the role I am applying for and will not be considered."):
        assert got(label, ["I acknowledge"])[0] is None, label
    # an option that refuses, or more than acknowledging to choose from: not this rule's to pick
    assert A._acknowledged(ctx, fld(important, "select", ["I acknowledge", "I do not acknowledge"]), important) is None
    assert A._acknowledged(ctx, fld(important, "select", ["Yes", "No"]), important) is None
    assert A._acknowledged(ctx, fld(important, "text"), important) is None
    # a statement about AI in the application or the interviews is only the applicant's to answer
    ai = ("Our interview process is designed to evaluate how you think, including your judgment, reasoning, and ability to solve problems "
          "independently. Unless explicitly permitted for a particular exercise, you may not use generative AI tools (e.g., ChatGPT, Claude, or "
          "similar large language models), or any other external assistance during interviews or interview-related assessments. Bridgewater "
          "reserves the right to determine whether unauthorized assistance was used. By selecting \"I Agree\" and continuing, I acknowledge that I "
          "am signing this acknowledgement electronically.")
    assert got(ai, ["I agree"])[0] is None
    waymo = ("To ensure a fair and accurate assessment of each candidate's unique capabilities, Waymo prohibits the use of unauthorized "
             "outside assistance during the interview process. This includes, but is not limited to, artificial intelligence (AI) tools, "
             "generative software, or third-party resources, unless explicitly authorized by the hiring team.")
    assert A._acknowledged(ctx, fld(waymo, "select", ["I acknowledge the above policies"]), waymo) is None
    # the claims it looks for, sentence by sentence
    for sentence, claims in (("I confirm that I am a citizen of the U.S. and need no sponsorship", False),
                             ("I confirm that I will not need sponsorship now or in the future", False),
                             ("I understand that if I am hired, I will be required to provide proof of legal authorization to work", False),
                             ("Wedgewood will provide the federal government with my Form I-9 Employment Eligibility Verification", False),
                             ("I understand that I am not authorized to work in the United States", True),
                             ("I cannot work in the US without a visa", True), ("I do not have work authorization", True)):
        assert A._claims_a_status(ctx, sentence) is claims, sentence


class Patch:
    """What these tests use of pytest's monkeypatch, for `python tests/test_engine.py`."""
    def __init__(self):
        self.back = []

    def setattr(self, obj, name, value):
        self.back.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def setenv(self, name, value):
        self.back.append((None, name, os.environ.get(name)))
        os.environ[name] = value

    def delenv(self, name, raising=True):
        self.back.append((None, name, os.environ.get(name)))
        os.environ.pop(name, None)

    def undo(self):
        for obj, name, old in reversed(self.back):
            if obj is not None:
                setattr(obj, name, old)
            elif old is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = old
        self.back.clear()


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        patch = Patch()
        try:
            t(patch) if "monkeypatch" in inspect.signature(t).parameters else t()
            print(f"ok   {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL {t.__name__}: {e}")
            traceback.print_exc()
        finally:
            patch.undo()
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
