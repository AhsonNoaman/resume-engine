#!/usr/bin/env python3
"""Workday on your Mac (engine/apply/adapters/workday.py + engine/apply/steps.py) against a local copy of Workday's
flow (tests/fixtures/workday/apply.html). No network: Claude is off (NO_AI=1) and Telegram is a stub.

    NO_AI=1 python3 tests/test_workday.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_AI", "1")

from engine.apply import adapters, ledger, notify, run, steps, tap  # noqa: E402
from engine.apply.adapters.workday import Workday  # noqa: E402
from engine.apply.answers import load_answers  # noqa: E402

APPLY = (ROOT / "tests" / "fixtures" / "workday" / "apply.html").as_uri()
CHROMIUM = os.environ.get("APPLY_CHROMIUM", "/opt/pw-browsers/chromium")
PDF = ROOT / "out" / "test.pdf"
ANS = load_answers(ROOT / "apply" / "answers.yaml")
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


def row(flags: str = "") -> dict:
    pdf()
    return {"key": "wd:acme-pm", "company": "Acme", "title": "Product Manager Intern", "city": "New York, NY", "country": "US",
            "location": "New York, NY", "graduation": "Dec 2027", "status": "needs_you", "notes": [], "tier": 0, "ats": "workday",
            "url": APPLY + (f"#{flags}" if flags else ""), "apply_url": APPLY + (f"#{flags}" if flags else ""),
            "resume": "out/test.pdf"}


class Env:
    """Temporary taps and queue, a Telegram stub that keeps the cards, and WORKDAY_PASSWORD."""
    def __enter__(self):
        self.dir = Path(tempfile.mkdtemp())
        self.saved = (ledger.APPLY, tap.TAPS, notify.send, os.environ.get("WORKDAY_PASSWORD"))
        ledger.APPLY, tap.TAPS = self.dir, self.dir / "taps.json"
        (self.dir / "queue.json").write_text("[]")
        self.cards = []
        notify.send = lambda text, **kw: self.cards.append({"text": text, **kw}) or True
        os.environ["WORKDAY_PASSWORD"] = "test-only-password"
        return self

    def __exit__(self, *a):
        ledger.APPLY, tap.TAPS, notify.send, pw = self.saved
        if pw is None:
            os.environ.pop("WORKDAY_PASSWORD", None)
        else:
            os.environ["WORKDAY_PASSWORD"] = pw

    def tap_last(self):
        data = self.cards[-1]["markup"]["inline_keyboard"][0][0]["callback_data"]
        t = tap.parse_callback(data)
        tap.record(t["key"], t["fp"], t["action"])


def launch(pw, where, headless):
    ctx = browser().new_context()
    return ctx, ctx


def go(r: dict, dry: bool = False) -> dict:
    return steps.apply_steps(None, r, ANS, "local", Workday(), launch, lambda *a: "", lambda *a: "",
                             run.decide_answers, run.remembered, dry_run=dry)


def carry(r: dict, e: dict) -> dict:
    """What run.main writes on the queue row between runs."""
    out = dict(r)
    for k in ("tap_answers", "terms_ok"):
        if e.get(k):
            out[k] = e[k]
    return out


# ------------------------------------------------------------------ the adapter alone
def test_picked_only_as_a_step_adapter():
    r = row()
    assert adapters.pick(r) is None, "the cloud must keep handing Workday over without opening it"
    assert isinstance(adapters.step_adapter(r), Workday)
    assert adapters.step_adapter({"url": "https://job-boards.greenhouse.io/x/jobs/1", "ats": "greenhouse"}) is None
    assert Workday.matches("https://acme.wd5.myworkdayjobs.com/en-US/careers/job/x", "")


def test_open_sign_in_and_read_a_step():
    page = browser().new_page()
    a = Workday()
    assert a.open(page, row("acct")).ok
    assert a.state(page) == "signin"
    ok, why = a.sign_in(page, "someone@example.com", "pw")
    assert ok, why
    fs = {f.id: f for f in a.fields(page)}
    assert fs["legalNameSection_firstName"].kind == "text" and fs["legalNameSection_firstName"].required
    assert fs["countryDropdown"].kind == "select" and "Canada" in fs["countryDropdown"].options
    assert fs["source"].kind == "combobox"
    assert fs["candidateIsPreviousWorker"].kind == "radio" and fs["candidateIsPreviousWorker"].options == ["Yes", "No"]
    assert a.next_step(page), "an empty step must report its errors"
    page.close()


def test_closed_posting():
    page = browser().new_page()
    assert Workday().open(page, row("closed")).reason == "closed"
    page.close()


def test_country_is_plain_united_states():
    """The United States answer lands on the country itself, in a list and in a search box, never on "United States Minor
    Outlying Islands", which sits before "United States of America" in Workday's list."""
    page = browser().new_page()
    a = Workday()
    assert a.open(page, row("acct")).ok and a.sign_in(page, "someone@example.com", "pw")[0]
    f = next(x for x in a.fields(page) if x.id == "countryDropdown")
    assert "United States Minor Outlying Islands" in f.options
    a.fill(page, f, "United States")
    assert page.locator("#countryDropdown").inner_text() == "United States of America"
    search = """<div data-automation-id="formField-country"><label>Country</label>
        <div data-automation-id="multiselectInputContainer"><input type="text"></div><div class="chosen"></div></div>
        <script>document.querySelector('input').addEventListener('keydown', e => { if (e.key !== 'Enter') return;
          LIST.forEach(o => { const d = document.createElement('div'); d.setAttribute('data-automation-id', 'promptOption');
            d.textContent = o; d.onclick = () => { document.querySelector('.chosen').innerText = o; }; document.body.appendChild(d); }); });</script>"""
    for shown, want in ((["United States Minor Outlying Islands", "United States of America"], "United States of America"),
                        (["United States Minor Outlying Islands", "United States"], "United States"),
                        (["United States Minor Outlying Islands"], "")):
        page.set_content(search.replace("LIST", json.dumps(shown)))
        f = a.fields(page)[0]
        assert f.kind == "combobox", f
        try:
            a.fill(page, f, "United States")
        except RuntimeError as e:
            assert not want and "no option" in str(e), (shown, e)
        assert page.locator(".chosen").inner_text() == want, shown
    page.close()


