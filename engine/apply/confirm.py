"""Settle the "submit pressed, no confirmation" rows from your inbox.

When the button was pressed but no thank-you page showed (status needs_you with submit_pressed), the application
may well have gone through. Before anything else, every run (cloud and Mac) looks in the inbox for the company's
own "thank you for applying" mail sent after the press. Found: the row becomes submitted, with the mail's subject
in the note. Not found after three days: the row says so, so you know to apply again by hand, and it is not searched
for again after the fourth. The check reads newest mail first and stops after two minutes. Nothing is pressed.

Needs the inbox the codes are read from (GMAIL_USER + GMAIL_APP_PASSWORD, engine/apply/verify.py).

    python -m engine.apply.confirm            # check now and print what changed
"""
from __future__ import annotations

import datetime as dt
import email
import email.utils
import imaplib
import os
import re
import sys
import time

from . import ledger, verify

THANKS = re.compile(r"thank(s| you) for (applying|your application|your interest)|application (has been |was )?(received|submitted)|"
                    r"we('ve| have) received your application|got your application|you applied for|received your application", re.I)
GIVE_UP_DAYS = 3
SEARCH_DAYS = GIVE_UP_DAYS + 1   # presses older than this are not searched for again: they were given up on
SCAN_SECONDS = 120               # the whole inbox check; it runs before every apply step, so it must stay short


def _ts(iso: str) -> float:
    try:
        return dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


GENERIC = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "the", "group", "holdings", "plc", "gmbh",
           "job", "jobs", "board", "careers", "career", "hiring", "recruiting", "talent", "team"}   # "Rubrik Job Board" is Rubrik


def name_pattern(company: str) -> re.Pattern | None:
    """The company's name as whole words ("KIN" must not match inside "thinking"); generic suffixes dropped."""
    words = [w for w in re.findall(r"[a-z0-9]+", (company or "").lower()) if w not in GENERIC] or \
            re.findall(r"[a-z0-9]+", (company or "").lower())
    if not words or len("".join(words)) < 3:
        return None
    return re.compile(r"(?<![a-z0-9])" + r"[^a-z0-9]{0,3}".join(map(re.escape, words)) + r"(?![a-z0-9])")


def is_thanks_for(subject: str, body: str, sender: str, company: str, title: str = "") -> bool:
    """A confirmation for this company: thank-you wording, and the company named as whole words in the subject, the
    body's start or the sender's name (ATS mails come from no-reply@ashbyhq.com with "Paradigm Hiring Team" as the name).
    "AirCapture" also matches "Air Capture" and the other way round."""
    text = f"{subject}\n{body[:1500]}"
    if not THANKS.search(text):
        return False
    pat = name_pattern(company)
    if pat is None:
        return False
    hay = f"{subject} {body[:1500]} {sender}".lower()
    if pat.search(hay):
        return True
    key = _key(company)   # a name written as one word in the mail ("aircapture") or split there ("air capture")
    toks = re.findall(r"[a-z0-9]+", hay)
    return len(key) >= 5 and any("".join(toks[i:i + n]) == key for n in (1, 2, 3) for i in range(len(toks)))


def open_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("status") == "needs_you" and r.get("submit_pressed") and r.get("company")]


