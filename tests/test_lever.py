#!/usr/bin/env python3
"""Lever adapter against the local fixture (no network).

    python3 tests/test_lever.py          # plain run, one Chromium for all tests
    python3 -m pytest tests/test_lever.py

Chromium: APPLY_CHROMIUM (default /opt/pw-browsers/chromium) or Playwright's own when that path is missing.
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.apply.adapters import pick  # noqa: E402
from engine.apply.adapters.lever import Lever  # noqa: E402

FIXTURE = (ROOT / "tests" / "fixtures" / "lever" / "form.html").as_uri()
TMP = ROOT / "tests" / ".tmp"
PDF = ROOT / "out" / "test.pdf"
CHROMIUM = os.environ.get("APPLY_CHROMIUM", "/opt/pw-browsers/chromium")
UUID = "5c6d7e8f-1234-4abc-9def-0123456789ab"
C1, C2, C3, C4 = (f"cards[0a1b2c3d-{n}{n}{n}{n}-4a{n}{n}-8a{n}{n}-{n * 12}]" for n in "1234")   # the fixture's custom-question cards

_pw = _browser = None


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
    a = Lever()
    res = a.open(page, {"url": url, "apply_url": url})
    assert res.ok, res
    return a, page


def by_id(fields):
    return {f.id: f for f in fields}


# ------------------------------------------------------------------ no browser
def test_matches_and_urls():
    m = Lever.matches
    assert m(f"https://jobs.lever.co/acme/{UUID}", "") and m("https://acme.com/careers/apply", "lever") and m(f"https://jobs.eu.lever.co/acme/{UUID}", "")
    assert not m("https://job-boards.greenhouse.io/acme/jobs/1", "greenhouse") and not m("https://jobs.ashbyhq.com/acme/1", "")
    assert pick({"url": f"https://jobs.lever.co/acme/{UUID}"}).name == "lever" and pick({"url": "https://acme.com/x", "ats": "lever"}).name == "lever"
    a = Lever()
    want = f"https://jobs.lever.co/acme/{UUID}/apply"
    assert a.apply_url({"url": f"https://jobs.lever.co/acme/{UUID}"}) == want
    assert a.apply_url({"url": f"https://jobs.lever.co/acme/{UUID}/"}) == want
    assert a.apply_url({"url": f"https://jobs.lever.co/acme/{UUID}/apply"}) == want
    assert a.apply_url({"url": f"https://jobs.lever.co/acme/{UUID}/apply?lever-source=LinkedIn"}) == want
    assert a.apply_url({"url": f"https://jobs.lever.co/acme/{UUID}?lever-origin=applied&lever-source%5B%5D=LinkedIn#top"}) == want
    assert a.apply_url({"url": f"https://jobs.lever.co/acme/{UUID.upper()}"}) == want
    assert a.apply_url({"url": "https://www.acme.com/careers", "board": "acme", "key": f"lv:{UUID}"}) == want
    assert a.apply_url({"url": "", "apply_url": f"https://jobs.lever.co/acme/{UUID}"}) == want
    assert a.apply_url({"url": f"https://jobs.eu.lever.co/acme/{UUID}"}) == f"https://jobs.eu.lever.co/acme/{UUID}/apply"
    assert a.apply_url({"url": FIXTURE, "apply_url": FIXTURE}) == FIXTURE          # fixture urls pass through untouched
    assert a.apply_url({"url": "https://www.acme.com/careers?lever=1"}) == "https://www.acme.com/careers?lever=1"   # no posting id known
    assert a.apply_url({"url": "https://jobs.lever.co/acme"}) == "https://jobs.lever.co/acme"   # the board list is not a posting
    assert Lever.upload_first is True and Lever.name == "lever"


# ------------------------------------------------------------------ fixture
def test_open_and_discovery():
    a, page = opened()
    assert page.locator("#cookie-banner").is_visible() is False, "cookie banner not dismissed"
    assert a.open(page, {"url": FIXTURE}).title == "Strategy Intern"
    assert a.captcha_present(page) is False
    fs = by_id(a.fields(page))
    assert "website" not in fs and "selectedLocation" not in fs and "selected-location" not in fs, "honeypot or hidden input leaked in"
    expect = {   # id: (kind, required, section, label)
        "resume-upload-input": ("file", True, "main", "Resume/CV"), "name": ("text", True, "main", "Full name"),
        "email": ("email", True, "main", "Email"), "phone": ("tel", False, "main", "Current phone"),
        "org": ("text", False, "main", "Current company"), "location-input": ("combobox", True, "main", "Current location"),
        "urls[LinkedIn]": ("text", False, "main", "LinkedIn URL"), "urls[Twitter]": ("text", False, "main", "Twitter URL"),
        "urls[GitHub]": ("text", False, "main", "GitHub URL"), "urls[Portfolio]": ("text", False, "main", "Portfolio URL"),
        "urls[Other]": ("text", False, "main", "Other website"),
        C1 + "[field0]": ("radio", True, "main", "Are you legally authorized to work in Canada?"),
        C1 + "[field1]": ("select", True, "main", "Will you now or in the future require sponsorship for employment visa status?"),
        C2 + "[field0]": ("radio", True, "main", "Are you currently enrolled as a full-time student?"),
        C2 + "[field1]": ("text", True, "main", "School"),
        C2 + "[field2]": ("select", True, "main", "Graduation month"), C2 + "[field3]": ("select", True, "main", "Graduation year"),
        C3 + "[field0]": ("number", False, "main", "How many years of relevant work experience do you have?"),
        C3 + "[field1]": ("date", False, "main", "Earliest start date"),
        C3 + "[field2]": ("multiselect", False, "main", "Which areas are you most interested in? (Select all that apply)"),
        C3 + "[field3]": ("textarea", False, "main", "Why do you want to join Test Co?"),
        C4 + "[field0]": ("select", False, "main", "How did you hear about this role?"),
        "cover-letter-upload-input": ("file", False, "main", "Cover letter"), "comments": ("textarea", False, "main", "Additional information"),
        "eeo[gender]": ("select", False, "eeo", "Gender"), "eeo[race]": ("select", False, "eeo", "Race"),
        "eeo[hispanic]": ("select", False, "eeo", "Hispanic/Latino"), "eeo[veteran]": ("select", False, "eeo", "Veteran status"),
        "eeo[disability]": ("select", False, "eeo", "Disability status"),
        "consent[marketing]": ("checkbox", True, "main", "I agree to the privacy policy and consent to Test Co storing and processing my application data."),
    }
    assert set(fs) == set(expect), f"ids differ: extra={set(fs) - set(expect)} missing={set(expect) - set(fs)}"
    for fid, (kind, req, sec, label) in expect.items():
        f = fs[fid]
        assert (f.kind, f.required, f.section, f.label) == (kind, req, sec, label), f"{fid}: {(f.kind, f.required, f.section, f.label)}"
        assert f.locator is not None and "✱" not in f.label
    assert fs[C1 + "[field0]"].options == ["Yes", "No"] and fs[C2 + "[field0]"].options == ["Yes", "No"]
    assert fs[C1 + "[field1]"].options == ["Yes", "No"], "the 'Select...' placeholder must not be an option"
    assert fs[C2 + "[field2]"].options[0] == "January" and len(fs[C2 + "[field2]"].options) == 12
    assert fs[C2 + "[field3]"].options == ["2025", "2026", "2027", "2028", "2029", "2030"]
    assert fs[C3 + "[field2]"].options == ["Strategy", "Operations", "Finance", "Product"] and not fs[C3 + "[field2]"].raw.get("combo")
    assert fs[C4 + "[field0]"].options == ["LinkedIn", "Company careers page", "Referral", "Job board", "Other"]
    assert fs["eeo[gender]"].options == ["Male", "Female", "Non-binary", "Decline to self identify"]
    assert fs["eeo[veteran]"].options[0] == "I am not a protected veteran" and len(fs["eeo[disability]"].options) == 3 and len(fs["eeo[race]"].options) == 8
    assert fs["location-input"].options == [] and fs["location-input"].raw.get("lever_location"), "the typeahead reports no options until typed"
    assert fs["consent[marketing]"].options == [] and fs["name"].options == []
    assert fs[C2 + "[field1]"].help == "The school you are currently attending." and fs["name"].help == ""
    assert page.locator(".dropdown-container.open").count() == 0, "a menu was left open"
    assert [f.id for f in a.fields(page)][:3] == ["resume-upload-input", "name", "email"], "document order"
    page.close()


def test_fill_each_kind():
    a, page = opened()
    fs = by_id(a.fields(page))
    a.fill(page, fs["name"], "Test Applicant"); assert page.input_value("input[name=name]") == "Test Applicant"
    a.fill(page, fs["name"], "Retest Applicant"); assert page.input_value("input[name=name]") == "Retest Applicant", "fill must replace, not append"
    a.fill(page, fs["email"], "test.applicant.dryrun@example.com"); assert page.input_value("input[name=email]") == "test.applicant.dryrun@example.com"
    a.fill(page, fs["phone"], "555-010-0100"); assert page.input_value("input[name=phone]") == "555-010-0100"
    a.fill(page, fs["org"], "Test Co"); assert page.input_value("input[name=org]") == "Test Co"
    a.fill(page, fs["urls[LinkedIn]"], "https://www.linkedin.com/in/test-applicant"); assert page.input_value('input[name="urls[LinkedIn]"]') == "https://www.linkedin.com/in/test-applicant"
    assert page.input_value('input[name="urls[Twitter]"]') == "", "the other link inputs stay empty"
    a.fill(page, fs[C3 + "[field3]"], "Line one.\nLine two."); assert page.input_value(f'textarea[name="{C3}[field3]"]') == "Line one.\nLine two."
    a.fill(page, fs["comments"], "Nothing else."); assert page.input_value("textarea[name=comments]") == "Nothing else."
    a.fill(page, fs[C3 + "[field0]"], "3"); assert page.input_value(f'input[name="{C3}[field0]"]') == "3"
    a.fill(page, fs[C3 + "[field1]"], "May 03, 2027"); assert page.input_value(f'input[name="{C3}[field1]"]') == "2027-05-03"
    a.fill(page, fs[C3 + "[field1]"], "2027-05-04"); assert page.input_value(f'input[name="{C3}[field1]"]') == "2027-05-04"
    # native selects whose first option is "Select..."
    sel = lambda name: page.locator(f'select[name="{name}"]').evaluate("el => el.options[el.selectedIndex].text")  # noqa: E731
    a.fill(page, fs[C1 + "[field1]"], "no"); assert sel(C1 + "[field1]") == "No"
    a.fill(page, fs[C1 + "[field1]"], "Yes"); assert sel(C1 + "[field1]") == "Yes", "re-fill must replace the choice"
    a.fill(page, fs[C2 + "[field2]"], "Dec"); assert sel(C2 + "[field2]") == "December"
    a.fill(page, fs[C2 + "[field3]"], "2027"); assert sel(C2 + "[field3]") == "2027"
    a.fill(page, fs[C4 + "[field0]"], "Company careers page"); assert sel(C4 + "[field0]") == "Company careers page"
    a.fill(page, fs["eeo[gender]"], "Decline to self-identify"); assert sel("eeo[gender]") == "Decline to self identify"
    a.fill(page, fs["eeo[veteran]"], "I am not a protected veteran"); assert sel("eeo[veteran]") == "I am not a protected veteran"
    a.fill(page, fs["eeo[disability]"], "Prefer not to say"); assert sel("eeo[disability]") == "I don't wish to answer"
    a.fill(page, fs["eeo[hispanic]"], "No"); assert sel("eeo[hispanic]") == "No"
    # radio groups: yes / no, re-fill moves the choice
    radio = lambda name, v: page.is_checked(f'input[type=radio][name="{name}"][value="{v}"]')  # noqa: E731
    a.fill(page, fs[C1 + "[field0]"], "yes"); assert radio(C1 + "[field0]", "Yes") and not radio(C1 + "[field0]", "No")
    a.fill(page, fs[C1 + "[field0]"], "No"); assert radio(C1 + "[field0]", "No") and not radio(C1 + "[field0]", "Yes")
    a.fill(page, fs[C2 + "[field0]"], True); assert radio(C2 + "[field0]", "Yes")
    # checkbox group: a list, then a bare string replaces the set
    boxes = lambda: [b.is_checked() for b in page.locator(f'input[type=checkbox][name="{C3}[field2]"]').all()]  # noqa: E731
    a.fill(page, fs[C3 + "[field2]"], ["Strategy", "Finance"]); assert boxes() == [True, False, True, False]
    a.fill(page, fs[C3 + "[field2]"], "Product"); assert boxes() == [False, False, False, True]
    # single consent checkbox
    a.fill(page, fs["consent[marketing]"], True); assert page.is_checked('input[name="consent[marketing]"]')
    a.fill(page, fs["consent[marketing]"], False); assert not page.is_checked('input[name="consent[marketing]"]')
    # location typeahead: picks from ul.dropdown-results (first-word fallback), keeps plain text when the list has nothing
    a.fill(page, fs["location-input"], "Toronto, ON")
    assert page.input_value("#location-input") == "Toronto, Ontario, Canada" and "Toronto, Ontario, Canada" in page.input_value("#selected-location")
    a.fill(page, fs["location-input"], "Waterloo, Ontario, Canada"); assert page.input_value("#location-input") == "Waterloo, Ontario, Canada"
    a.fill(page, fs["location-input"], "Atlantis"); assert page.input_value("#location-input") == "Atlantis" and page.input_value("#selected-location") == ""
    assert page.locator(".dropdown-container.open").count() == 0, "the typeahead list was left open"
    # verification failures raise without leaking the value
    for fid, bad in ((C1 + "[field1]", "Maybe"), (C1 + "[field0]", "Perhaps"), (C3 + "[field2]", ["Marketing"]), (C2 + "[field2]", "Yesterday")):
        try:
            a.fill(page, fs[fid], bad)
        except RuntimeError as e:
            assert str(bad) not in str(e) and "Marketing" not in str(e), "field values must not leak into error messages"
        else:
            raise AssertionError(f"{fid}: filling an impossible value did not raise")
    page.close()


def test_upload_resume():
    a, page = opened()
    assert page.input_value("input[name=name]") == ""
    a.upload_resume(page, pdf())
    assert page.locator(".resume-upload-container .filename").inner_text() == "test.pdf"
    assert page.locator(".resume-upload-status").inner_text() == "", "returned while still uploading"
    assert page.evaluate("() => document.getElementById('resume-upload-input').files.length") == 1
    assert page.evaluate("() => document.getElementById('cover-letter-upload-input').files.length") == 0, "the cover letter input must stay empty"
    assert page.input_value("input[name=name]") == "Parsed Candidate", "upload_first: Lever autofills from the parsed resume"
    fs = by_id(a.fields(page))
    a.fill(page, fs["name"], "Test Applicant"); assert page.input_value("input[name=name]") == "Test Applicant", "the fill overwrites the parsed guess"
    page.close()


def test_captcha_present():
    a, page = opened()
    assert a.captcha_present(page) is False, "the invisible reCAPTCHA badge must not count"
    assert a.captcha_present(page) is False
    page.close()
    a, page = opened(FIXTURE + "?captcha=1")   # the fixture adds a visible hCaptcha widget above the submit button
    assert page.locator(".h-captcha iframe").is_visible()
    assert a.captcha_present(page) is True
    assert len(a.fields(page)) == 30, "the captcha widget must not become a field"
    page.close()


def _fill_required(a, page, fs, skip=()):
    for fid, v in (("name", "Test Applicant"), ("email", "test.applicant.dryrun@example.com"), ("location-input", "Toronto, ON"),
                   (C1 + "[field0]", "Yes"), (C1 + "[field1]", "No"), (C2 + "[field0]", "Yes"), (C2 + "[field1]", "Wilfrid Laurier University"),
                   (C2 + "[field2]", "December"), (C2 + "[field3]", "2027"), ("consent[marketing]", True)):
        if fid not in skip:
            a.fill(page, fs[fid], v)


def test_submit_missing_required():
    a, page = opened()
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs, skip=("name", "consent[marketing]"))
    a.upload_resume(page, pdf())
    page.fill("input[name=name]", "")   # the parser autofilled it; make the required field empty again
    assert a.validation_errors(page) == [], "no errors before submit"
    assert a.submit(page, dry_run=True).ok is False and page.locator("form#application-form").count() == 1, "dry run must not press submit"
    r = a.submit(page)
    assert r.ok is False and "This field is required" in r.message and r.message.startswith("Full name:"), r
    errs = a.validation_errors(page)
    assert any(e.startswith("Full name:") for e in errs) and any(e.startswith("Privacy consent:") for e in errs), errs
    assert not any(e.startswith(("Email", "Resume", "School", "Current location")) for e in errs), errs
    assert page.locator("form#application-form").count() == 1 and not page.url.endswith("/thanks")
    # the person fixes both and the same adapter instance submits
    a.fill(page, fs["name"], "Test Applicant"); a.fill(page, fs["consent[marketing]"], True)
    r = a.submit(page)
    assert r.ok is True, r
    page.close()


def test_submit_ok():
    a, page = opened()
    fs = by_id(a.fields(page))
    a.upload_resume(page, pdf())
    _fill_required(a, page, fs)
    r = a.submit(page)
    assert r.ok is True and "Application submitted" in r.message and "Thank you for applying" in r.message, r
    assert page.locator("form#application-form").count() == 0 and page.url.endswith(f"#/testco/{UUID}/thanks")
    assert a.validation_errors(page) == []
    page.close()


def test_closed_not_found_no_form():
    TMP.mkdir(parents=True, exist_ok=True)
    cases = {"closed": "<h2>Strategy Intern</h2><p>This job is no longer accepting applications.</p>",
             "closed2": "<h2>Oops</h2><p>This posting is no longer available.</p>",
             "not_found": "<h1>404</h1><p>Sorry, we couldn't find that page.</p>",
             "no_form": "<h2>Strategy Intern</h2><p>Read about the role. Apply on our own site.</p>"}
    a = Lever()
    for reason, body in cases.items():
        p = TMP / f"lv_{reason}.html"
        p.write_text(f"<!DOCTYPE html><html><head><title>Test Co - Strategy Intern</title></head><body>{body}</body></html>")
        page = browser().new_page()
        res = a.open(page, {"url": p.as_uri(), "apply_url": p.as_uri()})
        assert (res.ok, res.reason) == (False, reason.rstrip("2")), (reason, res)
        page.close()


# ------------------------------------------------------------------ variant.html: a second Lever page with other DOM choices
VARIANT = (ROOT / "tests" / "fixtures" / "lever" / "variant.html").as_uri()
V_ANSWERS = (("name", "Test Applicant"), ("email", "test.applicant.dryrun@example.com"), ("phone", "+1 416 555 0100"),
             ("location-input", "Toronto, ON"), ("urls[LinkedIn]", "https://www.linkedin.com/in/test-applicant"),
             ("cards[c1][field0]", "No"), ("cards[c2][field0]", "Yes"), ("cards[c3][field0]", "No"),
             ("cards[c4][field0]", "Wilfrid Laurier University"), ("cards[c5][field0]", "December"), ("cards[c5][field1]", "2027"),
             ("cards[c6][field0]", ["Corporate Strategy", "Finance & Analytics"]), ("cards[c7][field0]", "I like the work."),
             ("cards[c8][field0]", "LinkedIn"), ("eeo[disability]", "I do not want to answer"), ("consent[marketing]", True))


def _variant(flags: str = ""):
    return opened(VARIANT + (f"#{flags}" if flags else ""))


def _fill_variant(a, page, fs, skip=()):
    for fid, v in V_ANSWERS:
        if fid not in skip:
            a.fill(page, fs[fid], v)


def test_variant_discovery():
    a, page = _variant("cookie=none")
    fs = by_id(a.fields(page))
    want = {"cover-letter-input": ("file", False), "resume-upload-input": ("file", True), "name": ("text", True), "email": ("email", True),
            "phone": ("tel", False), "location-input": ("combobox", True), "org": ("text", False), "urls[LinkedIn]": ("text", False),
            "cards[c1][field0]": ("radio", True), "cards[c2][field0]": ("select", True), "cards[c3][field0]": ("radio", True),
            "cards[c4][field0]": ("text", True), "cards[c5][field0]": ("select", True), "cards[c5][field1]": ("select", True),
            "cards[c6][field0]": ("multiselect", False), "cards[c7][field0]": ("textarea", True), "cards[c8][field0]": ("select", False),
            "eeo[gender]": ("select", False), "eeo[race]": ("select", False), "eeo[veteran]": ("select", False),
            "eeo[disability]": ("radio", False), "consent[marketing]": ("checkbox", False)}
    for fid, (kind, req) in want.items():
        assert fid in fs, (fid, sorted(fs))
        assert (fs[fid].kind, fs[fid].required) == (kind, req), (fid, fs[fid].kind, fs[fid].required)
    assert fs["urls[LinkedIn]"].label == "LinkedIn URL" and fs["urls[GitHub]"].label == "GitHub URL", "a links row keeps its own label"
    assert fs["cards[c4][field0]"].label.startswith("School / University")
    assert fs["location-input"].raw.get("lever_location"), "an ARIA combobox location still takes free text"
    assert not any("hp" in k or "website_url" in k or k in ("q", "nl-email", "frequency") for k in fs), sorted(fs)
    assert not any("leave this field blank" in f.label.lower() for f in fs.values()), "honeypot listed"
    assert {fs[k].section for k in fs if k.startswith("eeo[")} == {"eeo"}
    assert any("Hispanic or Latino" == o for o in fs["eeo[race]"].options)
    assert fs["cards[c6][field0]"].options == ["Corporate Strategy", "Business Operations", "Finance & Analytics"]
    page.close()


def test_variant_upload_fill_submit_ok():
    import time
    a, page = _variant()   # default: a OneTrust banner over the bottom of the page
    fs = by_id(a.fields(page))
    t = time.time()
    a.upload_resume(page, pdf())
    assert time.time() - t < 6, f"a hidden spinner must not stall the upload ({time.time() - t:.1f}s)"
    assert page.locator("#resume-upload-input").evaluate("e => e.files.length") == 1
    assert page.locator("#cover-letter-input").evaluate("e => e.files.length") == 0
    _fill_variant(a, page, fs)
    assert page.locator("#location-input").input_value().startswith("Toronto")
    r = a.submit(page)
    assert r.ok is True and "Application submitted" in r.message, r
    page.close()


def test_variant_location_free_text():
    a, page = _variant("cookie=none")
    fs = by_id(a.fields(page))
    a.fill(page, fs["location-input"], "Montreal, QC")   # the typeahead offers nothing: the typed text stays
    assert page.locator("#location-input").input_value() == "Montreal, QC"
    page.close()


def test_variant_no_false_success_on_intro_thanks():
    a, page = _variant("cookie=none,intro=thanks")
    assert "Thank you for your interest" in page.inner_text("body")
    fs = by_id(a.fields(page))
    a.upload_resume(page, pdf())
    _fill_variant(a, page, fs, skip=("consent[marketing]",))
    r = a.submit(page)
    assert r.ok is False and "privacy notice" in r.message, r
    assert page.locator("form#application-form").count() == 1
    page.close()


def test_variant_resubmit_reports_errors_fast():
    import time
    a, page = _variant("cookie=none")
    fs = by_id(a.fields(page))
    a.upload_resume(page, pdf())
    _fill_variant(a, page, fs, skip=("cards[c4][field0]",))   # the aria-required School left empty
    r1 = a.submit(page)
    assert r1.ok is False and "School" in r1.message, r1
    t = time.time()
    r2 = a.submit(page)
    assert r2.ok is False and "School" in r2.message and time.time() - t < 6, (r2, time.time() - t)
    assert any(e.startswith("School") for e in a.validation_errors(page))
    a.fill(page, fs["cards[c4][field0]"], "Wilfrid Laurier University")
    r3 = a.submit(page)
    assert r3.ok is True, r3
    page.close()


def test_variant_cookie_walls_and_late_banners():
    a, page = _variant("cookie=cookiebot,wall=1")   # Cookiebot "Allow all cookies" with a backdrop over the whole page
    assert a.open(page, {"url": page.url, "apply_url": page.url}).ok
    assert page.locator("#CybotCookiebotDialog").is_visible() is False, "the cookie wall must be dismissed by open()"
    fs = by_id(a.fields(page))
    a.upload_resume(page, pdf())
    _fill_variant(a, page, fs)
    assert a.submit(page).ok is True
    page.close()
    a, page = _variant("cookie=late")   # the banner arrives 2.5 s after load, after open() returned
    fs = by_id(a.fields(page))
    page.wait_for_selector("#onetrust-banner-sdk", state="visible", timeout=6000)
    a.upload_resume(page, pdf())
    _fill_variant(a, page, fs)
    r = a.submit(page)
    assert r.ok is True and "Application submitted" in r.message, r
    page.close()


def test_variant_captcha():
    a, page = _variant("cookie=none")
    assert page.locator(".grecaptcha-badge").count() >= 1
    assert a.captcha_present(page) is False, "the invisible reCAPTCHA badge is not a challenge"
    page.close()
    a, page = _variant("cookie=none,captcha=visible")
    assert page.locator(".g-recaptcha iframe").is_visible()
    assert a.captcha_present(page) is True
    assert not any("captcha" in f.id.lower() for f in a.fields(page))
    page.close()


def test_variant_urls_and_closed_pages():
    a, want = Lever(), f"https://jobs.lever.co/acme/{UUID}/apply"
    assert a.apply_url({"url": f"https://jobs.lever.co/acme/{UUID}/thanks"}) == want
    assert a.apply_url({"url": f"http://jobs.lever.co/acme/{UUID}"}) == want
    assert a.apply_url({"url": f"http://jobs.eu.lever.co/acme/{UUID}/apply?x=1"}) == f"https://jobs.eu.lever.co/acme/{UUID}/apply"
    TMP.mkdir(parents=True, exist_ok=True)
    p = TMP / "lv_closed_mix.html"
    p.write_text("<!DOCTYPE html><html><body><h2>Sorry, we couldn't find an open role here.</h2>"
                 "<p>The position you are looking for has been filled.</p></body></html>")
    page = browser().new_page()
    res = a.open(page, {"url": p.as_uri(), "apply_url": p.as_uri()})
    assert (res.ok, res.reason) == (False, "closed"), res
    page.close()


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]

if __name__ == "__main__":
    failed = 0
    order = ["test_matches_and_urls", "test_open_and_discovery", "test_fill_each_kind", "test_upload_resume", "test_captcha_present",
             "test_submit_missing_required", "test_submit_ok", "test_closed_not_found_no_form",
             "test_variant_discovery", "test_variant_upload_fill_submit_ok", "test_variant_location_free_text",
             "test_variant_no_false_success_on_intro_thanks", "test_variant_resubmit_reports_errors_fast",
             "test_variant_cookie_walls_and_late_banners", "test_variant_captcha", "test_variant_urls_and_closed_pages"]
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
