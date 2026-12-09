#!/usr/bin/env python3
"""Ashby adapter against the local fixture (no network).

    python3 tests/test_ashby.py          # plain run, one Chromium for all tests
    python3 -m pytest tests/test_ashby.py

Chromium: APPLY_CHROMIUM (default /opt/pw-browsers/chromium) or Playwright's own when that path is missing.
"""
from __future__ import annotations

import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.apply.adapters.ashby import Ashby  # noqa: E402

FIXTURE = (ROOT / "tests" / "fixtures" / "ashby" / "form.html").as_uri()
TMP = ROOT / "tests" / ".tmp"
PDF = ROOT / "out" / "test.pdf"
CHROMIUM = os.environ.get("APPLY_CHROMIUM", "/opt/pw-browsers/chromium")
JID = "8f2c1d4e-6b7a-4c3d-9e0f-1a2b3c4d5e6f"

_pw = _browser = None


def Q(n: int) -> str:
    """The fixture's custom-question ids (UUIDs, as on the real form)."""
    return f"5c6d7e8f-9a0b-4c1d-8e2f-3a4b5c6d7e{n:02d}"


def browser():
    global _pw, _browser
    if _browser is None:
        from playwright.sync_api import sync_playwright
        _pw = sync_playwright().start()
        kw = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
        if os.path.exists(CHROMIUM):
            kw["executable_path"] = CHROMIUM
        _browser = _pw.chromium.launch(**kw)
    return _browser


