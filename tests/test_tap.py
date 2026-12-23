#!/usr/bin/env python3
"""Tap-to-submit (engine/apply/tap.py and its hooks in run.py): no browser, no network.

    python3 tests/test_tap.py          # or: pytest tests/test_tap.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.apply import ledger, notify, policy, run, tap  # noqa: E402

ANS = [{"label": "Are you legally authorized to work in the United States?", "value": "Yes", "source": "rule"},
       {"label": "First name", "value": "Ahson", "source": "rule"},
       {"label": "Are you at least 21 years old?", "value": "Yes", "source": "assumed"},
       {"label": "Why this company?", "value": "Because.", "source": "draft"}]
TERMS = [{"id": "terms", "label": "I agree to the Terms of Use", "url": "https://example.com/terms", "text": "Be nice."}]


class Tmp:
    """Point the queue, the log and the taps file at a temporary folder for one test."""
    def __enter__(self):
        self.dir = Path(tempfile.mkdtemp())
        self.saved = (ledger.APPLY, tap.TAPS)
        ledger.APPLY = self.dir
        tap.TAPS = self.dir / "taps.json"
        (self.dir / "queue.json").write_text(json.dumps([{"key": "gh:1", "status": "awaiting_tap", "company": "Acme", "title": "PM"},
                                                         {"key": "wd:2", "status": "needs_you", "company": "Beta", "title": "APM",
                                                          "note": "workday: no automatic adapter, and the cloud browser is blocked there"},
                                                         {"key": "wd:3", "status": "needs_you", "company": "Gamma", "title": "APM",
                                                          "note": "questions I could not answer: x"},
                                                         {"key": "gh:4", "status": "awaiting_tap", "company": "Delta", "title": "PM"}]))
        return self

    def __exit__(self, *a):
        ledger.APPLY, tap.TAPS = self.saved


def test_fingerprint_is_stable_and_sensitive():
    a = tap.fingerprint("gh:1", ANS, TERMS)
    assert a == tap.fingerprint("gh:1", list(reversed(ANS)), TERMS), "order must not matter"
    assert len(a) == 8 and all(c in "0123456789abcdef" for c in a)
    changed = [dict(x) for x in ANS]
    changed[0]["value"] = "No"
    assert tap.fingerprint("gh:1", changed, TERMS) != a, "a changed answer must change the fingerprint"
    assert tap.fingerprint("gh:1", ANS, [{**TERMS[0], "text": "Other terms"}]) != a, "changed terms must change it"
    assert tap.fingerprint("gh:2", ANS, TERMS) != a, "another posting must change it"


def test_callback_round_trip_and_limit():
    for key in ("gh:8974927002", "ab:" + "0" * 36, "lv:12345678-1234-1234-1234-123456789012"):
        data = tap.callback("submit", key, "ab12cd34")
        assert len(data.encode()) <= 64
        assert tap.parse_callback(data) == {"action": "submit", "key": key, "fp": "ab12cd34"}
    assert tap.parse_callback("tap:submit:gh:1:ZZZZZZZZ") is None
    assert tap.parse_callback("tap:delete:gh:1:ab12cd34") is None
    assert tap.parse_callback("hello") is None
    try:
        tap.callback("submit", "x" * 60, "ab12cd34")
        raise AssertionError("an over-long key must be refused")
    except ValueError:
        pass


def test_card_shows_key_answers_first_and_terms():
    text = tap.card_text({"company": "Acme", "title": "PM", "city": "NYC"}, ANS, TERMS, "workday")
    first = text.index("Check these first")
    assert text.index("authorized to work") > first and text.index("at least 21") > first
    assert "(guessed)" in text, "a guessed answer is marked"
    assert text.index("Everything else filled") > text.index("at least 21")
    assert "I agree to the Terms of Use" in text and "Be nice." in text and "https://example.com/terms" in text
    assert "not submitted" in text
    assert "No terms box" in tap.card_text({"company": "A", "title": "B"}, ANS, [], "workday")


def test_send_card_buttons():
    sent = {}
    old = notify.send
    notify.send = lambda text, **kw: sent.update(text=text, **kw) or True
    try:
        assert tap.send_card({"key": "gh:1", "company": "Acme", "title": "PM", "url": "https://x"}, ANS, TERMS, "workday", "ab12cd34")
    finally:
        notify.send = old
    rows = sent["markup"]["inline_keyboard"]
    assert rows[0][0]["callback_data"] == "tap:submit:gh:1:ab12cd34"
    assert rows[1][0]["callback_data"] == "tap:skip:gh:1:ab12cd34"
    assert rows[2][0]["url"] == "https://x"


def test_record_match_consume_and_skip():
    with Tmp():
        assert not tap.matches("gh:1", "ab12cd34")
        tap.record("gh:1", "ab12cd34", "submit")
        assert tap.matches("gh:1", "ab12cd34")
        assert not tap.matches("gh:1", "ffffffff"), "a tap only fits the card it was made on"
        tap.consume("gh:1")
        assert not tap.matches("gh:1", "ab12cd34")
        tap.record("gh:4", "ab12cd34", "skip")
        assert not tap.matches("gh:4", "ab12cd34"), "Skip never submits"
        assert next(r for r in ledger.read_queue() if r["key"] == "gh:4")["status"] == "skipped"
        for bad in (("gh:1", "nothex!!", "submit"), ("gh:1", "ab12cd34", "delete"), ("gh 1; rm", "ab12cd34", "submit"), ("", "ab12cd34", "submit")):
            try:
                tap.record(*bad)
                raise AssertionError(f"bad tap accepted: {bad}")
            except ValueError:
                pass


def test_tap_path_only_for_missing_adapter_on_the_mac():
    D = policy.Decision
    assert run._tap_path(D(True, False, ["no adapter for workday"]), "local")
    assert not run._tap_path(D(True, False, ["no adapter for workday"]), "cloud"), "the cloud never sends cards"
    assert not run._tap_path(D(True, False, ["Robinhood is on your never-submit list", "no adapter for workday"]), "local"), \
        "a never-submit company is never offered as a tap"
    assert not run._tap_path(D(True, False, ["posting needs a look: x", "no adapter for workday"]), "local")
    assert not run._tap_path(D(True, False, ["auto_submit is none: you press submit"]), "local")
    assert not run._tap_path(D(True, True, []), "local"), "the normal auto-submit path is untouched"
    os.environ["APPLY_TAP"] = "false"
    try:
        assert not run._tap_path(D(True, False, ["no adapter for workday"]), "local"), "APPLY_TAP=false turns it off"
    finally:
        os.environ.pop("APPLY_TAP")


def test_pick_rows_local():
    with Tmp():
        tap.record("gh:1", "ab12cd34", "submit")
        base = dict(url=None, key=None, status=None, dry_run=False, limit=50, where="local", all=False, tap=False)
        keys = {r["key"] for r in run.pick_rows(SimpleNamespace(**base))}
        assert keys == {"gh:1"}, f"only the tapped row goes by default: {keys}"
        keys = {r["key"] for r in run.pick_rows(SimpleNamespace(**{**base, "tap": True}))}
        assert keys == {"gh:1", "wd:2"}, f"--tap adds the handed-over rows, not other needs_you rows: {keys}"
        keys = {r["key"] for r in run.pick_rows(SimpleNamespace(**{**base, "where": "cloud"}))}
        assert keys == set(), f"the cloud picks up no tap rows: {keys}"


def test_board_reason():
    from engine.apply import board
    assert "Telegram" in board.reason({"status": "awaiting_tap"})


def test_cached_answers_keep_the_card_stable():
    """Claude may word an answer differently on the next run; the tap path repeats the first run's words."""
    from engine.apply import answers as A, brain, forms
    from engine.apply.adapters.base import Field
    ans = A.load_answers(ROOT / "apply" / "answers.yaml")
    row = {"key": "wd:9", "company": "Acme", "title": "PM Intern", "city": "Toronto, ON", "country": "CA",
           "graduation": "Dec 2027", "status": "ready", "notes": [], "tier": 0, "url": "https://x"}
    q = Field(id="q1", label="What excites you about Acme's product?", kind="textarea", required=True)
    auth = Field(id="q2", label="Are you legally authorized to work in Canada?", kind="select", required=True, options=["Yes", "No"])
    words = iter(["First wording.", "Second wording."])
    old = brain.ask
    brain.ask = lambda row, qs, answers, text: {x["id"]: {"kind": "freetext", "value": next(words), "why": ""} for x in qs}
    try:
        d1, _ = run.decide_answers([q, auth], A.Context(ans, row), row, ans)
        mem = run.remembered(d1)
        assert list(mem) == [q.label[:160]], f"only Claude's, drafted and assumed answers are remembered: {mem}"
        d2, _ = run.decide_answers([q, auth], A.Context(ans, row), row, ans, cached=mem)
    finally:
        brain.ask = old
    v1 = {f.id: a.value for f, a in d1}
    v2 = {f.id: a.value for f, a in d2}
    assert v1["q1"] == v2["q1"] == "First wording.", (v1, v2)
    assert v1["q2"] == v2["q2"], "a rule answer is never overridden"
    # a remembered value never replaces a protected question
    d3, _ = run.decide_answers([auth], A.Context(ans, row), row, ans, cached={auth.label: {"value": "No", "source": "llm"}})
    assert d3[0][1].value == v1["q2"], "work authorization comes from answers.yaml only"


