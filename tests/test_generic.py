#!/usr/bin/env python3
"""Generic adapter against three local fixtures (no network): a SmartRecruiters-style one-page form, a Workable-style
form with a newsletter form elsewhere on the page, and a company careers form (variant.html: three forms, an
"Apply with LinkedIn" import button, honeypots, two file inputs, a late cookie overlay, a div-only SPA mode).

    python3 tests/test_generic.py          # plain run, one Chromium for all tests
    python3 -m pytest tests/test_generic.py

Chromium: APPLY_CHROMIUM (default /opt/pw-browsers/chromium) or Playwright's own when that path is missing.
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.apply.adapters.generic import Generic  # noqa: E402

SR = (ROOT / "tests" / "fixtures" / "generic" / "smartrecruiters.html").as_uri()
WK = (ROOT / "tests" / "fixtures" / "generic" / "workable.html").as_uri()
VAR = (ROOT / "tests" / "fixtures" / "generic" / "variant.html").as_uri()   # company careers form (BambooHR / custom style)
FORM = (ROOT / "tests" / "fixtures" / "generic" / "form.html").as_uri()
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


def opened(url: str = SR):
    page = browser().new_page()
    page.set_default_timeout(15000)
    a = Generic()
    res = a.open(page, {"url": url, "apply_url": url})
    assert res.ok, res
    return a, page


def by_id(fields):
    return {f.id: f for f in fields}


def fill_sr(a, page, fs, skip=()):
    vals = {"first-name": "Test", "last-name": "Applicant", "email": "test.applicant.dryrun@example.com", "phone": "416-555-0100",
            "location": "Toronto, ON", "linkedin": "https://www.linkedin.com/in/test-applicant", "message": "Hello.",
            "q-enrolled": "Yes", "q-why": "Because.", "arrangements": ["Hybrid", "On-site"], "work_authorization": "Yes",
            "q-sponsorship": "No", "grad-month": "December", "grad-year": "2027", "school": "Test University",
            "source": "LinkedIn", "country": "Canada", "gender": "Decline to self-identify", "privacyConsent": True}
    for k, v in vals.items():
        if k not in skip:
            a.fill(page, fs[k], v)


def fill_wk(a, page, fs, skip=()):
    vals = {"firstname": "Test", "lastname": "Applicant", "email": "test.applicant.dryrun@example.com", "phone": "416-555-0100",
            "address": "Toronto, ON", "summary": "Student.", "QA_1001": "Yes", "QA_1002": "No", "QA_1003": "Yes", "gdpr": True}
    for k, v in vals.items():
        if k not in skip:
            a.fill(page, fs[k], v)


# ------------------------------------------------------------------ no browser
def test_matches_and_urls():
    assert Generic.matches("https://jobs.smartrecruiters.com/TestCo/123-intern", "smartrecruiters") is False
    assert Generic.matches("https://apply.workable.com/testco/j/ABC/apply/", "") is False
    a = Generic()
    assert a.name == "generic" and a.upload_first is False
    assert a.apply_url({"url": "https://x.example/job", "apply_url": "https://x.example/job/apply"}) == "https://x.example/job/apply"
    assert a.apply_url({"url": SR}) == SR
    from engine.apply.adapters import pick
    assert pick({"url": "https://jobs.smartrecruiters.com/TestCo/123"}) is None   # never picked by URL


# ------------------------------------------------------------------ SmartRecruiters-style
def test_sr_open_and_discovery():
    a, page = opened(SR)
    assert page.locator("#cookie-banner").count() == 0, "cookie banner not dismissed"
    assert a.open(page, {"url": FORM}).title == "Strategy Intern"
    fs = by_id(a.fields(page))
    for gone in ("website", "job-search", "q", "robot-check"):
        assert gone not in fs, gone   # honeypot, header search, captcha box
    expect = {"first-name": ("text", True), "last-name": ("text", True), "email": ("email", True), "phone": ("tel", False),
              "location": ("combobox", True), "resume": ("file", True), "cover-letter": ("file", False), "linkedin": ("text", False),
              "message": ("textarea", False), "q-enrolled": ("select", True), "q-why": ("textarea", False),
              "arrangements": ("multiselect", True), "work_authorization": ("radio", True), "q-sponsorship": ("select", True),
              "grad-month": ("select", True), "grad-year": ("select", True), "school": ("text", True), "source": ("select", False),
              "country": ("select", True), "privacyConsent": ("checkbox", True)}
    for k, (kind, req) in expect.items():
        assert (fs[k].kind, fs[k].required) == (kind, req), (k, fs[k].kind, fs[k].required)
    assert fs["message"].label == "Message to hiring manager"
    assert fs["arrangements"].options == ["Remote", "Hybrid", "On-site"]
    assert fs["work_authorization"].options == ["Yes", "No"]
    assert fs["country"].options == ["Canada", "United States", "United Kingdom", "Other"]
    assert "Toronto, ON, Canada" in fs["location"].options
    for k in ("gender", "hispanic", "veteran", "disability"):
        assert fs[k].section == "eeo" and fs[k].kind == "select" and len(fs[k].options) >= 3, k
    assert fs["first-name"].section == "main"
    page.close()


def test_sr_fill_each_kind():
    a, page = opened(SR)
    fs = by_id(a.fields(page))
    fill_sr(a, page, fs)
    assert page.input_value("#first-name") == "Test" and page.input_value("#phone") == "416-555-0100"
    assert page.input_value("#location") == "Toronto, ON, Canada"
    assert page.input_value("#message") == "Hello."
    assert page.eval_on_selector("#grad-month", "el => el.options[el.selectedIndex].text") == "December"
    assert [page.is_checked(s) for s in ("#arr-remote", "#arr-hybrid", "#arr-onsite")] == [False, True, True]
    assert page.is_checked("#auth-yes") and page.is_checked("#privacy-consent")
    a.fill(page, fs["work_authorization"], "No"); assert page.is_checked("#auth-no")
    a.fill(page, fs["privacyConsent"], False); assert not page.is_checked("#privacy-consent")
    for f, bad in ((fs["q-enrolled"], "Maybe"), (fs["arrangements"], ["Underwater"])):
        try:
            a.fill(page, f, bad)
        except RuntimeError:
            pass
        else:
            raise AssertionError(f"{f.id}: no matching option must raise")
    page.close()


def test_sr_upload_resume():
    a, page = opened(SR)
    a.upload_resume(page, pdf())
    assert page.locator("#resume-name").inner_text() == "test.pdf"
    assert page.evaluate("() => document.getElementById('cover-letter').files.length") == 0
    page.close()


def test_captcha_present():
    a, page = opened(SR)
    assert page.locator(".grecaptcha-badge").is_visible() and a.captcha_present(page) is False   # invisible badge only
    assert a.open(page, {"url": SR + "#captcha"}).ok
    page.reload(); page.wait_for_selector("#recaptcha-widget.is-visible")
    assert a.captcha_present(page) is True
    a2, page2 = opened(WK)
    assert a2.captcha_present(page2) is False
    page2.goto(WK + "#captcha"); page2.reload(); page2.wait_for_selector("iframe[title='reCAPTCHA']")
    assert a2.captcha_present(page2) is True
    page.close(); page2.close()


def test_sr_submit_missing_required():
    a, page = opened(SR)
    fs = by_id(a.fields(page))
    fill_sr(a, page, fs, skip=("school",))
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is False and "School / University" in r.message, r
    errs = a.validation_errors(page)
    assert any(e.startswith("School / University") and "required" in e for e in errs), errs
    assert page.locator("#application-form").count() == 1
    page.close()


def test_sr_submit_ok():
    a, page = opened(SR)
    fs = by_id(a.fields(page))
    fill_sr(a, page, fs)
    a.upload_resume(page, pdf())
    assert a.submit(page, dry_run=True).ok is False and page.locator("#application-form").count() == 1
    r = a.submit(page)
    assert r.ok is True and ("Thank you for applying" in r.message or "submitted" in r.message), r
    page.close()


# ------------------------------------------------------------------ Workable-style
def test_wk_discovery_ignores_newsletter():
    a, page = opened(WK)
    assert page.locator("#cookie-banner").count() == 0
    assert page.locator("form[data-apply-root]").get_attribute("id") == "application-form"
    fs = by_id(a.fields(page))
    assert "newsletter_email" not in fs and "newsletter-email" not in fs and "hp-company" not in fs, list(fs)
    expect = {"firstname": ("First name", "text", True), "lastname": ("Last name", "text", True), "email": ("Email", "email", True),
              "headline": ("Headline", "text", False), "phone": ("Phone", "tel", True), "address": ("Address", "text", False),
              "resume": ("Resume", "file", True), "summary": ("Summary", "textarea", False), "cover_letter": ("Cover letter", "file", False),
              "QA_1001": ("Are you legally authorized to work in Canada?", "radio", True),
              "QA_1002": ("Will you now or in the future require visa sponsorship?", "radio", True),
              "QA_1003": ("Are you available for a 4-month term starting May 2027?", "radio", False), "gdpr": (None, "checkbox", True)}
    for k, (label, kind, req) in expect.items():
        f = fs[k]
        assert (f.kind, f.required) == (kind, req) and (label is None or f.label == label), (k, f.label, f.kind, f.required)
    assert fs["QA_1001"].options == ["Yes", "No"]
    page.close()


def test_wk_fill_upload_submit():
    a, page = opened(WK)
    fs = by_id(a.fields(page))
    fill_wk(a, page, fs, skip=("QA_1002",))
    assert page.is_checked("#QA_1001_true") and page.input_value("#summary") == "Student."
    a.upload_resume(page, pdf())
    assert page.locator("#resume-name").inner_text() == "test.pdf"
    assert page.evaluate("() => document.getElementById('cover_letter').files.length") == 0
    r = a.submit(page)
    assert r.ok is False and "visa sponsorship" in r.message, r
    assert any("visa sponsorship" in e and "Required" in e for e in a.validation_errors(page)), a.validation_errors(page)
    a.fill(page, fs["QA_1002"], "No"); assert page.is_checked("#QA_1002_false")
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    assert page.evaluate("() => document.body.dataset.newsletter || ''") == ""   # the newsletter form was never touched
    page.close()


def test_wk_multistep():
    a, page = opened(WK + "#multistep")
    page.reload(); page.wait_for_selector("#next-step")
    a.open(page, {"url": page.url})
    fs = by_id(a.fields(page))
    fill_wk(a, page, fs)
    r = a.submit(page)
    assert r.ok is False and r.message == "multi-step form: needs a person", r
    assert page.locator("#application-form").count() == 1
    page.close()


# ------------------------------------------------------------------ open() on other pages
def test_closed_not_found_no_form():
    TMP.mkdir(parents=True, exist_ok=True)
    pages = {
        "gn_closed.html": ("<h1>Strategy Intern</h1><p>Sorry, this job is no longer accepting applications.</p>", "closed"),
        "gn_not_found.html": ("<h1>Page not found</h1><p>The job you are looking for could not be found.</p>", "not_found"),
        "gn_no_form.html": ("<header><form role='search'><input type='search' name='q'><button>Search</button></form>"
                            "<a href='#'>Sign in</a></header><h1>Careers at Test Co</h1><p>Browse our open roles.</p>", "no_form"),
    }
    page = browser().new_page()
    for name, (html, reason) in pages.items():
        p = TMP / name
        p.write_text(f"<!DOCTYPE html><html><head><title>Test Co</title></head><body>{html}</body></html>")
        res = Generic().open(page, {"url": p.as_uri()})
        assert (res.ok, res.reason) == (False, reason), (name, res)
    # a page with only Sign in / Search / Save buttons next to an email field: never clicks them
    p = TMP / "gn_buttons.html"
    p.write_text("<!DOCTYPE html><html><body><form id='f'><label for='e'>Email</label><input type='email' id='e'>"
                 "<button type='button' onclick=\"document.title='clicked'\">Sign in</button>"
                 "<button type='button' onclick=\"document.title='clicked'\">Save</button></form></body></html>")
    a = Generic()
    assert a.open(page, {"url": p.as_uri()}).ok
    r = a.submit(page)
    assert r.ok is False and "no submit button" in r.message and page.title() != "clicked", r
    page.close()


# ------------------------------------------------------------------ company careers form (variant.html)
VAR_VALS = {"cand-email": "test.applicant.dryrun@example.com", "cand-name": "Test Applicant", "cand-phone": "416-555-0100",
            "cand-loc": "Toronto, ON", "cand-li": "https://www.linkedin.com/in/test-applicant", "q_101": "Yes", "q_102": "No",
            "q_103": "No", "q_104": "1", "q_105": ["Operations", "Growth"], "q_106": "Because.", "q_107": "Dec 2027",
            "q_108": "Test University", "q_109": "LinkedIn", "d1": "I don't wish to answer", "survey_2": "I don't wish to answer",
            "d3": "I am not a protected veteran", "d4": "I don't wish to answer", "privacy": True}


def fill_var(a, page, fs, skip=()):
    for k, v in VAR_VALS.items():
        if k not in skip:
            a.fill(page, fs[k], v)


def test_var_discovery():
    a, page = opened(VAR + "#cookie=now")
    assert page.locator("#onetrust-banner-sdk").count() == 0, "cookie banner not dismissed"
    assert a.open(page, {"url": VAR + "#cookie=off"}).title == "Strategy Intern"
    assert page.locator("form[data-apply-root]").get_attribute("id") == "careers-apply"
    fs = by_id(a.fields(page))
    for bad in ("q", "news-email", "email", "freq", "news_ok", "hp-web", "website", "hp-fax", "fax"):
        assert bad not in fs, (bad, list(fs))   # site search, newsletter and both honeypots stay out
    expect = {"cand-email": ("Email address (we reply here)", "email", True), "cand-name": ("Full legal name", "text", True),
              "cand-phone": ("Phone (mobile preferred)", "tel", False), "cand-loc": ("Current location", "combobox", True),
              "cand-li": ("LinkedIn profile", "text", False), "fu-a": ("Supporting documents", "file", False),
              "fu-b": ("CV / Resume", "file", True),
              "q_101": ("Are you authorized to work in Canada?", "radio", True),
              "q_102": ("Are you authorized to work in the United States?", "radio", True),
              "q_103": ("Will you now or in the future require sponsorship for employment visa status?", "select", True),
              "q_104": ("How many years of relevant work experience do you have?", "number", False),
              "q_105": ("Which practice areas interest you? (select all that apply)", "multiselect", False),
              "q_106": ("Why are you interested in this role?", "textarea", True), "q_107": ("Expected graduation", "date", True),
              "q_108": ("School / University", "text", True), "q_109": ("How did you hear about us?", "select", False),
              "d1": ("Gender", "select", False), "survey_2": ("Are you Hispanic or Latino?", "radio", False),
              "d3": ("Veteran status", "select", False), "d4": ("Disability status", "select", False),
              "privacy": ("I have read and accept the candidate privacy notice.", "checkbox", True)}
    for k, (label, kind, req) in expect.items():
        f = fs.get(k)
        assert f is not None, (k, list(fs))
        assert (f.label, f.kind, f.required) == (label, kind, req), (k, f.label, f.kind, f.required)
    assert fs["q_101"].options == ["Yes", "No"] and fs["q_103"].options == ["Yes", "No"]
    assert fs["q_105"].options == ["Operations", "Finance", "Growth"]
    assert fs["q_109"].options == ["Job board", "LinkedIn", "Referral", "Career fair", "Other"]
    assert fs["survey_2"].options == ["Yes", "No", "I don't wish to answer"]
    assert {k for k, f in fs.items() if f.section == "eeo"} == {"d1", "survey_2", "d3", "d4"}, [(k, f.section) for k, f in fs.items()]
    btn, nxt = a._buttons(page, a._form(page))
    assert btn.inner_text().strip() == "Send application" and nxt is None
    page.close()


def test_var_captcha():
    a, page = opened(VAR + "#cookie=off")
    assert page.locator(".grecaptcha-badge").count() == 1 and a.captcha_present(page) is False   # invisible badge only
    assert a.open(page, {"url": VAR + "#cookie=off,captcha=visible"}).ok
    page.reload(); page.wait_for_selector(".captcha-row iframe")
    assert a.captcha_present(page) is True
    page.close()


def test_var_late_overlay_fill_upload_submit_ok():
    a, page = opened(VAR + "#modal=1")   # the OneTrust banner and its dark overlay arrive 1.5 s after load
    fs = by_id(a.fields(page))
    page.wait_for_timeout(1600)
    fill_var(a, page, fs)
    assert page.locator("#onetrust-banner-sdk").count() == 0 and page.locator(".onetrust-pc-dark-filter").count() == 0
    assert page.locator("#cand-loc").get_attribute("data-selected") == "1", "location typed but not picked"
    a.upload_resume(page, pdf())
    files = page.evaluate("() => [document.getElementById('fu-a').files.length, document.getElementById('fu-b').files.length]")
    assert files == [0, 1], files   # into "CV / Resume", not "Supporting documents ... do not attach your resume"
    assert page.locator("#fu-b-names").inner_text() == "test.pdf"
    assert page.locator("#hp-web").input_value() == ""
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    assert page.evaluate("() => window.__liClicked || 0") == 0, "pressed Apply with LinkedIn"
    page.close()


def test_var_submit_missing_required():
    a, page = opened(VAR + "#cookie=off,errbanner=thanks")   # the failed-submit banner opens with "Thank you for your interest!"
    fs = by_id(a.fields(page))
    fill_var(a, page, fs, skip=("privacy", "q_108"))
    a.upload_resume(page, pdf())
    r = a.submit(page)
    assert r.ok is False and "privacy notice" in r.message and "School / University" in r.message, r
    errs = a.validation_errors(page)
    assert any(e.startswith("I have read and accept the candidate privacy notice") for e in errs), errs
    assert any(e.startswith("School / University") and "required" in e for e in errs), errs
    assert not any(e.startswith("Email address") for e in errs), errs   # the page banner is not pinned on the first field
    assert page.locator("#careers-apply").count() == 1
    a.fill(page, fs["privacy"], True)
    r = a.submit(page)   # one error left, the same text as before the click: reported, not a 25 s wait
    assert r.ok is False and "School / University" in r.message, r
    page.close()


def test_var_div_application_ignores_newsletter():
    a, page = opened(VAR + "#cookie=off,divform=1")   # SPA: the application is a <div>; the only <form>s are search + newsletter
    assert page.locator("form[data-apply-root]").count() == 0
    fs = by_id(a.fields(page))
    assert "news-email" not in fs and "email" not in fs and "news_ok" not in fs and "hp-web" not in fs, list(fs)
    assert {"cand-email", "cand-name", "q_101", "q_102", "q_106", "privacy", "fu-b"} <= set(fs), list(fs)
    assert fs["q_102"].label == "Are you authorized to work in the United States?"
    fill_var(a, page, fs)
    a.upload_resume(page, pdf())
    assert page.evaluate("() => document.getElementById('fu-b').files.length") == 1
    r = a.submit(page)
    assert r.ok is True and "Thank you for applying" in r.message, r
    assert page.locator("#news").inner_text().strip() != "Thank you for subscribing!"
    page.close()


def test_pick_upload_rules():
    pick = Generic._pick_upload
    assert pick([["fu-a attachments[] supporting documents", "portfolio.", ""], ["fu-b attachments[] cv / resume", "", ""]]) == 1
    assert pick([["a", "supporting documents portfolio, transcript or writing sample.", ""], ["b", "your resume", ""]]) == 1
    assert pick([["cover_letter", "cover letter", ""], ["x", "attach", ""]]) is None          # never a guess between two
    assert pick([["transcript", "transcript", ""], ["portfolio", "portfolio", ""]]) is None
    assert pick([["file", "attach a file", ""]]) == 0                                         # the only, non-cover input


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]

if __name__ == "__main__":
    failed = 0
    order = ["test_matches_and_urls", "test_sr_open_and_discovery", "test_sr_fill_each_kind", "test_sr_upload_resume",
             "test_captcha_present", "test_sr_submit_missing_required", "test_sr_submit_ok", "test_wk_discovery_ignores_newsletter",
             "test_wk_fill_upload_submit", "test_wk_multistep", "test_closed_not_found_no_form", "test_pick_upload_rules",
             "test_var_discovery", "test_var_captcha", "test_var_late_overlay_fill_upload_submit_ok",
             "test_var_submit_missing_required", "test_var_div_application_ignores_newsletter"]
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