def pdf() -> str:
    if not PDF.exists():
        PDF.parent.mkdir(parents=True, exist_ok=True)
        PDF.write_bytes(b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")
    return str(PDF)


def opened(url: str = FIXTURE):
    page = browser().new_page()
    page.set_default_timeout(15000)
    a = Ashby()
    res = a.open(page, {"url": url, "apply_url": url})
    assert res.ok, res
    return a, page


def by_id(fields):
    return {f.id: f for f in fields}


# ------------------------------------------------------------------ no browser
def test_matches_and_urls():
    m = Ashby.matches
    assert m(f"https://jobs.ashbyhq.com/acme/{JID}", "") and m("https://acme.com/jobs/1", "ashby")
    assert not m("https://jobs.lever.co/acme/1", "lever") and not m("https://job-boards.greenhouse.io/acme/jobs/1", "greenhouse")
    a = Ashby()
    hosted = f"https://jobs.ashbyhq.com/acme/{JID}/application"
    assert a.apply_url({"url": f"https://jobs.ashbyhq.com/acme/{JID}"}) == hosted
    assert a.apply_url({"url": hosted}) == hosted
    assert a.apply_url({"url": f"https://jobs.ashbyhq.com/acme/{JID}?utm_source=linkedin"}) == hosted
    assert a.apply_url({"url": "https://www.acme.com/careers", "board": "acme", "key": f"ab:{JID}"}) == hosted
    assert a.apply_url({"url": f"https://www.acme.com/careers?ashby_jid={JID}", "board": "acme"}) == hosted
    assert a.apply_url({"url": f"https://jobs.ashbyhq.com/Acme/{JID.upper()}"}) == f"https://jobs.ashbyhq.com/Acme/{JID}/application"
    assert a.apply_url({"url": FIXTURE, "apply_url": FIXTURE}) == FIXTURE          # fixture urls pass through untouched
    assert a.apply_url({"url": f"https://www.acme.com/careers?ashby_jid={JID}"}) == f"https://www.acme.com/careers?ashby_jid={JID}"  # no board known
    assert a._embed_url({"url": hosted}) == ""
    assert Ashby.upload_first is True


# ------------------------------------------------------------------ hosted form fixture
def test_open_and_discovery():
    a, page = opened()
    assert page.locator("#cookie-consent").count() == 0, "cookie dialog not dismissed"
    assert a.open(page, {"url": FIXTURE}).title == "Strategy Intern"
    assert a.captcha_present(page) is False
    fields = a.fields(page)
    fs = by_id(fields)
    assert "_ashby_hp" not in fs, "honeypot leaked in"
    expect = {   # id: (kind, required, section, label)
        "_systemfield_resume": ("file", True, "main", "Resume"),
        "_systemfield_name": ("text", True, "main", "Name"), "_systemfield_email": ("email", True, "main", "Email"),
        "_systemfield_phone": ("tel", False, "main", "Phone"), "_systemfield_location": ("combobox", False, "main", "Location"),
        Q(1): ("text", False, "main", "LinkedIn Profile"),
        Q(2): ("combobox", True, "main", "Are you currently enrolled in a degree program?"),
        Q(3): ("textarea", False, "main", "Anything else you would like us to know?"),
        Q(4): ("multiselect", True, "main", "Which work arrangements are you open to?"),
        Q(5): ("radio", True, "main", "Are you legally authorized to work in Canada?"),
        Q(6): ("radio", True, "main", "Will you now or in the future require sponsorship for employment visa status?"),
        Q(11): ("radio", True, "main", "Are you able to start in May 2027?"),
        Q(7): ("combobox", True, "main", "Expected graduation month"), Q(8): ("combobox", True, "main", "Expected graduation year"),
        Q(12): ("date", False, "main", "Available start date"), Q(9): ("text", True, "main", "School"),
        Q(10): ("combobox", False, "main", "How did you hear about this job?"), Q(13): ("file", False, "main", "Cover Letter"),
        "_systemfield_eeoc_gender": ("combobox", False, "eeo", "Gender"),
        "_systemfield_eeoc_hispanic": ("combobox", False, "eeo", "Are you Hispanic/Latino?"),
        "_systemfield_eeoc_veteran": ("combobox", False, "eeo", "Veteran Status"),
        "_systemfield_eeoc_disability": ("combobox", False, "eeo", "Disability Status"),
        Q(14): ("checkbox", True, "main", "I consent to Test Co storing my application data for up to 12 months."),
    }
    assert set(fs) == set(expect), f"ids differ: extra={set(fs) - set(expect)} missing={set(expect) - set(fs)}"
    for fid, (kind, req, sec, label) in expect.items():
        f = fs[fid]
        assert (f.kind, f.required, f.section, f.label) == (kind, req, sec, label), f"{fid}: {(f.kind, f.required, f.section, f.label)}"
        assert f.locator is not None
    assert fs[Q(2)].options == ["Yes", "No"]
    assert fs[Q(4)].options == ["Remote", "Hybrid", "On-site", "No preference"] and not fs[Q(4)].raw.get("combo")
    assert fs[Q(5)].options == ["Yes", "No"] and fs[Q(5)].raw.get("yesno") and fs[Q(6)].options == ["Yes", "No"]
    assert fs[Q(11)].options == ["Yes", "No"] and not fs[Q(11)].raw.get("yesno"), "real radio inputs go through the generic scan"
    assert fs[Q(7)].options[0] == "January" and len(fs[Q(7)].options) == 12
    assert fs[Q(8)].options == ["2025", "2026", "2027", "2028", "2029"]
    assert fs[Q(10)].options == ["LinkedIn", "Company careers page", "Referral", "University career centre", "Other"]
    assert fs["_systemfield_eeoc_gender"].options == ["Male", "Female", "Non-binary", "Decline to self-identify"]
    assert fs["_systemfield_eeoc_veteran"].options[0] == "I am not a protected veteran" and len(fs["_systemfield_eeoc_disability"].options) == 3
    assert fs["_systemfield_location"].options == [], "the typeahead must report no options until typed"
    assert fs[Q(14)].options == [] and fs[Q(3)].help == "A few sentences are plenty."
    assert page.locator("[role=listbox]").count() == 0, "a menu was left open"
    ids = [f.id for f in fields]
    assert ids[:5] == ["_systemfield_resume", "_systemfield_name", "_systemfield_email", "_systemfield_phone", "_systemfield_location"], ids
    assert ids.index(Q(4)) < ids.index(Q(5)) < ids.index(Q(6)) < ids.index(Q(11)) < ids.index(Q(7)), "Yes/No buttons must sit in document order"
    assert ids[-1] == Q(14)
    page.close()


def test_fill_each_kind():
    a, page = opened()
    fs = by_id(a.fields(page))
    a.fill(page, fs["_systemfield_name"], "Test"); assert page.input_value("#_systemfield_name") == "Test"
    a.fill(page, fs["_systemfield_name"], "Test Applicant"); assert page.input_value("#_systemfield_name") == "Test Applicant", "fill must replace, not append"
    a.fill(page, fs["_systemfield_email"], "test.applicant.dryrun@example.com"); assert page.input_value("#_systemfield_email") == "test.applicant.dryrun@example.com"
    a.fill(page, fs["_systemfield_phone"], "555-010-0100"); assert page.input_value("#_systemfield_phone") == "555-010-0100"
    a.fill(page, fs[Q(1)], "https://www.linkedin.com/in/test-applicant"); assert page.input_value(f'[id="{Q(1)}"]') == "https://www.linkedin.com/in/test-applicant"
    a.fill(page, fs[Q(3)], "Line one.\nLine two."); assert page.input_value(f'[id="{Q(3)}"]') == "Line one.\nLine two."
    a.fill(page, fs[Q(9)], "Wilfrid Laurier University"); assert page.input_value(f'[id="{Q(9)}"]') == "Wilfrid Laurier University"
    a.fill(page, fs[Q(12)], "May 03, 2027"); assert page.input_value(f'[id="{Q(12)}"]') == "2027-05-03"
    a.fill(page, fs[Q(12)], "2027-05-04"); assert page.input_value(f'[id="{Q(12)}"]') == "2027-05-04"
    # custom dropdowns (options rendered in the portal outside the form)
    a.fill(page, fs[Q(2)], "yes"); assert page.input_value(f'[id="{Q(2)}"]') == "Yes" and page.input_value(f'input[name="{Q(2)}"]') == "Yes"
    a.fill(page, fs[Q(2)], "No"); assert page.input_value(f'input[name="{Q(2)}"]') == "No", "re-fill must replace the choice"
    a.fill(page, fs[Q(7)], "Dec"); assert page.input_value(f'input[name="{Q(7)}"]') == "December"
    a.fill(page, fs[Q(8)], "2027"); assert page.input_value(f'input[name="{Q(8)}"]') == "2027"
    a.fill(page, fs[Q(10)], "Company careers page"); assert page.input_value(f'input[name="{Q(10)}"]') == "Company careers page"
    a.fill(page, fs["_systemfield_eeoc_gender"], "Decline to self-identify"); assert page.input_value('input[name="_systemfield_eeoc_gender"]') == "Decline to self-identify"
    a.fill(page, fs["_systemfield_eeoc_veteran"], "I am not a protected veteran"); assert page.input_value('input[name="_systemfield_eeoc_veteran"]') == "I am not a protected veteran"
    a.fill(page, fs["_systemfield_eeoc_disability"], "Prefer not to say"); assert page.input_value('input[name="_systemfield_eeoc_disability"]') == "I don't wish to answer"
    # the location typeahead only answers after typing
    a.fill(page, fs["_systemfield_location"], "Toronto, ON")
    assert page.input_value("#_systemfield_location") == "Toronto, Ontario, Canada" and page.get_attribute("#_systemfield_location", "data-selected") == "Toronto, Ontario, Canada"
    # checkbox group: a list, then a bare string replaces it
    a.fill(page, fs[Q(4)], ["Remote", "Hybrid"])
    assert [b.is_checked() for b in page.locator(f'input[name="{Q(4)}"]').all()] == [True, True, False, False]
    a.fill(page, fs[Q(4)], "No preference")
    assert [b.is_checked() for b in page.locator(f'input[name="{Q(4)}"]').all()] == [False, False, False, True]
    # Yes / No segmented buttons: aria-pressed and the hidden value follow the click; re-fill switches
    a.fill(page, fs[Q(5)], "Yes")
    assert page.locator(f'[id="{Q(5)}"] button[aria-pressed="true"]').inner_text() == "Yes" and page.input_value(f'input[name="{Q(5)}"]') == "true"
    a.fill(page, fs[Q(5)], "no")
    assert page.locator(f'[id="{Q(5)}"] button[aria-pressed="true"]').inner_text() == "No" and page.input_value(f'input[name="{Q(5)}"]') == "false"
    a.fill(page, fs[Q(6)], False); assert page.locator(f'[id="{Q(6)}"] button[aria-pressed="true"]').inner_text() == "No"
    a.fill(page, fs[Q(6)], "No"); assert page.locator(f'[id="{Q(6)}"] button[aria-pressed="true"]').count() == 1, "re-fill of the same answer must not toggle"
    # real radio inputs
    a.fill(page, fs[Q(11)], "yes"); assert page.is_checked(f'input[name="{Q(11)}"][value="yes"]')
    a.fill(page, fs[Q(11)], "No"); assert page.is_checked(f'input[name="{Q(11)}"][value="no"]')
    # consent checkbox
    a.fill(page, fs[Q(14)], True); assert page.is_checked(f'[id="{Q(14)}"]')
    a.fill(page, fs[Q(14)], False); assert not page.is_checked(f'[id="{Q(14)}"]')
    # verification failures raise, without the value in the message
    for fid, bad in ((Q(2), "Maybe"), ("_systemfield_location", "Atlantis"), (Q(5), "Maybe"), (Q(4), "Underwater")):
        try:
            a.fill(page, fs[fid], bad)
        except RuntimeError as e:
            assert bad not in str(e), "field values must not leak into error messages"
        else:
            raise AssertionError(f"{fid}: filling an impossible value did not raise")
    assert page.locator("[role=listbox]").count() == 0, "a menu was left open after a failed fill"
    page.close()


def test_upload_resume():
    a, page = opened()
    a.upload_resume(page, pdf())
    assert page.locator("#_systemfield_resume-name .ashby-application-form-file-name-text").inner_text() == "test.pdf"
    assert page.locator("#_systemfield_resume-status").inner_text() == "", "returned while still uploading"
    assert page.evaluate("() => document.getElementById('_systemfield_resume').files.length") == 1
    assert page.evaluate(f"() => document.getElementById('{Q(13)}').files.length") == 0, "the cover letter input must stay empty"
    # the autofill box prefilled name / email / LinkedIn from the resume; a later fill overwrites that
    assert page.locator("#autofill-notice").is_visible() and page.input_value("#_systemfield_name") == "Resume Applicant"
    fs = by_id(a.fields(page))
    a.fill(page, fs["_systemfield_name"], "Test Applicant"); assert page.input_value("#_systemfield_name") == "Test Applicant"
    a.fill(page, fs["_systemfield_email"], "test.applicant.dryrun@example.com"); assert page.input_value("#_systemfield_email") == "test.applicant.dryrun@example.com"
    page.close()


def test_captcha_present():
    a, page = opened()
    assert a.captcha_present(page) is False, "the invisible badge must not count"
    page.close()
    a, page = opened(FIXTURE + "#captcha")
    assert page.locator(".h-captcha iframe").is_visible() and a.captcha_present(page) is True
    page.close()


def _fill_required(a, page, fs, skip=()):
    for fid, v in (("_systemfield_name", "Test Applicant"), ("_systemfield_email", "test.applicant.dryrun@example.com"),
                   (Q(2), "Yes"), (Q(4), ["Hybrid"]), (Q(5), "Yes"), (Q(6), "No"), (Q(11), "Yes"), (Q(7), "December"),
                   (Q(8), "2027"), (Q(9), "Wilfrid Laurier University"), (Q(14), True)):
        if fid not in skip:
            a.fill(page, fs[fid], v)


def test_submit_missing_required():
    a, page = opened()
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs, skip=(Q(9), Q(6)))
    a.upload_resume(page, pdf())
    assert a.validation_errors(page) == [], "no errors before submit"
    assert a.submit(page, dry_run=True).ok is False and page.locator("#ashby-application-form").count() == 1, "dry run must not press submit"
    r = a.submit(page)
    assert r.ok is False and "This field is required" in r.message, r
    errs = a.validation_errors(page)
    assert any(e.startswith("School:") for e in errs), errs
    assert any(e.startswith("Will you now or in the future require sponsorship") for e in errs), errs
    assert len(errs) == 2 and not any(e.startswith("Name") for e in errs), errs
    assert page.locator("#ashby-application-form").count() == 1
    page.close()


