#!/usr/bin/env python3
"""Greenhouse adapter against the local fixtures (no network).

    python3 tests/test_greenhouse.py          # plain run, one Chromium for all tests
    python3 -m pytest tests/test_greenhouse.py

Chromium: APPLY_CHROMIUM (default /opt/pw-browsers/chromium) or Playwright's own when that path is missing.
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.apply.adapters.greenhouse import Greenhouse  # noqa: E402

FIXTURE = (ROOT / "tests" / "fixtures" / "greenhouse" / "form.html").as_uri()
LEGACY = (ROOT / "tests" / "fixtures" / "greenhouse" / "legacy.html").as_uri()
TMP = ROOT / "tests" / ".tmp"
PDF = ROOT / "out" / "test.pdf"
CHROMIUM = os.environ.get("APPLY_CHROMIUM", "/opt/pw-browsers/chromium")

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
    a = Greenhouse()
    res = a.open(page, {"url": url, "apply_url": url})
    assert res.ok, res
    return a, page


def by_id(fields):
    return {f.id: f for f in fields}


# ------------------------------------------------------------------ no browser
def test_matches_and_urls():
    m = Greenhouse.matches
    assert m("https://job-boards.greenhouse.io/acme/jobs/123", "") and m("https://www.acme.com/careers?gh_jid=123", "")
    assert m("https://acme.com/jobs/1", "greenhouse") and not m("https://jobs.lever.co/acme/1", "lever")
    a = Greenhouse()
    hosted = "https://job-boards.greenhouse.io/acme/jobs/4001"
    assert a.apply_url({"url": "https://boards.greenhouse.io/acme/jobs/4001"}) == hosted
    assert a.apply_url({"url": "https://job-boards.greenhouse.io/acme/jobs/4001?gh_src=abc"}) == hosted
    assert a.apply_url({"url": "https://www.acme.com/careers/job?gh_jid=4001", "board": "acme"}) == hosted
    assert a.apply_url({"url": "https://www.acme.com/careers", "board": "acme", "key": "gh:4001"}) == hosted
    assert a.apply_url({"url": "https://boards.greenhouse.io/embed/job_app?for=acme&token=4001"}) == hosted
    assert a.apply_url({"url": "https://boards.greenhouse.io/embed/job_app?token=4001&for=acme"}) == hosted
    assert a.apply_url({"url": "https://job-boards.eu.greenhouse.io/acme/jobs/4001"}) == "https://job-boards.eu.greenhouse.io/acme/jobs/4001"
    assert a._embed_url({"url": hosted}) == "https://boards.greenhouse.io/embed/job_app?for=acme&token=4001"
    assert a.apply_url({"url": FIXTURE, "apply_url": FIXTURE}) == FIXTURE          # fixture urls pass through untouched
    assert a.apply_url({"url": "https://www.acme.com/careers?gh_jid=4001"}) == "https://www.acme.com/careers?gh_jid=4001"  # no board known
    assert Greenhouse.upload_first is False


# ------------------------------------------------------------------ hosted (new) board fixture
def test_open_and_discovery():
    a, page = opened()
    assert page.locator("#onetrust-banner-sdk").count() == 0, "cookie banner not dismissed"
    assert a.open(page, {"url": FIXTURE}).title == "Strategy Intern"
    assert a.captcha_present(page) is False
    fs = by_id(a.fields(page))
    assert "website_url" not in fs and "job-search" not in fs and "search" not in " ".join(fs), "honeypot or search box leaked in"
    expect = {   # id: (kind, required, section, label)
        "first_name": ("text", True, "main", "First Name"), "last_name": ("text", True, "main", "Last Name"),
        "email": ("email", True, "main", "Email"), "phone": ("tel", False, "main", "Phone"),
        "candidate-location": ("combobox", True, "main", "Location (City)"), "resume": ("file", True, "main", "Resume/CV"),
        "cover_letter": ("file", False, "main", "Cover Letter"), "question_10000001": ("text", False, "main", "LinkedIn Profile"),
        "question_10000002": ("combobox", True, "main", "Are you currently enrolled in a degree program?"),
        "question_10000003": ("textarea", False, "main", "Anything else you would like us to know?"),
        "question_10000004": ("multiselect", True, "main", "Which work arrangements are you open to? (Select all that apply)"),
        "question_10000005": ("combobox", True, "main", "Are you legally authorized to work in Canada?"),
        "question_10000006": ("combobox", True, "main", "Will you now or in the future require sponsorship for employment visa status?"),
        "question_10000007": ("combobox", True, "main", "Expected graduation month"), "question_10000008": ("combobox", True, "main", "Expected graduation year"),
        "question_10000009": ("combobox", False, "main", "How did you hear about this job?"),
        "school--0": ("combobox", True, "main", "School"), "degree--0": ("combobox", False, "main", "Degree"), "discipline--0": ("combobox", False, "main", "Discipline"),
        "start-month--0": ("text", False, "main", "Start Date Month"), "start-year--0": ("text", False, "main", "Start Date Year"),
        "end-month--0": ("text", False, "main", "End Date Month"), "end-year--0": ("text", False, "main", "End Date Year"),
        "gender": ("combobox", False, "eeo", "Gender"), "hispanic_ethnicity": ("combobox", False, "eeo", "Are you Hispanic/Latino?"),
        "veteran_status": ("combobox", False, "eeo", "Veteran Status"), "disability_status": ("combobox", False, "eeo", "Disability Status"),
        "demographic_question_55501": ("combobox", False, "demographic", "Do you identify as a member of the 2SLGBTQ+ community?"),
        "question_10000010": ("checkbox", True, "main", "I consent to Test Co storing my application data for up to 12 months."),
    }
    assert set(fs) == set(expect), f"ids differ: extra={set(fs) - set(expect)} missing={set(expect) - set(fs)}"
    for fid, (kind, req, sec, label) in expect.items():
        f = fs[fid]
        assert (f.kind, f.required, f.section, f.label) == (kind, req, sec, label), f"{fid}: {(f.kind, f.required, f.section, f.label)}"
        assert f.locator is not None
    assert fs["question_10000002"].options == ["Yes", "No"]
    assert fs["question_10000004"].options == ["Remote", "Hybrid", "On-site", "No preference"] and fs["question_10000004"].raw.get("combo")
    assert fs["question_10000007"].options[0] == "January" and len(fs["question_10000007"].options) == 12
    assert fs["question_10000008"].options == ["2025", "2026", "2027", "2028", "2029"]
    assert fs["question_10000009"].options == ["LinkedIn", "Company careers page", "Referral", "University career centre", "Other"]
    assert fs["gender"].options == ["Male", "Female", "Decline To Self Identify"]
    assert fs["veteran_status"].options[0] == "I am not a protected veteran" and len(fs["disability_status"].options) == 3
    assert fs["candidate-location"].options == [] and fs["school--0"].options == [], "typeaheads must report no options until typed"
    assert fs["question_10000010"].options == []
    assert fs["resume"].help.startswith("Accepted file types") and fs["question_10000003"].help == "A few sentences are plenty."
    assert page.locator(".select__menu").count() == 0 and page.locator("[role=listbox]:visible").count() == 0, "a menu was left open"
    assert [f.id for f in a.fields(page)][:3] == ["first_name", "last_name", "email"], "document order"
    page.close()


def test_fill_each_kind():
    a, page = opened()
    fs = by_id(a.fields(page))
    a.fill(page, fs["first_name"], "Test"); assert page.input_value("#first_name") == "Test"
    a.fill(page, fs["first_name"], "Retest"); assert page.input_value("#first_name") == "Retest", "fill must replace, not append"
    a.fill(page, fs["email"], "test.applicant.dryrun@example.com"); assert page.input_value("#email") == "test.applicant.dryrun@example.com"
    a.fill(page, fs["phone"], "555-010-0100"); assert page.input_value("#phone") == "555-010-0100"
    a.fill(page, fs["question_10000003"], "Line one.\nLine two."); assert page.input_value("#question_10000003") == "Line one.\nLine two."
    a.fill(page, fs["start-month--0"], "09"); assert page.input_value("#start-month--0") == "09"
    # react-select with a known option list
    a.fill(page, fs["question_10000002"], "yes"); assert page.locator("[data-select=question_10000002] .select__single-value").inner_text() == "Yes"
    a.fill(page, fs["question_10000002"], "No"); assert page.input_value("input[name=question_10000002]") == "No", "re-fill must replace the choice"
    a.fill(page, fs["question_10000007"], "Dec"); assert page.input_value("input[name=question_10000007]") == "December"
    a.fill(page, fs["gender"], "Decline to self-identify"); assert page.input_value("input[name=gender]") == "Decline To Self Identify"
    a.fill(page, fs["veteran_status"], "I am not a protected veteran"); assert page.input_value("input[name=veteran_status]") == "I am not a protected veteran"
    a.fill(page, fs["disability_status"], "I do not want to answer"); assert page.input_value("input[name=disability_status]") == "I do not want to answer"
    # typeahead that only answers after typing (school), and one that needs the first-word fallback (location)
    a.fill(page, fs["school--0"], "Wilfrid Laurier University"); assert page.input_value("input[name=school--0]") == "Wilfrid Laurier University"
    a.fill(page, fs["candidate-location"], "Toronto, ON")
    assert page.input_value("#candidate-location") == "Toronto, Ontario, Canada" and page.get_attribute("#candidate-location", "data-selected") == "Toronto, Ontario, Canada"
    # multi react-select: a list, and a bare string
    a.fill(page, fs["question_10000004"], ["Remote", "Hybrid"])
    assert page.locator("[data-select=question_10000004] .select__multi-value__label").all_inner_texts() == ["Remote", "Hybrid"]
    a.fill(page, fs["question_10000004"], "No preference")
    assert "No preference" in page.locator("[data-select=question_10000004] .select__multi-value__label").all_inner_texts()
    # single checkbox
    a.fill(page, fs["question_10000010"], True); assert page.is_checked("#question_10000010")
    a.fill(page, fs["question_10000010"], False); assert not page.is_checked("#question_10000010")
    # verification failures raise
    for fid, bad in (("question_10000002", "Maybe"), ("candidate-location", "Atlantis"), ("school--0", "Hogwarts")):
        try:
            a.fill(page, fs[fid], bad)
        except RuntimeError as e:
            assert bad not in str(e), "field values must not leak into error messages"
        else:
            raise AssertionError(f"{fid}: filling an impossible value did not raise")
    assert page.locator(".select__menu").count() == 0, "a menu was left open after a failed fill"
    page.close()


def test_upload_resume():
    a, page = opened()
    a.upload_resume(page, pdf())
    assert page.locator("#resume-filename .file-upload__name").inner_text() == "test.pdf"
    assert page.locator("#resume-status").inner_text() == "", "returned while still uploading"
    assert page.evaluate("() => document.getElementById('resume').files.length") == 1
    assert page.evaluate("() => document.getElementById('cover_letter').files.length") == 0, "the cover letter input must stay empty"
    page.close()


def test_upload_cover_letter():
    a, page = opened()
    assert a.upload_cover(page, pdf(), only_required=True) is False, "an optional cover letter stays empty"
    assert page.evaluate("() => document.getElementById('cover_letter').files.length") == 0
    assert a.upload_cover(page, pdf(), only_required=False) is True
    assert page.evaluate("() => document.getElementById('cover_letter').files.length") == 1
    page.close()


def test_captcha_present():
    a, page = opened()
    assert a.captcha_present(page) is False, "the invisible badge must not count"
    page.evaluate("() => document.getElementById('recaptcha-challenge').classList.add('recaptcha-challenge--open')")
    assert a.captcha_present(page) is True
    page.evaluate("() => document.getElementById('recaptcha-challenge').classList.remove('recaptcha-challenge--open')")
    assert a.captcha_present(page) is False
    page.close()


def _fill_required(a, page, fs, skip=()):
    for fid, v in (("first_name", "Test"), ("last_name", "Applicant"), ("email", "test.applicant.dryrun@example.com"),
                   ("candidate-location", "Toronto, ON"), ("question_10000002", "Yes"), ("question_10000004", ["Hybrid"]),
                   ("question_10000005", "Yes"), ("question_10000006", "No"), ("question_10000007", "December"),
                   ("question_10000008", "2027"), ("school--0", "Wilfrid Laurier University"), ("question_10000010", True)):
        if fid not in skip:
            a.fill(page, fs[fid], v)


def test_submit_missing_required():
    a, page = opened()
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs, skip=("last_name", "question_10000010"))
    a.upload_resume(page, pdf())
    assert a.validation_errors(page) == [], "no errors before submit"
    assert a.submit(page, dry_run=True).ok is False and page.locator("form#application-form").count() == 1, "dry run must not press submit"
    r = a.submit(page)
    assert r.ok is False and "This field is required" in r.message, r
    errs = a.validation_errors(page)
    assert any(e.startswith("Last Name:") for e in errs) and any(e.startswith("I consent") for e in errs), errs
    assert not any(e.startswith("First Name") for e in errs), errs
    assert page.locator("form#application-form").count() == 1
    page.close()


def test_submit_ok():
    a, page = opened()
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs)
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    assert page.locator("form#application-form").count() == 0 and page.url.endswith("#/confirmation")
    assert a.validation_errors(page) == []
    page.close()


def test_closed_not_found_no_form():
    TMP.mkdir(parents=True, exist_ok=True)
    cases = {"closed": "<h1>Oops</h1><p>The job you are looking for is no longer open.</p>",
             "not_found": "<h1>404</h1><p>Sorry, the page you were looking for could not be found.</p>",
             "no_form": "<h1>Strategy Intern</h1><p>Read about the role. Apply on our own site.</p>"}
    a = Greenhouse()
    for reason, body in cases.items():
        p = TMP / f"gh_{reason}.html"
        p.write_text(f"<!DOCTYPE html><html><body>{body}</body></html>")
        page = browser().new_page()
        res = a.open(page, {"url": p.as_uri(), "apply_url": p.as_uri()})
        assert (res.ok, res.reason) == (False, reason), (reason, res)
        page.close()


# ------------------------------------------------------------------ legacy board fixture
def test_legacy_board():
    a, page = opened(LEGACY)
    assert a.open(page, {"url": LEGACY}).title == "Strategy Intern"
    assert a.captcha_present(page) is False, "an invisible reCAPTCHA widget must not count"
    fs = by_id(a.fields(page))
    assert fs["first_name"].kind == "text" and fs["first_name"].required and fs["email"].kind == "email"
    assert fs["resume"].kind == "file" and fs["resume"].required and fs["cover_letter"].kind == "file"
    auth = fs["job_application_answers_attributes_1_boolean_value"]
    assert (auth.kind, auth.required, auth.options) == ("select", True, ["Yes", "No"]) and auth.label.startswith("Are you legally authorized")
    assert fs["job_application_answers_attributes_3_answer_selected_options_attributes_0_question_option_id"].options == ["2026", "2027", "2028"]
    assert fs["job_application_answers_attributes_5_answer_selected_options_attributes_0_question_option_id"].options == ["LinkedIn", "Company careers page", "Other"]
    radio = fs["job_application[answers_attributes][6][boolean_value]"]
    assert (radio.kind, radio.required, radio.options, radio.label) == ("radio", True, ["Yes", "No"], "Are you able to start in May 2027?")
    group = fs["job_application[answers_attributes][7][answer_selected_options_attributes][][question_option_id]"]
    assert (group.kind, group.options, group.label) == ("multiselect", ["Summer 2027", "Fall 2027", "Winter 2028"], "Which terms are you available for?")
    assert fs["job_application_answers_attributes_8_date_value"].kind == "date"
    degree = fs["education_degree_0"]
    assert (degree.kind, degree.options) == ("select", ["Bachelor's Degree", "Master's Degree", "Other"]) and degree.raw.get("hidden_select")
    for fid in ("job_application_gender", "job_application_hispanic_ethnicity", "job_application_veteran_status", "job_application_disability_status"):
        assert fs[fid].kind == "select" and fs[fid].section == "eeo" and len(fs[fid].options) >= 3, fid
    assert fs["job_application_gender"].options == ["Male", "Female", "Decline To Self Identify"]
    assert fs["job_application_answers_attributes_4_text_value"].kind == "textarea"
    # fills
    a.fill(page, fs["first_name"], "Test"); a.fill(page, fs["last_name"], "Applicant"); a.fill(page, fs["email"], "test.applicant.dryrun@example.com")
    a.fill(page, auth, "Yes"); assert page.locator("#" + auth.id).evaluate("el => el.options[el.selectedIndex].text") == "Yes"
    a.fill(page, fs["job_application_answers_attributes_2_boolean_value"], "No")
    a.fill(page, radio, "yes"); assert page.is_checked('input[name="job_application[answers_attributes][6][boolean_value]"][value="1"]')
    a.fill(page, radio, "No"); assert page.is_checked('input[name="job_application[answers_attributes][6][boolean_value]"][value="0"]')
    a.fill(page, group, ["Summer 2027", "Winter 2028"])
    assert [b.is_checked() for b in page.locator('input[type=checkbox]').all()] == [True, False, True]
    a.fill(page, group, ["Fall 2027"]); assert [b.is_checked() for b in page.locator('input[type=checkbox]').all()] == [False, True, False]
    a.fill(page, fs["job_application_answers_attributes_8_date_value"], "May 03, 2027"); assert page.input_value("#job_application_answers_attributes_8_date_value") == "2027-05-03"
    a.fill(page, fs["job_application_answers_attributes_8_date_value"], "2027-05-04"); assert page.input_value("#job_application_answers_attributes_8_date_value") == "2027-05-04"
    a.fill(page, degree, "Bachelor's"); assert page.locator("#select2-education_degree_0-container").inner_text() == "Bachelor's Degree"
    a.fill(page, fs["job_application_gender"], "Decline to self-identify"); assert page.input_value("#job_application_gender") == "3"
    try:
        a.fill(page, auth, "Maybe")
    except RuntimeError:
        pass
    else:
        raise AssertionError("select with no matching option must raise")
    # submit: missing resume first, then complete
    r = a.submit(page)
    assert r.ok is False and "required" in r.message.lower(), r
    assert any(e.startswith("Resume/CV") for e in a.validation_errors(page)), a.validation_errors(page)
    a.upload_resume(page, pdf()); assert page.locator("#resume_filename").inner_text() == "test.pdf"
    assert page.evaluate("() => document.getElementById('cover_letter').files.length") == 0
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    page.close()


# ------------------------------------------------------------------ variant fixture (skeptic's second hosted-board form)
VARIANT = (ROOT / "tests" / "fixtures" / "greenhouse" / "variant.html").as_uri()


def _vfill(a, page, fs, skip=()):
    for fid, v in (("email", "test.applicant.dryrun@example.com"), ("first_name", "Test"), ("last_name", "Applicant"),
                   ("candidate-location", "Toronto, ON"), ("question_1003", "No"), ("question_1002", "Yes"), ("question_1004", "No"),
                   ("question_1005", "I like pricing problems."), ("gdpr_consent", True)):
        if fid not in skip:
            a.fill(page, fs[fid], v)


def test_variant_discovery():
    a, page = opened(VARIANT + "#nocookie")
    fs = by_id(a.fields(page))
    for hp in ("hp_field", "website", "company_url", "nl_email", "q"):
        assert hp not in fs, hp
    assert not any("newsletter" in f.label.lower() or "leave this field" in f.label.lower() for f in fs.values())
    want = {"email": ("email", True), "first_name": ("text", True), "last_name": ("text", True), "phone": ("tel", False),
            "candidate-location": ("combobox", True), "resume": ("file", True), "cover_letter": ("file", False),
            "question_1001": ("text", False), "question_1003": ("combobox", True), "question_1002": ("combobox", True),
            "question_1004": ("radio", True), "question_1005": ("textarea", True), "question_1006": ("multiselect", False),
            "question_1007": ("multiselect", False), "question_1008": ("select", False), "school--0": ("combobox", False),
            "end-month--0": ("text", False), "end-year--0": ("text", False), "gdpr_consent": ("checkbox", True)}
    for fid, (kind, req) in want.items():
        assert (fs[fid].kind, fs[fid].required) == (kind, req), (fid, fs[fid].kind, fs[fid].required)
    assert fs["question_1001"].label == "LinkedIn Profile (URL)"
    assert fs["question_1003"].label == "Are you authorized to work in the United States?"
    assert fs["question_1002"].label == "Are you authorized to work in Canada?" and fs["question_1002"].options == ["Yes", "No"]
    sp = fs["question_1004"]
    assert sp.label.startswith("Will you now or in the future require sponsorship") and sp.options == ["Yes", "No"], (sp.label, sp.options)
    assert fs["question_1006"].options == ["Corporate development", "Pricing", "Operations", "Market research"]
    assert fs["question_1007"].options[:2] == ["English", "French"]
    assert (fs["end-month--0"].label, fs["end-year--0"].label) == ("End Date Month", "End Date Year")
    for fid in ("gender", "hispanic_ethnicity", "veteran_status", "disability_status"):
        assert fs[fid].section == "eeo", fid
    assert fs["gender"].kind == "select" and fs["veteran_status"].kind == "combobox"
    assert fs["email"].section == "main" and fs["question_1005"].section == "main"
    page.close()


def test_variant_fill_and_upload():
    import time
    a, page = opened(VARIANT + "#nocookie")
    fs = by_id(a.fields(page))
    a.fill(page, fs["candidate-location"], "Toronto, ON")
    assert page.input_value("#candidate-location") == "Toronto, Ontario, Canada"
    a.fill(page, fs["question_1003"], "No"); a.fill(page, fs["question_1002"], "Yes")
    assert page.input_value('input[name="question_1003"]') == "No" and page.input_value('input[name="question_1002"]') == "Yes"
    a.fill(page, fs["question_1004"], "No"); assert page.is_checked("#q1004_no")
    a.fill(page, fs["question_1006"], ["Pricing", "Operations"])
    assert [page.is_checked(f'input[name="question_1006[]"][value="{v}"]') for v in "abcd"] == [False, True, True, False]
    a.fill(page, fs["question_1007"], ["English", "French"])
    a.fill(page, fs["question_1008"], "Referral"); a.fill(page, fs["school--0"], "University of Waterloo")
    a.fill(page, fs["gender"], "Decline to self-identify"); a.fill(page, fs["veteran_status"], "I am not a protected veteran")
    a.fill(page, fs["end-month--0"], "12"); a.fill(page, fs["end-year--0"], "2027")
    try:
        a.fill(page, fs["school--0"], "Wilfrid Laurier University")
    except RuntimeError as e:
        assert "School" in str(e)
    else:
        raise AssertionError("a school missing from the typeahead must raise")
    t = time.time()
    a.upload_resume(page, pdf())
    assert time.time() - t < 6, "consent text saying 'processing' must not stall the upload"
    assert page.evaluate("() => [document.getElementById('resume').files.length, document.getElementById('cover_letter').files.length]") == [1, 0]
    page.close()


def test_variant_location_repeat():
    a, page = opened(VARIANT + "#nocookie")
    loc = by_id(a.fields(page))["candidate-location"]
    for _ in range(4):
        a.fill(page, loc, "Toronto, ON")
        assert page.input_value("#candidate-location") == "Toronto, Ontario, Canada"
    page.close()


def test_variant_captcha():
    a, page = opened(VARIANT + "#nocookie")
    assert page.locator(".grecaptcha-badge iframe").count() == 1
    assert a.captcha_present(page) is False, "the invisible badge and the hidden bframe are not a challenge"
    page.close()
    a, page = opened(VARIANT + "#nocookie&captcha=visible")
    assert a.captcha_present(page) is True, "a visible reCAPTCHA checkbox frame is a challenge"
    page.close()


def test_variant_description_thanks_is_not_confirmation():
    a, page = opened(VARIANT + "#nocookie&thanks&confirmnote")
    fs = by_id(a.fields(page))
    _vfill(a, page, fs, skip=("gdpr_consent",))
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is False and "You must agree to the privacy policy" in r.message, r
    assert page.evaluate("() => window.__submitted || 0") == 0
    a.fill(page, fs["gdpr_consent"], True)
    a.fill(page, fs["question_1005"], "x"); page.fill("#question_1005", "")
    r = a.submit(page)
    assert r.ok is False and "This field is required" in r.message, r
    errs = a.validation_errors(page)
    assert "Why are you interested in this role?: This field is required" in errs, errs
    page.close()


def test_variant_required_errors_labelled():
    a, page = opened(VARIANT + "#nocookie")
    fs = by_id(a.fields(page))
    _vfill(a, page, fs, skip=("question_1004", "last_name"))
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is False, r
    errs = a.validation_errors(page)
    assert any(e.startswith("Will you now or in the future require sponsorship") and "required" in e for e in errs), errs
    assert "Last Name: This field is required" in errs, errs
    assert not any(e.startswith(("Yes", "Email", "First Name")) for e in errs), errs
    assert not any("newsletter" in e.lower() for e in errs), errs
    page.close()


def test_variant_submit_ok():
    a, page = opened(VARIANT + "#nocookie&thanks&confirmnote")
    fs = by_id(a.fields(page))
    _vfill(a, page, fs)
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is True and "Your application has been submitted" in r.message, r
    assert page.evaluate("() => window.__submitted") == 1 and a.validation_errors(page) == []
    page.close()


def test_variant_cookie_banner():
    a, page = opened(VARIANT)   # banner on load: open() accepts it
    assert page.locator("#onetrust-consent-sdk").count() == 0
    page.close()
    a, page = opened(VARIANT + "#latecookie")   # banner 1.5 s after load, covering the form
    fs = by_id(a.fields(page))
    page.wait_for_selector("#onetrust-banner-sdk", state="visible", timeout=5000)
    _vfill(a, page, fs, skip=("question_1005",))
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is False and "This field is required" in r.message, r
    a.fill(page, fs["question_1005"], "Pricing.")
    r = a.submit(page)
    assert r.ok is True, r
    page.close()


def test_closed_page_with_talent_form():
    TMP.mkdir(parents=True, exist_ok=True)
    p = TMP / "gh_closed_talent.html"
    p.write_text("<!DOCTYPE html><html><body><h1>Careers</h1><p>Sorry, this job is no longer open.</p>"
                 "<form class=newsletter><label>Email <input type=email></label><label>Resume <input type=file></label></form></body></html>")
    page = browser().new_page()
    res = Greenhouse().open(page, {"url": p.as_uri()})
    assert (res.ok, res.reason) == (False, "closed"), res
    page.close()


class _Patch:
    """monkeypatch for the plain runner (python tests/test_greenhouse.py), which calls tests with no arguments."""
    def __init__(self):
        self.saved = []

    def setattr(self, obj, name, value):
        self.saved.append((obj, name, getattr(obj, name)))
        setattr(obj, name, value)

    def undo(self):
        for obj, name, value in reversed(self.saved):
            setattr(obj, name, value)
        self.saved = []


def _patched(fn):
    """Run a test written for pytest's monkeypatch under the plain runner too, and always undo the patches."""
    import functools

    @functools.wraps(fn)
    def run(monkeypatch=None):
        mp = monkeypatch or _Patch()
        try:
            return fn(mp)
        finally:
            if monkeypatch is None:
                mp.undo()
    return run


