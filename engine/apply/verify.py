"""The e-mailed verification code a job board asks for at submit.

Greenhouse (Dec 2026) replies to the first press of "Submit application" with "A verification code was sent to
<email>. To submit your application, enter the 8-character code to confirm you're a human", eight boxes, and
only then accepts the application. The code is read from his inbox over IMAP (GMAIL_USER + GMAIL_APP_PASSWORD,
a Google app password; IMAP_HOST for another provider), or, failing that, asked for on Telegram and awaited.

    code, how = fetch("Smartsheet", since=time.time() - 30)      # ("AB12CD34", "inbox") or (None, "why not")
"""
from __future__ import annotations

import email
import imaplib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

from . import notify

SENDER_HINT = re.compile(r"greenhouse|no-?reply|verif|recruit|careers|talent|apply|jobs", re.I)
SUBJECT_HINT = re.compile(r"verif|code|confirm|security|one[- ]time|application", re.I)


def imap_configured() -> bool:
    return bool((os.environ.get("GMAIL_USER") or os.environ.get("IMAP_USER")) and
                (os.environ.get("GMAIL_APP_PASSWORD") or os.environ.get("IMAP_PASSWORD")))


def telegram_configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def codes_in(text: str, length: int = 8) -> list[str]:
    """Eight-character codes in a message, the ones named near the word 'code' first; never a plain word."""
    text = text or ""
    found: list[str] = []
    for m in re.finditer(r"(?<![A-Za-z0-9])([A-Z0-9]{%d})(?![A-Za-z0-9])" % length, text):
        tok = m.group(1)
        if tok.isalpha() and tok.lower() in COMMON_WORDS:
            continue
        near = text[max(0, m.start() - 120): m.end() + 40].lower()
        score = (2 if re.search(r"\bcode\b", near) else 0) + (1 if any(c.isdigit() for c in tok) else 0)
        found.append((score, m.start(), tok))
    found.sort(key=lambda x: (-x[0], x[1]))
    out: list[str] = []
    for _, _, tok in found:
        if tok not in out:
            out.append(tok)
    return out


COMMON_WORDS = {"security", "verified", "complete", "continue", "position", "schedule", "greenhouse", "interview",
                "applying", "received", "question", "response", "internal", "possible", "required", "download",
                "feedback", "password", "recruiter", "candidate", "activity", "settings", "unsubscribe", "privacy"}


def _decode(h) -> str:
    try:
        return str(make_header(decode_header(h or "")))
    except Exception:  # noqa: BLE001
        return str(h or "")