def test_confirmation_mails_are_matched_to_their_company():
    from engine.apply import confirm
    yes = [("Paradigm: Thank you for Applying!", "Hi Ahson Thank you for applying to the Business Operations Associate position!",
            "Paradigm Hiring Team <no-reply@ashbyhq.com>", "Paradigm"),
           ("Thank you for applying to Rubrik", "Your application has been received and will be reviewed.",
            "no-reply@us.greenhouse-mail.io", "Rubrik Job Board"),
           ("Got your application for Strategy & Operations Working Student (remote) at Clera", "Application received",
            "Daniel <daniel@clera-talents.com>", "Clera")]
    for subject, body, sender, company in yes:
        assert confirm.is_thanks_for(subject, body, sender, company), company
    no = [("Thank you for applying to Navan", "Your application has been received.", "no-reply@greenhouse-mail.io", "Rubrik"),
          ("Your Rubrik interview", "Let's set a time.", "recruiting@rubrik.com", "Rubrik"),
          ("Security code for your application to Roblox", "Enter this code", "no-reply@greenhouse-mail.io", "Roblox")]
    for subject, body, sender, company in no:
        assert not confirm.is_thanks_for(subject, body, sender, company), subject


def test_personal_details_come_from_secrets_and_stay_out_of_the_log():
    from engine.apply import answers as A
    import yaml
    raw = yaml.safe_load((ROOT / "apply" / "answers.yaml").read_text())
    assert raw["identity"]["phone"] == "${APPLICANT_PHONE}" and raw["location"]["street_address"] == "${APPLICANT_STREET_ADDRESS}"
    saved = {k: os.environ.pop(k, None) for k in ("APPLICANT_PHONE", "APPLICANT_EMAIL")}
    try:
        a = A.load_answers()
        assert a["identity"]["phone"] == "SET_ME" and a["identity"]["email"] == "SET_ME", "a missing secret stops forms, never blank"
        os.environ["APPLICANT_PHONE"], os.environ["APPLICANT_EMAIL"] = "555-010-0199", "x@example.com"
        a = A.load_answers()
        assert a["identity"]["phone"] == "555-010-0199" and a["identity"]["email"] == "x@example.com"
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    with Tmp():
        ledger.append({"key": "gh:1", "status": "submitted", "answers": [
            {"label": "Phone Number", "value": "555-010-0199"}, {"label": "Email", "value": "x@example.com"},
            {"label": "Address Line 1", "value": "1 Test Street"}, {"label": "First Name", "value": "Ahson"}]})
        logged = (ledger.APPLY / "log.jsonl").read_text()
        assert "555-010-0199" not in logged and "x@example.com" not in logged and "1 Test Street" not in logged
        assert "Ahson" in logged


