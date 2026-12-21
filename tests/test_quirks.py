#!/usr/bin/env python3
"""Form quirks behind the "fields the cloud browser could not fill" rows (Stripe, Cohere, Crusoe, InterSystems,
Opusclip): a box that keeps only key presses, a character limit, a dropdown that shows its choice late, and a
school list that names the school differently. Local fixture, no network.

    python3 tests/test_quirks.py
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.apply.adapters.greenhouse import Greenhouse  # noqa: E402

QUIRKS = (ROOT / "tests" / "fixtures" / "greenhouse" / "quirks.html").as_uri()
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


def opened():
    page = browser().new_page()
    page.set_default_timeout(15000)
    a = Greenhouse()
    res = a.open(page, {"url": QUIRKS, "apply_url": QUIRKS})
    assert res.ok, res
    return a, page, {f.id: f for f in a.fields(page)}


def field(fs, word):
    return next(f for f in fs.values() if word.lower() in (f.label + " " + f.id).lower())


def test_key_press_only_box():
    a, page, fs = opened()
    a.fill(page, field(fs, "employer"), "Wilfrid Laurier University")
    assert page.input_value("#employer") == "Wilfrid Laurier University"
    page.close()


def test_character_limit_cuts_at_a_word():
    a, page, fs = opened()
    long = "I want to build products that move money for millions of people every single day."
    a.fill(page, field(fs, "why"), long)
    got = page.input_value("#why")
    assert len(got) <= 60 and long.startswith(got) and not got.endswith(" "), got
    page.close()


def test_choice_shown_late_still_counts():
    a, page, fs = opened()
    a.fill(page, field(fs, "slow"), "Toronto, ON")
    assert page.locator("[data-select=slow] .select__single-value").inner_text() == "Toronto, Ontario, Canada"
    page.close()


def test_school_listed_without_university():
    a, page, fs = opened()
    a.fill(page, field(fs, "school"), "Wilfrid Laurier University")
    assert page.locator("[data-select=school] .select__single-value").inner_text() == "Wilfrid Laurier"
    page.close()


def test_impossible_school_still_fails():
    a, page, fs = opened()
    try:
        a.fill(page, field(fs, "school"), "Hogwarts School")
    except RuntimeError:
        pass
    else:
        raise AssertionError("an impossible school must still raise")
    page.close()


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