VERIFY = (ROOT / "tests" / "fixtures" / "greenhouse" / "verify.html").as_uri()


@_patched
def test_verify_code_step(monkeypatch):
    """The first press shows 'A verification code was sent to ...' and eight boxes: the code is read (here: a stub),
    typed in, submit pressed again, and the confirmation seen. Nothing counts as pressed until the code is in."""
    from engine.apply import verify
    asked = []
    monkeypatch.setattr(verify, "fetch", lambda company, since, email_addr="", length=8, log=print, **kw: (asked.append((company, email_addr, length)) or ("AB12CD34", "inbox")))
    a, page = opened(VERIFY)
    a._row = {"company": "Test Co"}
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs)
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message and "read from the inbox" in r.message, r
    assert asked == [("Test Co", "resume@example.com", 8)], asked
    assert page.locator("form#application-form").count() == 0 and a._submit_clicked is True
    page.close()


@_patched
def test_verify_code_unreadable(monkeypatch):
    """No inbox, no reply: the row waits with code_pending; nothing was submitted, so it is never a duplicate."""
    from engine.apply import verify
    monkeypatch.setattr(verify, "fetch", lambda *a, **k: (None, "no inbox credentials (GMAIL_USER and GMAIL_APP_PASSWORD); no Telegram bot"))
    a, page = opened(VERIFY)
    a._row = {"company": "Test Co"}
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs)
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is False and r.message.startswith("verification code") and "resume@example.com" in r.message, r
    assert a._code_pending is True and a._submit_clicked is False
    assert page.locator("form#application-form").count() == 1
    page.close()