def test_gpa_only_where_the_form_requires_it():
    from engine.apply import answers as A, brain
    from engine.apply.adapters.base import Field
    ans = A.load_answers(ROOT / "apply" / "answers.yaml")
    row = {"key": "gh:7", "company": "Acme", "title": "PM Intern", "city": "Toronto, ON", "country": "CA",
           "graduation": "Dec 2027", "status": "ready", "notes": [], "tier": 0, "url": "https://x"}
    opt = Field(id="g1", label="GPA", kind="text", required=False)
    opt2 = Field(id="g2", label="Cumulative GPA (optional)", kind="number", required=False)
    req = Field(id="g3", label="What is your GPA?", kind="text", required=True)
    old = brain.ask
    brain.ask = lambda row, qs, answers, text: {x["id"]: {"kind": "short", "value": "3.9", "why": ""} for x in qs}
    try:
        d, _ = run.decide_answers([opt, opt2, req], A.Context(ans, row), row, ans,
                                  cached={"GPA": {"value": "3.9", "source": "llm"}})
    finally:
        brain.ask = old
    got = {f.id: a for f, a in d}
    assert got["g1"].value in (None, "") and got["g2"].value in (None, ""), "an optional GPA box stays empty"
    assert got["g3"].value not in (None, ""), "a required GPA box is filled"