# ------------------------------------------------------------------ the whole flow, with taps
def test_account_terms_and_submit_each_wait_for_a_tap():
    with Env() as env:
        r = row()
        e = go(r)
        assert e["status"] == tap.STATUS, e
        assert "Create account and continue" in json.dumps(env.cards[-1]["markup"]) and "Candidate Privacy Policy" in env.cards[-1]["text"]
        assert ANS["identity"]["email"] in env.cards[-1]["text"], "the account card names the e-mail"

        env.tap_last()                       # you tap Create account
        e = go(r)
        assert e["status"] == tap.STATUS and "terms box" in e["note"], e
        card = env.cards[-1]["text"]
        assert "Terms and Conditions" in card and "Accept terms and continue" in json.dumps(env.cards[-1]["markup"])
        assert "First Name" in card and "authorized to work" in card
        r = carry(row("acct"), e)            # the account exists from now on

        env.tap_last()                       # you tap Accept terms and continue
        e = go(r)
        assert e["status"] == tap.STATUS and "review page" in e["note"], e
        assert "Accept terms and submit" in json.dumps(env.cards[-1]["markup"])
        r = carry(r, e)

        before = len(env.cards)
        e = go(r)                            # no tap yet: the same card again, nothing submitted
        assert e["status"] == tap.STATUS and len(env.cards) == before + 1
        assert env.cards[-1]["markup"] == env.cards[-2]["markup"], "the same form gives the same card"

        env.tap_last()                       # you tap Accept terms and submit
        e = go(r)
        assert e["status"] == "submitted", e
        assert not tap.read_taps(), "a used tap is gone"


def test_a_changed_form_never_uses_an_old_tap():
    with Env() as env:
        r = row("acct")
        e = go(r)
        assert e["status"] == tap.STATUS
        env.tap_last()
        changed = dict(r, tap_answers={"Why are you interested in this role at Acme?": {"value": "Something else.", "source": "draft"}})
        e2 = go(changed)
        assert e2["status"] == tap.STATUS and "terms box" in e2["note"], "a different answer gets a new card, not a submit"
        assert e2["tap_fp"] != e["tap_fp"]


def test_dry_run_and_missing_password():
    with Env() as env:
        e = go(row("acct"), dry=True)
        assert e["status"] == "filled" and "terms box" in e["note"], e
        assert env.cards == [], "a dry run sends no card"
        os.environ.pop("WORKDAY_PASSWORD")
        e = go(row("acct"))
        assert e["status"] == "needs_you" and "WORKDAY_PASSWORD" in e["note"]


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print(f"ok   {t.__name__}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {t.__name__}")
            traceback.print_exc()
    print(f"{len(TESTS) - failed}/{len(TESTS)} passed")
    if _browser:
        _browser.close()
        _pw.stop()
    sys.exit(1 if failed else 0)