def test_submit_ok():
    a, page = opened()
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs)
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    assert page.locator("#ashby-application-form").count() == 0 and page.locator(".ashby-application-form-success").count() == 1
    assert a.validation_errors(page) == []
    page.close()


def test_closed_not_found_no_form():
    TMP.mkdir(parents=True, exist_ok=True)
    cases = [("closed", "<h1>Strategy Intern</h1><p>This job is no longer available.</p>"),
             ("closed", "<h1>Strategy Intern</h1><p>Sorry, this job has been archived.</p>"),
             ("not_found", "<h1>Job not found</h1><p>The job you're looking for doesn't exist or has been removed.</p>"),
             ("not_found", "<h1>Hmm</h1><p>We can't find that posting.</p>"),
             ("no_form", "<h1>Strategy Intern</h1><nav><a>Overview</a></nav><p>Read about the role. The Application tab is missing.</p>")]
    a = Ashby()
    for i, (reason, body) in enumerate(cases):
        p = TMP / f"ab_{reason}_{i}.html"
        p.write_text(f"<!DOCTYPE html><html><body>{body}</body></html>")
        page = browser().new_page()
        res = a.open(page, {"url": p.as_uri(), "apply_url": p.as_uri()})
        assert (res.ok, res.reason) == (False, reason), (reason, res)
        page.close()