def test_inbox_check_matches_whole_company_names():
    """KIN was marked sent from a Modal mail: "kin" sat inside another word. Whole names only."""
    from engine.apply import confirm
    assert not confirm.is_thanks_for("Regarding your application to Modal", "Thank you for applying. We are thinking it over.",
                                     "Modal Hiring Team <no-reply@ashbyhq.com>", "KIN")
    assert confirm.is_thanks_for("Thank you for applying to Kin", "", "no-reply@ashbyhq.com", "KIN")
    assert confirm.is_thanks_for("Thanks for applying", "Thank you for your application to Air Capture.", "x", "Aircapture")
    assert confirm.is_thanks_for("Thank you for applying", "", "Paradigm Hiring Team <no-reply@ashbyhq.com>", "Paradigm")
    assert not confirm.is_thanks_for("Thank you for applying to Stripe", "", "x", "Ripe")


def test_military_questions_are_never_answered_yes():
    """Hearst: "National Guard" read as a citizenship question gave Yes to "Have you ever served". Never again."""
    from engine.apply import answers as A
    from engine.apply.adapters.base import Field
    ans = A.load_answers()
    ctx = A.Context(ans, {"company": "Hearst", "country": "US"})
    served = Field(id="m1", label="Have you ever served in the Armed Forces of the United States of America (including "
                   "the Reserves and National Guard)?", kind="combobox", options=["Yes", "No"])
    spouse = Field(id="m2", label="Are you a spouse or partner of someone who has ever served in the Armed Forces of the "
                   "United States of America (including the Reserves and National Guard)?", kind="combobox", options=["Yes", "No"])
    mos = Field(id="m3", label="If yes, please share your military job or specialty (MOS, Rating, AFSC, etc.).", kind="text")
    for f in (served, spouse, mos):
        a = A.answer(f, ctx)
        assert a.value in (None, ""), (f.label[:40], a.value)
    decline = Field(id="m4", label="Have you served in the U.S. military?", kind="select",
                    options=["Yes", "No", "I don't wish to answer"])
    assert A.answer(decline, ctx).value == "I don't wish to answer"
    cit = Field(id="c1", label="Are you a U.S. citizen or national?", kind="radio", options=["Yes", "No"], required=True)
    assert A.answer(cit, ctx).value == A.answer(cit, ctx).value   # citizenship still answered by its own rule
    assert A.answer(cit, ctx).source == "rule"


