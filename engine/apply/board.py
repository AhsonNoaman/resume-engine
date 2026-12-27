"""The pinned "applications.csv" in the Telegram chat: every application and what happened to it.

The watcher's bot (job-watcher/tools/bot.py) answers /p1, /p2, /applied and /todo from this file. The two
repositories share no token, so the chat is the one place both can reach: this module keeps one document
pinned there and replaces its contents after every run. Its caption is a one-line summary that Telegram
shows at the top of the chat.

The caption also carries one signal for the bot: while the engine waits for an e-mailed verification code
that he may send on Telegram (verify.py), a line "🔐 Waiting for your code" is added, and the bot stops reading
the chat until it is gone (or seven minutes after the caption was edited, if a run died). The engine and the
bot read one Telegram update queue, and this keeps them from taking each other's messages.

    python -m engine.apply.board        # refresh the pinned board (the pipeline runs this after saving)

The board is found again through the chat's pinned message, so nothing is stored in this repository. Do not
pin other messages in this chat: Telegram reports only the most recently pinned one.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import sys
import time
from collections import Counter

import requests

from . import ledger

FILE_NAME = "applications.csv"
COLUMNS = ["key", "priority", "status", "company", "title", "city", "posted", "updated", "url", "reason"]
WAITING = "🔐 Waiting for your code"
OWNER = "cloud" if os.environ.get("GITHUB_ACTIONS") == "true" else "your computer"   # each runner removes only its own line
WAIT_SECONDS = 420   # the bot ignores a waiting line older than this (a run that died mid-wait)

SYSTEMS = {"workday": "Workday", "workable": "Workable", "rippling": "Rippling", "jazzhr": "JazzHR", "bamboohr": "BambooHR",
           "smartrecruiters": "SmartRecruiters", "icims": "iCIMS", "taleo": "Taleo", "jobvite": "Jobvite",
           "paylocity": "Paylocity", "successfactors": "SuccessFactors", "adp": "ADP", "ultipro": "UKG",
           "the company's own site": "Company site"}


def _creds() -> tuple[str, str]:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()


def _day(ts) -> str:
    try:
        return dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).strftime("%Y-%m-%d") if ts else ""
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _when(r: dict) -> str:
    """When the row last changed (ISO, UTC, to the minute): the status time, else when its resume was built."""
    return str(r.get("updated") or r.get("at") or r.get("built") or "")[:16]


def reason(r: dict) -> str:
    """Why a row is waiting for him, in a few words (empty for rows that are not)."""
    st, n = r.get("status"), (r.get("note") or "").lower()
    if st == "error":
        return "the engine gave up after 3 tries: apply by hand"
    if st == "needs_local":
        if "captcha" in n:
            return "CAPTCHA: your computer"
        if "could not fill" in n:
            return "a field the cloud could not fill: your computer"
        if "could not be attached" in n:
            return "resume upload failed in the cloud: your computer"
        return "your computer"
    if st == "awaiting_tap":
        return "tap Accept terms and submit in Telegram"
    if st != "needs_you":
        return ""
    if r.get("submit_pressed"):
        return "submit was pressed: check your e-mail before applying again"
    if "never-submit list" in n:
        return "on your never-submit list: apply by hand"
    if r.get("code_pending") or "verification code" in n:
        return "e-mailed code not read yet"
    if "made on request" in n:
        return "resume made on request: not applied yet"
    m = re.match(r"^\s*(.{2,40}?):? (?:no automatic adapter|has no adapter)", n)
    if m:
        name = m.group(1).strip()
        return f"{SYSTEMS.get(name, name[:1].upper() + name[1:])}: apply by hand"
    if "could not open" in n:
        return "the form did not open"
    if "could not be attached" in n:
        return "attach the resume yourself"
    if "questions i could not answer" in n or "set_me" in n:
        return "a question needs you"
    if "submit did not confirm" in n:
        return "submit not confirmed"
    return "see Telegram"


def rows_for_board(queue: list[dict] | None = None, log: list[dict] | None = None) -> list[dict]:
    """The queue, plus every submitted application the queue has dropped (it keeps only its newest rows)."""
    queue = ledger.read_queue() if queue is None else queue
    log = ledger.read_ledger() if log is None else log
    have = {r.get("key") for r in queue}
    extra: dict[str, dict] = {}
    for e in log:
        if e.get("status") == "submitted" and e.get("key") and e["key"] not in have:
            extra[e["key"]] = {"key": e["key"], "status": "submitted", "company": e.get("company"), "title": e.get("title"),
                               "url": e.get("url"), "updated": e.get("at")}
    return list(queue) + list(extra.values())


def build_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(COLUMNS)
    for r in sorted(rows, key=_when, reverse=True):
        w.writerow([r.get("key") or "", r.get("priority") or "", r.get("status") or "", r.get("company") or "",
                    r.get("title") or "", r.get("city") or r.get("location") or "", _day(r.get("posted")), _when(r),
                    r.get("url") or r.get("apply_url") or "", reason(r)])
    return out.getvalue()


def caption(rows: list[dict], now: dt.datetime | None = None) -> str:
    c = Counter(r.get("status") for r in rows)
    now = now or dt.datetime.now(dt.timezone.utc)
    return (f"📋 {c['submitted']} applied · ✋ {c['needs_you']} need you · 💻 {c['needs_local']} for your computer · "
            f"⏳ {c['ready'] + c['check']} waiting\n"
            f"Updated {now:%b %d %H:%M} UTC. Ask the bot: /p1 /p2 /recent /applied /todo /stats")


def _api(token: str, method: str, data: dict | None = None, files: dict | None = None, timeout: int = 60) -> dict:
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", data=data, files=files, timeout=timeout)
    except requests.RequestException as e:
        return {"ok": False, "description": type(e).__name__}
    try:
        return r.json()
    except ValueError:
        return {"ok": False, "description": f"HTTP {r.status_code}"}


def _board_message(chat_info: dict) -> dict | None:
    """The chat's most recently pinned message when it is a board this bot posted, else None."""
    msg = (chat_info or {}).get("pinned_message") or {}
    doc = msg.get("document") or {}
    if doc.get("file_name") == FILE_NAME and (msg.get("from") or {}).get("is_bot", True):
        return msg
    return None