# ------------------------------------------------------------------ variant.html: a second, differently built Ashby form
VARIANT = (ROOT / "tests" / "fixtures" / "ashby" / "variant.html").as_uri()
V_HEAR, V_SCHOOL, V_GRAD = "d4e5f6a7-3333-4333-8333-000000000004", "e5f6a7b8-4444-4444-8444-000000000005", "f6a7b8c9-5555-4555-8555-000000000006"
V_SPONS, V_TEAMS, V_ESSAY = "c3d4e5f6-2222-4222-8222-000000000003", "a7b8c9d0-6666-4666-8666-000000000007", "b8c9d0e1-7777-4777-8777-000000000008"
V_CONSENT, V_COVER = "d0e1f2a3-9999-4999-8999-000000000010", "c9d0e1f2-8888-4888-8888-000000000009"
V_CA, V_US, V_HISP = "are_you_authorized_to_work_in_canada", "are_you_authorized_to_work_in_the_united_states", "are_you_hispanic_latino"
V_PRESSED = """() => [...document.querySelectorAll('[data-q]')].map(g => g.dataset.q + '=' +
  ((g.querySelector('[aria-pressed="true"]') || {}).textContent || '-'))"""


def _v_fill_all(a, page, fs, skip=()):
    vals = [("_systemfield_email", "test.applicant.dryrun@example.com"), ("_systemfield_name", "Test Applicant"),
            ("_systemfield_phone", "+1 555 010 0100"), ("_systemfield_location", "Toronto, ON"), (V_CA, "Yes"), (V_US, "No"),
            (V_SPONS, "No"), (V_HEAR, "LinkedIn"), (V_SCHOOL, "Wilfrid Laurier University"), (V_GRAD, "Dec 2027"),
            (V_TEAMS, ["Strategy", "Finance"]), (V_ESSAY, "A short answer."), ("eeo-gender", "Decline to self-identify"),
            (V_HISP, "Decline to self-identify"), ("eeo-veteran", "I don't wish to answer"), (V_CONSENT, True)]
    for fid, v in vals:
        if fid not in skip:
            a.fill(page, fs[fid], v)