def _text_of(msg) -> str:
    parts = []
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            raw = part.get_payload(decode=True) or b""
            txt = raw.decode(part.get_content_charset() or "utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            continue
        if ctype == "text/html":
            txt = re.sub(r"<style.*?</style>|<script.*?</script>", " ", txt, flags=re.S | re.I)
            txt = re.sub(r"<[^>]+>", " ", txt)
            txt = re.sub(r"&nbsp;|&#160;", " ", txt)
        parts.append(txt)
    return re.sub(r"[ \t]+", " ", "\n".join(parts))


_used: set[str] = set()   # codes already typed in this run: never typed again (one run presses several forms)


def _other_company(subject: str, body: str, company: str) -> bool:
    """A Greenhouse code mail names its company ('Security code for your application to Navan'): one that names
    another company is not this form's code, however fresh it is."""
    if not company:
        return False
    m = re.search(r"application (?:to|at|with|for) (.+?)\s*$", subject, re.I) or re.search(r"application (?:to|at|with|for) ([^.\n]{2,60})", body[:400], re.I)
    if not m:
        return False
    named, mine = re.sub(r"[^a-z0-9]", "", m.group(1).lower()), re.sub(r"[^a-z0-9]", "", company.lower())
    return bool(named and mine and mine[:5] not in named and named[:5] not in mine)


def from_inbox(since: float, company: str = "", length: int = 8, timeout: int = 480, poll: int = 15,
               log=print, exclude=()) -> tuple[str | None, str]:
    """Poll the inbox (and the spam folder) for a message newer than `since` that carries a code."""
    user = os.environ.get("GMAIL_USER") or os.environ.get("IMAP_USER") or ""
    password = os.environ.get("GMAIL_APP_PASSWORD") or os.environ.get("IMAP_PASSWORD") or ""
    host = os.environ.get("IMAP_HOST") or "imap.gmail.com"
    if not (user and password):
        return None, "no inbox credentials (GMAIL_USER and GMAIL_APP_PASSWORD)"
    deadline = time.time() + timeout
    since_day = time.strftime("%d-%b-%Y", time.gmtime(since - 86400))
    seen: set[str] = set()
    last_err = ""
    while time.time() < deadline:
        try:
            box = imaplib.IMAP4_SSL(host, timeout=30)
            box.login(user, password)
            for folder in ("INBOX", "[Gmail]/Spam", "Junk", "Spam"):
                try:
                    ok, _ = box.select(f'"{folder}"', readonly=True)
                except Exception:  # noqa: BLE001
                    continue
                if ok != "OK":
                    continue
                ok, data = box.search(None, f'(SINCE "{since_day}")')
                if ok != "OK" or not data or not data[0]:
                    continue
                ids = data[0].split()[-40:]
                for mid in reversed(ids):
                    key = f"{folder}:{mid.decode()}"
                    if key in seen:
                        continue
                    ok, raw = box.fetch(mid, "(RFC822)")
                    if ok != "OK" or not raw or not isinstance(raw[0], tuple):
                        continue
                    msg = email.message_from_bytes(raw[0][1])
                    try:
                        when = parsedate_to_datetime(msg.get("Date", "")).timestamp()
                    except Exception:  # noqa: BLE001
                        when = time.time()
                    if when < since - 60:   # older than the press (a minute of clock slack)
                        seen.add(key)
                        continue
                    sender, subject = _decode(msg.get("From", "")), _decode(msg.get("Subject", ""))
                    body = _text_of(msg)
                    hinted = SENDER_HINT.search(sender) or SUBJECT_HINT.search(subject)
                    if company and company.lower()[:6] not in (subject + body).lower() and not SENDER_HINT.search(sender):
                        hinted = hinted and re.search(r"verif|code", subject + body[:600], re.I)
                    if _other_company(subject, body, company):
                        seen.add(key)
                        continue
                    codes = [c for c in (codes_in(subject + "\n" + body, length) if hinted else []) if c not in _used and c not in exclude]
                    seen.add(key)
                    if codes:
                        log(f"[verify] code from {sender[:60]!r} / {subject[:80]!r}")
                        try:
                            box.logout()
                        except Exception:  # noqa: BLE001
                            pass
                        return codes[0], "inbox"
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            last_err = f"{type(e).__name__}: {str(e)[:120]}"
            log(f"[verify] inbox: {last_err}")
            if re.search(r"AUTHENTICATIONFAILED|Invalid credentials|LOGIN failed", last_err, re.I):
                return None, "the inbox refused the login (check GMAIL_USER and the app password)"
        time.sleep(poll)
    return None, f"no code in the inbox within {timeout // 60} minutes" + (f" ({last_err})" if last_err else "")


def _tg(method: str, **params):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=40) as r:
        return json.loads(r.read().decode())


_quiet_on_telegram = False   # one unanswered ask per run: the rows after it do not wait on him again

# Words the watcher's bot answers (job-watcher/tools/bot.py): a reply that starts with one is a command to the
# bot ("applied 3", "recent 3d"), never a code.
BOT_WORDS = {"p1", "p2", "recent", "list", "applied", "submitted", "todo", "stats", "status", "help", "start", "commands"}