def scan(rows: list[dict], log=print, budget: float = SCAN_SECONDS) -> dict:
    """key -> subject of the confirmation found, for the rows given. Reads the inbox, changes nothing there.
    Newest mail first, and never longer than `budget` seconds: what is left is read on the next run."""
    user = os.environ.get("GMAIL_USER") or os.environ.get("IMAP_USER") or ""
    password = os.environ.get("GMAIL_APP_PASSWORD") or os.environ.get("IMAP_PASSWORD") or ""
    host = os.environ.get("IMAP_HOST") or "imap.gmail.com"
    if not (user and password) or not rows:
        return {}
    since = min(_ts(r.get("submit_pressed") if isinstance(r.get("submit_pressed"), str) else r.get("updated", "")) or time.time()
                for r in rows)
    since_day = time.strftime("%d-%b-%Y", time.gmtime(since - 86400))
    found: dict = {}
    deadline, read, out_of_time = time.time() + budget, 0, False
    try:
        box = imaplib.IMAP4_SSL(host, timeout=30)
        box.login(user, password)
        for folder in ("INBOX", "[Gmail]/Spam", "[Gmail]/All Mail"):   # All Mail last: it repeats the inbox
            if out_of_time:
                break
            try:
                ok, _ = box.select(f'"{folder}"', readonly=True)
            except Exception:  # noqa: BLE001
                continue
            if ok != "OK":
                continue
            ok, data = box.search(None, f'(SINCE "{since_day}")')
            if ok != "OK" or not data or not data[0]:
                continue
            for mid in reversed(data[0].split()[-400:]):
                if time.time() > deadline:
                    out_of_time = True
                    log(f"[confirm] inbox: stopped after {budget:.0f} s and {read} message(s); the rest on the next run")
                    break
                read += 1
                ok, raw = box.fetch(mid, "(RFC822)")
                if ok != "OK" or not raw or not isinstance(raw[0], tuple):
                    continue
                msg = email.message_from_bytes(raw[0][1])
                sender, subject = verify._decode(msg.get("From", "")), verify._decode(msg.get("Subject", ""))
                body = verify._text_of(msg)
                try:
                    when = email.utils.parsedate_to_datetime(msg.get("Date", "")).timestamp()
                except Exception:  # noqa: BLE001
                    when = time.time()
                for r in rows:
                    k = r.get("key")
                    if k in found:
                        continue
                    pressed = _ts(r.get("submit_pressed")) if isinstance(r.get("submit_pressed"), str) else _ts(r.get("updated", ""))
                    if when >= pressed - 3600 and is_thanks_for(subject, body, sender, r.get("company") or "", r.get("title") or ""):
                        found[k] = subject[:120]
            if len(found) == len(rows):
                break
        box.logout()
    except Exception as e:  # noqa: BLE001
        log(f"[confirm] inbox: {type(e).__name__}")
    return found


def settle(log=print, now: float | None = None) -> int:
    """Mark confirmed rows submitted, and say plainly on the ones that waited too long. Returns rows changed."""
    now = now or time.time()
    rows = ledger.read_queue()
    todo = open_rows(rows)
    if not todo:
        return 0
    def pressed(r: dict) -> float:   # 0.0 when the press time is unknown
        return _ts(r["submit_pressed"]) if isinstance(r.get("submit_pressed"), str) else 0.0
    # Older presses were given up on (the note says so): searching for them only widens the window every run.
    recent = [r for r in todo if not pressed(r) or now - pressed(r) <= SEARCH_DAYS * 86400]
    found = scan(recent, log=log) if recent else {}
    n = 0
    for r in todo:
        k = r.get("key")
        if k in found:
            ledger.update_queue(k, status="submitted", note=f"confirmed by e-mail after the press: {found[k]}")
            ledger.append({"key": k, "company": r.get("company"), "title": r.get("title"), "url": r.get("url"),
                           "where": "inbox", "status": "submitted", "note": f"confirmed by e-mail: {found[k]}", "answers": [], "shots": []})
            n += 1
        else:
            pressed = _ts(r.get("submit_pressed")) if isinstance(r.get("submit_pressed"), str) else 0
            if pressed and now - pressed > GIVE_UP_DAYS * 86400 and "no confirmation e-mail" not in (r.get("note") or ""):
                ledger.update_queue(k, note=(r.get("note") or "")[:200] +
                                    f"; no confirmation e-mail in {GIVE_UP_DAYS} days: it most likely did not go through, apply by hand")
                n += 1
    if n:
        log(f"[confirm] {len(found)} confirmed by e-mail, {n - len(found)} marked as not confirmed")
    return n


def main(argv=None) -> int:
    if not verify.imap_configured():
        print("[confirm] no inbox credentials (GMAIL_USER and GMAIL_APP_PASSWORD): nothing checked")
        return 0
    settle()
    return 0


if __name__ == "__main__":
    sys.exit(main())