def test_variant_discovery():
    a, page = opened(VARIANT)
    assert a._check(page).title == "Strategy Intern (Summer 2027)"
    assert page.locator("#cookie-consent-banner").count() == 0, "the cookie banner present at load is dismissed"
    fl = a.fields(page)
    fs = by_id(fl)
    expect = {"_systemfield_email": ("email", True), "_systemfield_name": ("text", True), "a1b2c3d4-0000-4000-8000-000000000001": ("text", False),
              "_systemfield_phone": ("tel", True), "_systemfield_location": ("combobox", True), "b7e1c0de-1111-4111-8111-000000000002": ("text", False),
              "_systemfield_resume": ("file", True), V_CA: ("radio", True), V_US: ("radio", True), V_SPONS: ("radio", True),
              V_HEAR: ("combobox", True), V_SCHOOL: ("combobox", True), V_GRAD: ("date", True), V_TEAMS: ("multiselect", True),
              V_ESSAY: ("textarea", True), V_COVER: ("file", False), "eeo-gender": ("combobox", False), V_HISP: ("radio", False),
              "eeo-veteran": ("combobox", False), "eeo-disability": ("combobox", False), V_CONSENT: ("checkbox", True)}
    assert set(fs) == set(expect), f"ids differ: extra={set(fs) - set(expect)} missing={set(expect) - set(fs)}"
    for fid, (kind, req) in expect.items():
        assert (fs[fid].kind, fs[fid].required) == (kind, req), (fid, fs[fid].kind, fs[fid].required)
    assert [f.id for f in fl][:3] == ["_systemfield_email", "_systemfield_name", "a1b2c3d4-0000-4000-8000-000000000001"], "document order"
    assert fs["a1b2c3d4-0000-4000-8000-000000000001"].label == "Preferred first name"
    assert fs[V_CA].label == "Are you authorized to work in Canada?" and fs[V_US].label == "Are you authorized to work in the United States?"
    assert fs[V_HISP].options == ["Yes", "No", "Decline to self-identify"] and fs[V_HISP].section == "eeo"
    assert fs[V_HEAR].options == ["LinkedIn", "Company website", "Employee referral", "University career centre", "Other"]
    assert fs["eeo-gender"].section == fs["eeo-veteran"].section == "eeo" and len(fs["eeo-disability"].options) == 3
    assert fs[V_TEAMS].options == ["Strategy", "Operations", "Finance", "Product"]
    assert not any(f.id in ("company_website_hp", "fax_hp", "newsletter-email") or f.label == "Application" for f in fl), "honeypots / newsletter / autofill box"
    page.close()