def test_cover_letter_says_only_what_the_bank_says():
    import yaml
    from engine.apply import cover
    from engine.apply.adapters.base import Field
    bank = yaml.safe_load((ROOT / "bank.yaml").read_text())
    row = {"company": "Acme", "title": "Program Intern", "city": "Berkeley, CA", "graduation": "Dec 2027", "resume": ""}
    text = cover.letter(row, bank)
    texts = {b["text"].strip() for r in bank["roles"] for b in r.get("bullets") or []}
    pts = [l.split(": ", 1)[1] for l in text.splitlines() if l.startswith("- At ")]
    assert pts and all(p in texts for p in pts), "every point is a bank bullet, word for word"
    assert "@" not in text and not any(ch.isdigit() for ch in text.splitlines()[1]), "no contact details in the letter"
    assert "1Password" not in text, "a role that has not started is never used"
    assert cover.wanted(Field(id="cover_letter", label="Cover Letter", kind="file", required=True))
    assert not cover.wanted(Field(id="cover_letter", label="Cover Letter", kind="file", required=False))


def test_inbox_check_is_bounded_and_skips_given_up_presses():
    """The inbox check runs before every apply step: old presses are not searched for, and it stops in time."""
    from engine.apply import confirm
    now = confirm._ts("2026-12-23T16:00:00+00:00")
    rows = [{"key": "ash:old", "status": "needs_you", "company": "OldCo", "title": "PM", "submit_pressed": "2026-12-11T20:44:00Z"},
            {"key": "ash:edge", "status": "needs_you", "company": "EdgeCo", "title": "PM", "submit_pressed": "2026-12-20T04:00:00Z"},
            {"key": "ash:new", "status": "needs_you", "company": "NewCo", "title": "PM", "submit_pressed": "2026-12-23T15:00:00Z"}]
    seen, saved_scan = [], confirm.scan
    with Tmp() as t:
        (t.dir / "queue.json").write_text(json.dumps(rows))
        confirm.scan = lambda rs, log=print, budget=confirm.SCAN_SECONDS: seen.extend(r["key"] for r in rs) or {}
        try:
            confirm.settle(log=lambda *a: None, now=now)
        finally:
            confirm.scan = saved_scan
        notes = {r["key"]: r.get("note", "") for r in ledger.read_queue()}
    assert sorted(seen) == ["ash:edge", "ash:new"], f"only presses from the last {confirm.SEARCH_DAYS} days are searched: {seen}"
    assert "no confirmation e-mail" in notes["ash:old"] and "no confirmation e-mail" in notes["ash:edge"]
    assert "no confirmation e-mail" not in notes["ash:new"], "a fresh press is not given up on"

    clock = [1000.0]
    class Box:   # an inbox of 50 unrelated mails per folder, 10 seconds a fetch
        def __init__(self, host, timeout=30): pass
        def login(self, user, password): return "OK", []
        def select(self, folder, readonly=True): return "OK", [b"50"]
        def search(self, charset, criteria): return "OK", [b" ".join(str(i).encode() for i in range(1, 51))]
        def fetch(self, mid, what):
            clock[0] += 10
            return "OK", [(b"1 (RFC822)", b"From: news@example.com\r\nSubject: Weekly digest\r\n\r\nNothing here.")]
        def logout(self): return "OK", []
    saved = (confirm.imaplib, confirm.time, {k: os.environ.get(k) for k in ("GMAIL_USER", "GMAIL_APP_PASSWORD")})
    confirm.imaplib = SimpleNamespace(IMAP4_SSL=Box)
    confirm.time = SimpleNamespace(time=lambda: clock[0], strftime=confirm.time.strftime, gmtime=confirm.time.gmtime)
    os.environ.update(GMAIL_USER="me@example.com", GMAIL_APP_PASSWORD="x")
    logged: list[str] = []
    try:
        found = confirm.scan(rows[2:], log=logged.append, budget=30)
    finally:
        confirm.imaplib, confirm.time = saved[0], saved[1]
        for k, v in saved[2].items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    assert found == {} and clock[0] - 1000.0 <= 40, f"stopped near the budget, not after all 150 mails ({clock[0] - 1000.0:.0f} s)"
    assert any("stopped after 30 s" in m for m in logged), logged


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
    sys.exit(1 if failed else 0)
