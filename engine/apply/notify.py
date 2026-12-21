"""Telegram messages for the apply step (text, and a screenshot when there is one)."""
from __future__ import annotations

import html
import os
import re
import time

import requests


def _creds():
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()


def _post(token: str, method: str, timeout: int = 30, **kw) -> bool:
    for attempt in (1, 2):   # one retry: a dropped connection is not a reason to lose the message
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/{method}", timeout=timeout, **kw)
            return r.status_code == 200
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(3)
            if "files" in kw:   # a file handle cannot be re-read: let the caller fall back to text
                raise
    return False


def _chunks(text: str, limit: int = 3900) -> list[str]:
    """Split on line breaks so no chunk cuts an HTML tag or entity in half."""
    out, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    return out + ([cur] if cur else [])


def _ntfy(text: str, url: str | None, silent: bool) -> bool:
    """A text-only copy for ntfy (headline, company, role, link): no picture, no answers, no personal data."""
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return False
    server = (os.environ.get("NTFY_SERVER", "") or "https://ntfy.sh").rstrip("/")
    head = html.unescape(re.sub(r"<[^>]+>", "", text.split("\n", 1)[0]))
    headers = {"Title": head[:120], "Priority": "2" if silent else "3"}
    if url:
        headers["Click"] = url
    tok = os.environ.get("NTFY_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    try:
        r = requests.post(f"{server}/{topic}", data=head.encode(), headers=headers, timeout=20)
        return r.status_code == 200
    except requests.RequestException:
        return False


def send(text: str, photo: str | None = None, url: str | None = None, silent: bool = False,
         markup: dict | None = None) -> bool:
    """Telegram: the screenshot with a short caption (the first lines), then the rest of the text in full,
    split under Telegram's limit. ntfy, when configured, gets the headline only."""
    token, chat = _creds()
    if not (token and chat):
        print("[notify] " + text.replace("\n", " | ")[:300], flush=True)
        return _ntfy(text, url, silent)
    if markup is None:   # a caller's own buttons (tap.py's card) replace the default "Open posting" one
        markup = {"inline_keyboard": [[{"text": "Open posting", "url": url}]]} if url else None
    ok = False
    try:
        rest = text
        if photo and os.path.exists(photo):
            head = "\n".join(text.split("\n")[:3])[:900]   # headline, place, note: never cut inside a tag
            data = {"chat_id": chat, "caption": head, "parse_mode": "HTML", "disable_notification": silent}
            # A full-page screenshot is often too tall for a Telegram photo; a document has no such limit.
            for method, field in (("sendPhoto", "photo"), ("sendDocument", "document")):
                with open(photo, "rb") as fh:
                    if _post(token, method, 90, data=data, files={field: (os.path.basename(photo), fh, "image/png")}):
                        ok = True
                        break
            if ok:
                rest = "\n".join(text.split("\n")[3:]).strip()
        for i, chunk in enumerate(_chunks(rest)):
            payload = {"chat_id": chat, "text": chunk, "parse_mode": "HTML", "disable_web_page_preview": True,
                       "disable_notification": silent}
            if markup and i == 0:
                payload["reply_markup"] = markup
            ok = _post(token, "sendMessage", 30, json=payload) or ok
        _ntfy(text, url, silent)
        return ok
    except requests.RequestException as e:
        print(f"[notify] telegram failed: {type(e).__name__}", flush=True)
        return ok


def esc(s) -> str:
    return html.escape(str(s or ""))


def result_message(row: dict, status: str, note: str, answered: list[dict], where: str) -> str:
    head = {"submitted": "✅ Applied", "needs_you": "✋ Needs you", "needs_local": "💻 Needs your computer",
            "closed": "🚫 Closed", "capped": "⏸ Cap reached", "duplicate": "↩️ Already applied",
            "deferred": "⏳ Deferred", "error": "⚠️ Error", "filled": "📝 Filled, not submitted",
            "skipped": "⏭ Skipped", "awaiting_tap": "👆 Waiting for your tap"}.get(status, status)
    lines = [f"<b>{head}</b> · {esc(row.get('company'))}: {esc(row.get('title'))}",
             f"📍 {esc(row.get('city') or row.get('location') or '')} · grad {esc(row.get('graduation') or '')} · {where}"]
    if note:
        lines.append(esc(note))
    drafted = [a for a in answered if a.get("source") in ("llm", "draft")]
    if drafted:
        lines.append("")
        lines.append("<b>Written and chosen answers</b> (Claude, or the bank when Claude is off)")
        for a in drafted:   # every answer Claude chose, in full: this is what you correct answers.yaml from
            v = str(a.get("value") or "")
            lines.append(f"• {esc(a.get('label')[:100])} → {esc(v[:600])}")
    assumed = [a for a in answered if a.get("source") == "assumed"]
    if assumed:
        lines.append("")
        lines.append("<b>Assumed (correct answers.yaml if wrong)</b>")
        for a in assumed:
            lines.append(f"• {esc(str(a.get('label') or '')[:100])} → {esc(str(a.get('value') or ''))[:80]}")
    missing = [a for a in answered if a.get("source") in ("unknown", "set_me") and a.get("required")]
    if missing:
        lines.append("")
        lines.append("<b>Still needs an answer</b>")
        for a in missing:
            lines.append(f"• {esc(str(a.get('label') or '')[:120])}" + (f" ({esc(a.get('note'))})" if a.get("note") else ""))
    return "\n".join(lines)


def digest_message(items: list[dict], where: str) -> str:
    """One message for everything in a run that did not go through: what stopped it and the link, nothing more.
    (The rows that were submitted get their own message, with the answers to look over.)"""
    head = {"needs_you": "✋ Needs you", "needs_local": "💻 Needs your computer", "closed": "🚫 Closed", "capped": "⏸ Cap reached",
            "duplicate": "↩️ Already applied", "error": "⚠️ Error", "skipped": "⏭ Skipped", "deferred": "⏳ Deferred"}
    lines = [f"<b>Not submitted this run ({len(items)})</b> · {esc(where)}"]
    for it in items:
        row, status, note = it["row"], it["status"], it.get("note") or ""
        lines.append("")
        lines.append(f"{head.get(status, status)} · <b>{esc(row.get('company'))}</b>: {esc(row.get('title'))}")
        if note:
            lines.append(esc(note[:300]))
        if row.get("url"):
            lines.append(esc(row["url"]))
    return "\n".join(lines)