def test_variant_fill_conditional_yesno():
    """Canada=Yes inserts a follow-up Yes/No above the US question: later groups must still get their own answers."""
    a, page = opened(VARIANT)
    fs = by_id(a.fields(page))
    a.fill(page, fs[V_CA], "Yes")
    assert page.locator("#q-ca-followup").count() == 1
    a.fill(page, fs[V_US], "No")
    a.fill(page, fs[V_HISP], "Decline to self-identify")
    assert page.evaluate(V_PRESSED) == ["ca=Yes", "ca2=-", "us=No", "hisp=Decline to self-identify"], page.evaluate(V_PRESSED)
    a.fill(page, fs[V_CA], "No")   # the follow-up disappears again; US keeps its answer
    assert page.locator("#q-ca-followup").count() == 0 and page.evaluate(V_PRESSED) == ["ca=No", "us=No", "hisp=Decline to self-identify"]
    a.fill(page, fs[V_HEAR], "LinkedIn")
    assert page.locator(f'[id="{V_HEAR}"]').inner_text() == "LinkedIn"
    a.fill(page, fs[V_SCHOOL], "Wilfrid Laurier University")
    assert page.input_value(f'[id="{V_SCHOOL}"]') == "Wilfrid Laurier University"
    a.fill(page, fs[V_GRAD], "Dec 2027")
    assert page.input_value(f'[id="{V_GRAD}"]').startswith("2027-12")
    a.fill(page, fs[V_TEAMS], ["Strategy", "Finance"])
    assert page.evaluate(f"() => [...document.querySelectorAll('input[name=\"{V_TEAMS}\"]:checked')].map(e => e.value)") == ["Strategy", "Finance"]
    try:
        a.fill(page, fs[V_US], "Maybe")
        raise AssertionError("an answer that matches no button must raise")
    except RuntimeError:
        pass
    page.close()


def test_variant_upload_and_captcha():
    a, page = opened(VARIANT)
    t0 = time.time()
    a.upload_resume(page, pdf())
    assert time.time() - t0 < 8, "the word 'processing' in the job text must not stall the upload"
    assert page.evaluate("() => document.getElementById('_systemfield_resume').files.length") == 1
    assert page.evaluate("() => document.querySelector('._autofillInput_3m1p0_20').files.length") == 1, "autofill box used (upload_first)"
    assert page.evaluate(f"() => document.getElementById('{V_COVER}').files.length") == 0, "the cover letter input must stay empty"
    assert page.locator("._fileName_6g7h8_9").first.inner_text() == "test.pdf"
    assert a.captcha_present(page) is False, "the invisible reCAPTCHA badge must not count"
    page.close()
    a, page = opened(VARIANT + "#captcha=visible")
    assert a.captcha_present(page) is True
    page.close()


def test_variant_submit_ok_late_banner():
    a, page = opened(VARIANT)
    fs = by_id(a.fields(page))
    a.upload_resume(page, pdf())
    _v_fill_all(a, page, fs)
    page.evaluate("""() => { const d = document.createElement('div'); d.id = 'cookie-consent-banner'; d.setAttribute('role', 'dialog');
      d.innerHTML = '<p>We use cookies.</p><button type="button" onclick="this.parentElement.remove()">Allow all cookies</button>';
      document.body.appendChild(d); }""")   # a banner that loads after open(), over the submit button
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    assert page.locator(".ashby-application-form-success-container").count() == 1 and a.validation_errors(page) == []
    page.close()


def test_variant_submit_missing_required():
    a, page = opened(VARIANT)
    fs = by_id(a.fields(page))
    a.upload_resume(page, pdf())   # leaves the autofill box's "Autofilled from test.pdf" line visible: not a confirmation
    _v_fill_all(a, page, fs, skip=(V_CONSENT, V_US))
    r = a.submit(page)
    assert r.ok is False, r
    errs = a.validation_errors(page)
    assert any(e.startswith("Are you authorized to work in the United States?: This field is required") for e in errs), errs
    assert any(e.startswith("I agree to Northwind Labs") and "privacy notice to continue" in e for e in errs), errs
    assert len(errs) == 2 and "privacy notice" in r.message, (r, errs)
    assert page.locator(".ashby-application-form-success-container").count() == 0
    page.close()