def _code_stub(codes):
    """verify.fetch stand-in: the next code not yet tried, as the inbox would give the newest mail."""
    calls = []
    def fetch(company, since, email_addr="", length=8, log=print, exclude=(), **kw):
        calls.append(tuple(exclude))
        for c in codes:
            if c not in exclude:
                return c, "inbox"
        return None, "no code in the inbox"
    return fetch, calls


@_patched
def test_verify_code_refused_silently(monkeypatch):
    """Hearst, Dec 21: the board refused the code with no message and emptied the boxes, and the bot waited a minute
    and gave up with nothing sent. Now: empty boxes after a typed code are a refusal; a newer code is read and typed."""
    from engine.apply import verify
    fetch, calls = _code_stub(["ZZ99ZZ99", "EF56GH78"])
    monkeypatch.setattr(verify, "fetch", fetch)
    a, page = opened(VERIFY + "?silent")
    a._row = {"company": "Test Co"}
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs)
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    assert calls == [(), ("ZZ99ZZ99",)], calls
    page.close()


@_patched
def test_verify_code_board_sends_itself(monkeypatch):
    """A board that sends the form once the last box is filled: the bot must not send the code a second time (a second
    send is refused and empties the boxes)."""
    from engine.apply import verify
    fetch, calls = _code_stub(["AB12CD34"])
    monkeypatch.setattr(verify, "fetch", fetch)
    a, page = opened(VERIFY + "?auto")
    a._row = {"company": "Test Co"}
    fs = by_id(a.fields(page))
    _fill_required(a, page, fs)
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    assert not page.evaluate("() => window.__refuseNow"), "the code was sent twice"
    assert calls == [()], calls
    page.close()


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]

if __name__ == "__main__":
    failed = 0
    order = ["test_matches_and_urls", "test_open_and_discovery", "test_fill_each_kind", "test_upload_resume", "test_upload_cover_letter", "test_captcha_present",
             "test_submit_missing_required", "test_submit_ok", "test_closed_not_found_no_form", "test_legacy_board"]
    order += [n for n in sorted(globals()) if n.startswith("test_") and n not in order]   # variant tests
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