def _still_waiting(msg: dict, now: float | None = None) -> bool:
    edited = msg.get("edit_date") or msg.get("date") or 0
    return WAITING in (msg.get("caption") or "") and (now or time.time()) - edited < WAIT_SECONDS


def publish(rows: list[dict] | None = None, now: dt.datetime | None = None) -> str:
    """Replace the pinned board's file and caption; post and pin a new board when there is none.
    Returns what happened, for the log (never the rows themselves)."""
    token, chat = _creds()
    if not (token and chat):
        return "no Telegram bot"
    rows = rows_for_board() if rows is None else rows
    body = build_csv(rows).encode("utf-8")
    cap = caption(rows, now)
    info = _api(token, "getChat", {"chat_id": chat})
    if not info.get("ok"):
        # without the chat's pinned message we cannot tell whether a board exists: posting a new one could
        # leave two, so this run leaves the board as it is
        return f"skipped: getChat failed ({info.get('description', '?')})"
    old = _board_message(info.get("result") or {})
    if old:
        if _still_waiting(old):   # a runner is waiting for a code right now: keep its signal to the bot
            cap += "".join("\n" + ln for ln in (old.get("caption") or "").split("\n") if WAITING in ln)
        media = {"type": "document", "media": "attach://document", "caption": cap}
        res = _api(token, "editMessageMedia", {"chat_id": chat, "message_id": old["message_id"], "media": json.dumps(media)},
                   files={"document": (FILE_NAME, body, "text/csv")})
        if res.get("ok") or "not modified" in str(res.get("description", "")):
            return f"updated ({len(rows)} rows)"
    res = _api(token, "sendDocument", {"chat_id": chat, "caption": cap, "disable_notification": "true"},
               files={"document": (FILE_NAME, body, "text/csv")})
    if not res.get("ok"):
        return f"failed: {res.get('description', '?')}"
    new_id = res["result"]["message_id"]
    pin = _api(token, "pinChatMessage", {"chat_id": chat, "message_id": new_id, "disable_notification": "true"})
    if not pin.get("ok"):   # an unpinned board helps nobody: take it back and leave the old one where it is
        _api(token, "deleteMessage", {"chat_id": chat, "message_id": new_id})
        return f"failed: pin ({pin.get('description', '?')})"
    if old and old.get("message_id") != new_id:   # the old board could not be edited: take it down
        _api(token, "unpinChatMessage", {"chat_id": chat, "message_id": old["message_id"]})
        _api(token, "deleteMessage", {"chat_id": chat, "message_id": old["message_id"]})
    return f"posted ({len(rows)} rows)"


def waiting(on: bool, until: float | None = None) -> bool:
    """Add (or remove) the waiting line on the pinned board's caption: the bot stops reading the chat while
    it is there, so a code he sends goes to the engine. False when there is no board to carry the signal."""
    token, chat = _creds()
    if not (token and chat):
        return False
    info = _api(token, "getChat", {"chat_id": chat}, timeout=20)
    msg = _board_message((info.get("result") or {}) if info.get("ok") else {})
    if not msg:
        return False
    mine = f"{WAITING} ({OWNER})"
    lines = [ln for ln in (msg.get("caption") or "").split("\n") if not ln.startswith(mine)]
    if on:
        end = dt.datetime.fromtimestamp(until or time.time() + 360, dt.timezone.utc)
        lines.append(f"{mine} until {end:%H:%M} UTC; the bot answers again after")
    res = _api(token, "editMessageCaption", {"chat_id": chat, "message_id": msg["message_id"], "caption": "\n".join(lines)},
               timeout=20)
    return bool(res.get("ok")) or "not modified" in str(res.get("description", ""))


def main(argv=None) -> int:
    result = publish()
    print(f"[board] {result}", flush=True)
    return 0 if not result.startswith("failed") else 1


if __name__ == "__main__":
    sys.exit(main())