def test_variant_closed_not_found_no_tab():
    TMP.mkdir(parents=True, exist_ok=True)
    cases = [("closed", "<h1>Strategy Intern</h1><p>This job is no longer available.</p>"),
             ("not_found", "<h1>Job not found</h1><p>The job you are looking for was not found.</p>"),
             ("no_form", "<h1 class='ashby-job-posting-heading'>Strategy Intern</h1><div><a>Overview</a></div><p>Natural language processing.</p>")]
    a = Ashby()
    for i, (reason, body) in enumerate(cases):
        p = TMP / f"ab_variant_{reason}_{i}.html"
        p.write_text(f"<!DOCTYPE html><html><body>{body}</body></html>")
        page = browser().new_page()
        res = a.open(page, {"url": p.as_uri(), "apply_url": p.as_uri()})
        assert (res.ok, res.reason) == (False, reason), (reason, res)
        page.close()


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]

LIVE_BITS = """<!doctype html><html><body><div class="_jobPostingForm_1dcj3_404 ashby-application-form-container">
<div class="_section_1dcj3_86 ashby-application-form-section-container">
<div class="_fieldEntry_1jxsh_28 ashby-application-form-field-entry"><label class="_heading_f7cvd_52 _required_f7cvd_91 ashby-application-form-question-title" for="_systemfield_name">Legal Name</label>
<input id="_systemfield_name" type="text" class="ashby-application-form-input-text"></div>
<div class="_fieldEntry_1jxsh_28 ashby-application-form-field-entry"><label class="_heading_f7cvd_52 _required_f7cvd_91 ashby-application-form-question-title" for="ph1">Phone</label>
<input placeholder="1-415-555-1234..." id="ph1" type="tel" class="ashby-application-form-input-text">
<div class="_phoneNumberConsentLegalText_q1pga_1 ashby-application-form-texting-consent-description"><div class="_consentBody_q1pga_8"><div><p>Check <strong>Yes</strong> or <strong>No</strong> to indicate your agreement to receive text message updates via SMS and/or WhatsApp from Test Co regarding your job application.</p></div>
<ul class="_consentRadioGroupList_q1pga_13"><li class="_consentRadioGroupItem_q1pga_22"><p class="_consentRadioGroupItemLabel_q1pga_28">SMS</p><div class="_container_1rwuy_1 _consentRadioGroup_q1pga_13"><label class="_label_1rwuy_6"><input class="_radio_1rwuy_12" type="radio" name="smsConsent" value="given"><div class="_consentRadioLabel_q1pga_38"><div><p><strong>Yes</strong> - I consent to receiving SMS text messages</p></div></div></label><label class="_label_1rwuy_6"><input class="_radio_1rwuy_12" type="radio" name="smsConsent" value="notGiven"><div class="_consentRadioLabel_q1pga_38"><div><p><strong>No</strong> - I do not consent to receiving SMS text messages</p></div></div></label></div></li>
<li class="_consentRadioGroupItem_q1pga_22"><p class="_consentRadioGroupItemLabel_q1pga_28">WhatsApp</p><div class="_container_1rwuy_1 _consentRadioGroup_q1pga_13"><label class="_label_1rwuy_6"><input class="_radio_1rwuy_12" type="radio" name="whatsAppConsent" value="given"><div class="_consentRadioLabel_q1pga_38"><div><p><strong>Yes</strong> - I consent to receiving WhatsApp messages</p></div></div></label><label class="_label_1rwuy_6"><input class="_radio_1rwuy_12" type="radio" name="whatsAppConsent" value="notGiven"><div class="_consentRadioLabel_q1pga_38"><div><p><strong>No</strong> - I do not consent to receiving WhatsApp messages</p></div></div></label></div></li></ul></div></div>
<fieldset class="_container_1258i_28 _fieldEntry_1jxsh_28 ashby-application-form-input-checkbox-group"><label class="_heading_f7cvd_52 _required_f7cvd_91 ashby-application-form-question-title" for="grp1">What is your preferred start date?</label>
<div class="_option_1258i_34 ashby-application-form-input-checkbox-group-option"><span class="ashby-application-form-input-checkbox-group-option-checkbox"><svg height="1em" viewBox="0 0 512 512"></svg><input type="checkbox" id="cb0" name="Monday, January 11th" style="opacity:0;width:24px;height:24px"></span><label for="cb0" class="ashby-application-form-input-checkbox-group-option-label">Monday, January 11th</label></div>
<div class="_option_1258i_34 ashby-application-form-input-checkbox-group-option"><span class="ashby-application-form-input-checkbox-group-option-checkbox"><svg height="1em" viewBox="0 0 512 512"></svg><input type="checkbox" id="cb1" name="Monday, February 8th" style="opacity:0;width:24px;height:24px"></span><label for="cb1" class="ashby-application-form-input-checkbox-group-option-label">Monday, February 8th</label></div>
<div class="_option_1258i_34 ashby-application-form-input-checkbox-group-option"><span class="ashby-application-form-input-checkbox-group-option-checkbox"><svg height="1em" viewBox="0 0 512 512"></svg><input type="checkbox" id="cb2" name="None of these work" style="opacity:0;width:24px;height:24px"></span><label for="cb2" class="ashby-application-form-input-checkbox-group-option-label">None of these work</label></div></fieldset>
<div class="_fieldEntry_1jxsh_28 ashby-application-form-field-entry"><label class="_heading_f7cvd_52 _required_f7cvd_91 ashby-application-form-question-title" for="yn2">Your first six weeks include a paid training program. Are you able to commit to the full program?&nbsp;</label>
<div class="_container_1svni_28 _yesno_1jxsh_149 ashby-application-form-input-yesno"><button class="ashby-application-form-input-yesno-option" aria-pressed="false" data-option="yes">Yes</button><button class="ashby-application-form-input-yesno-option" aria-pressed="false" data-option="no">No</button><input type="checkbox" class="_input_1svni_78" tabindex="-1" name="yn2" style="display:none"></div></div>
<button class="_button_zyh3g_28 _primary_zyh3g_97 _submitButton_1dcj3_413 ashby-application-form-submit-button"><span>Submit Application</span></button>
</div></div>
<script>document.querySelectorAll('.ashby-application-form-input-yesno').forEach(g => g.querySelectorAll('button').forEach(b => b.addEventListener('click', () => { g.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', 'false')); b.setAttribute('aria-pressed', 'true'); })));</script>
</body></html>"""