def _updates() -> list[dict]:
    """Pending Telegram updates, read without confirming any: the watcher's bot reads the same queue for
    commands (an offset here would delete them). While we wait, the board's caption tells the bot to stop
    reading (board.waiting), so a code he sends stays in the queue for us."""
    try:
        return _tg("getUpdates", timeout=0).get("result", []) or []
    except urllib.error.HTTPError as e:
        if e.code == 409:   # the bot's own poll was running (it had not seen the signal yet): try again
            return []
        raise


def code_in(text: str, length: int = 8) -> str | None:
    """The code in a reply ("ab12 cd34", "AB12-CD34", "Qwertyui"), upper-cased; None for anything else."""
    m = re.match(r"^\s*/?([A-Za-z]+[0-9]?)\b", text or "")
    if m and m.group(1).lower() in BOT_WORDS:
        return None
    t = re.sub(r"[\s\-]", "", text or "")
    if not re.match(r"^[A-Za-z0-9]{%d}$" % length, t):
        return None
    return t.upper()


def from_telegram(prompt: str, timeout: int = 360, length: int = 8, log=print, poll: float = 3.0) -> tuple[str | None, str]:
    """Ask on Telegram and wait for a reply that looks like a code (spaces and dashes ignored)."""
    if not telegram_configured():
        return None, "no Telegram bot"
    chat = str(os.environ.get("TELEGRAM_CHAT_ID"))
    try:
        base = max([u["update_id"] for u in _updates()] + [-1])
    except Exception as e:  # noqa: BLE001
        return None, f"Telegram: {type(e).__name__}"
    from . import board   # the bot stops reading the chat while the board's caption says we are waiting
    asked = time.time()
    signalled = board.waiting(True, until=asked + timeout)
    if not signalled:     # no board to carry the signal: post one, then try again
        log(f"[verify] board: {board.publish()}")
        signalled = board.waiting(True, until=asked + timeout)
    if not signalled:     # the bot would read his reply first: do not ask (the row waits and is tried again)
        return None, "no pinned board in Telegram to hold the bot back, so no code was asked for there"
    try:
        if not notify.send(prompt):
            return None, "the Telegram ask could not be sent"
        deadline = asked + timeout
        while time.time() < deadline:
            time.sleep(poll)
            try:
                ups = _updates()
            except Exception as e:  # noqa: BLE001
                log(f"[verify] telegram: {type(e).__name__}")
                time.sleep(5)
                continue
            for u in sorted(ups, key=lambda u: u["update_id"]):
                if u["update_id"] <= base:
                    continue
                msg = u.get("message") or u.get("edited_message") or {}
                if str((msg.get("chat") or {}).get("id")) != chat or (msg.get("edit_date") or msg.get("date") or asked) < asked - 5:
                    continue
                code = code_in(msg.get("text") or "", length)
                if code:
                    return code, "telegram"
        return None, f"no reply on Telegram within {timeout // 60} minutes"
    finally:
        if signalled:
            board.waiting(False)


def fetch(company: str, since: float, email_addr: str = "", length: int = 8, log=print, exclude=(),
          timeout: int = 480) -> tuple[str | None, str]:
    """The code, from the inbox first, then from him on Telegram; (None, why) when neither gives one in time."""
    reasons = []
    if imap_configured():
        code, how = from_inbox(since, company, length, timeout=timeout, log=log, exclude=exclude)
        if code:
            _used.add(code)
            return code, how
        reasons.append(how)
    else:
        reasons.append("no inbox credentials (GMAIL_USER and GMAIL_APP_PASSWORD)")
    global _quiet_on_telegram
    if telegram_configured() and not _quiet_on_telegram:
        prompt = (f"🔐 {notify.esc(company)}: the job board e-mailed a {length}-character verification code to "
                  f"{notify.esc(email_addr or 'you')}. Reply with the code here within 6 minutes and the application goes through.")
        code, how = from_telegram(prompt, length=length, log=log)
        if code:
            _used.add(code)
            return code, how
        _quiet_on_telegram = True
        reasons.append(how)
    elif _quiet_on_telegram:
        reasons.append("not asked on Telegram again this run (an earlier ask went unanswered)")
    return None, "; ".join(reasons)