def test_live_markup_dec_2026():
    """Markup seen on jobs.ashbyhq.com in Dec 2026: no <form>, required marked only by a label class, checkbox groups whose
    option wrappers carry a '-group-option' class, and a texting-consent Yes/No that shares the Phone field's entry."""
    TMP.mkdir(parents=True, exist_ok=True)
    path = TMP / "ashby_live_bits.html"
    path.write_text(LIVE_BITS)
    a, page = opened(path.as_uri())
    fs = a.fields(page)
    by_label = {f.label[:40]: f for f in fs}
    assert "Legal Name" in by_label and by_label["Legal Name"].required
    phone = by_label["Phone"]
    assert phone.kind == "tel" and phone.required
    sms = next(f for f in fs if f.kind == "radio" and f.label == "SMS")
    wa = next(f for f in fs if f.kind == "radio" and f.label == "WhatsApp")
    assert sms.options == ["Yes - I consent to receiving SMS text messages", "No - I do not consent to receiving SMS text messages"], sms.options
    assert len(wa.options) == 2 and not any(f.label == "Phone" and f.kind != "tel" for f in fs), "the consent rows must not take the Phone label"
    grp = next(f for f in fs if f.kind == "multiselect")
    assert grp.label == "What is your preferred start date?" and grp.required, grp
    assert grp.options == ["Monday, January 11th", "Monday, February 8th", "None of these work"]
    assert not any(f.kind == "checkbox" and "Monday" in f.label for f in fs), "an option must not become a field of its own"
    commit = next(f for f in fs if f.raw.get("yesno") and "commit" in f.label)
    assert commit.required
    a.fill(page, grp, ["Monday, February 8th"])
    assert page.locator("#cb1").is_checked() and not page.locator("#cb0").is_checked()
    a.fill(page, sms, "No")
    assert page.locator('input[name="smsConsent"][value="notGiven"]').is_checked() and not page.locator('input[name="whatsAppConsent"]').first.is_checked()
    a.fill(page, commit, "Yes")
    page.close()


if __name__ == "__main__":
    failed = 0
    order = ["test_matches_and_urls", "test_open_and_discovery", "test_fill_each_kind", "test_upload_resume", "test_captcha_present",
             "test_submit_missing_required", "test_submit_ok", "test_closed_not_found_no_form",
             "test_variant_discovery", "test_variant_fill_conditional_yesno", "test_variant_upload_and_captcha",
             "test_variant_submit_ok_late_banner", "test_variant_submit_missing_required", "test_variant_closed_not_found_no_tab",
             "test_live_markup_dec_2026"]
    for name in order:
        try:
            globals()[name]()
            print(f"PASS {name}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}\n{traceback.format_exc()}")
    if _browser is not None:
        _browser.close()
        _pw.stop()
    print(f"{len(order) - failed}/{len(order)} passed")
    sys.exit(1 if failed else 0)

