"""Tap-to-submit: the second path, for the forms the machine can fill but does not submit by itself
(a system with no adapter, such as Workday or a company's own site, filled on your Mac).

The runner fills the form to its last step and stops. A Telegram card shows every answer it filled and the
terms text, with two buttons: "Accept terms and submit" and "Skip". Your tap reaches this repository as a
`job-tap` dispatch from the watcher's bot (job-watcher/tools/bot.py) and is written to apply/taps.json by
.github/workflows/tap.yml. On the Mac's next run the row is filled again; when the answers and terms still give
the same fingerprint as the card you tapped, the terms boxes are ticked and the form is submitted. When anything
differs, a new card is sent instead and nothing is submitted.

Nothing here changes the existing auto-submit path: Greenhouse, Lever and Ashby rows go exactly as before.

    python -m engine.apply.tap record --key gh:123 --fp ab12cd34 --action submit   # what tap.yml runs
    python -m engine.apply.tap list                                                # taps waiting for the Mac
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

from . import ledger, notify

TAPS = ledger.APPLY / "taps.json"
STATUS = "awaiting_tap"
ACTIONS = ("submit", "skip")
CALLBACK_RX = re.compile(r"^tap:(submit|skip):([A-Za-z0-9:_\-.]{1,40}):([0-9a-f]{8})$")
TERMS_RX = re.compile(r"\b(terms|agree|consent|privacy|policy|acknowledg\w*|certif\w*|attest\w*|accurate|truthful|"
                      r"declar\w*|authori[sz]e)\b", re.I)
# What goes first on the card: the answers that state something about you, so they are read before anything else
KEY_RX = re.compile(r"citizen|authori[sz]|sponsor|visa|work permit|export|sanction|embargo|cuba|iran|north korea|syria|"
                    r"u\.?s\.? person|clearance|age\b|18|21|criminal|convict|felony|driv|licen[sc]e|reside|live in|"
                    r"located|relocat|language|fluent|degree|graduat|salary|compensation", re.I)


def enabled() -> bool:
    return os.environ.get("APPLY_TAP", "true").strip().lower() not in ("false", "0", "no")


# ------------------------------------------------------------------ fingerprint
def fingerprint(key: str, answers: list[dict], terms: list[dict]) -> str:
    """8 hex characters over the posting, every answer shown and every terms item shown. The same form filled the
    same way gives the same fingerprint on the next run; any changed answer or terms text gives another."""
    body = {"key": key,
            "answers": sorted((str(a.get("label") or ""), str(a.get("value") or "")) for a in answers),
            "terms": sorted((str(t.get("label") or ""), str(t.get("url") or ""), str(t.get("text") or "")[:3000]) for t in terms)}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]


def callback(action: str, key: str, fp: str) -> str:
    data = f"tap:{action}:{key}:{fp}"
    if len(data.encode()) > 64:   # Telegram's limit on callback data
        raise ValueError(f"callback data too long for Telegram ({len(data.encode())} bytes): {data}")
    return data


def parse_callback(data: str) -> dict | None:
    m = CALLBACK_RX.match(data or "")
    return {"action": m.group(1), "key": m.group(2), "fp": m.group(3)} if m else None


# ------------------------------------------------------------------ terms on the page
def terms_items(page, fields) -> list[dict]:
    """The terms and attestation checkboxes on the form: their label, the link in or next to the label, and the
    text of that page (first 3,000 characters). Best effort: a link that will not load still shows as a link."""
    out = []
    for f in fields:
        if f.kind != "checkbox" or not TERMS_RX.search(f.label or ""):
            continue
        item = {"id": f.id, "label": (f.label or "")[:400], "url": "", "text": ""}
        try:
            item["url"] = f.locator.first.evaluate(
                "el => { const box = el.closest('label, fieldset, div') || el.parentElement;"
                " const a = box && box.querySelector('a[href]'); return a ? a.href : ''; }") or ""
        except Exception:  # noqa: BLE001
            pass
        if item["url"].startswith("http"):
            try:
                p = page.context.new_page()
                p.goto(item["url"], timeout=20000, wait_until="domcontentloaded")
                item["text"] = re.sub(r"\s+\n", "\n", p.inner_text("body") or "")[:3000]
                p.close()
            except Exception:  # noqa: BLE001
                pass
        out.append(item)
    return out


def tick_terms(adapter, page, fields, terms: list[dict]) -> int:
    """After your tap: tick the terms boxes the card showed you. Returns how many were ticked."""
    ids, n = {t["id"] for t in terms}, 0
    for f in fields:
        if f.id in ids:
            adapter.fill(page, f, True)
            n += 1
    return n


# ------------------------------------------------------------------ the Telegram card
STAGES = {   # what a tap on the card does: (headline, the button, the closing line)
    "submit": ("Ready for your tap", "✅ Accept terms and submit",
               "Accept terms and submit: your tap agrees to the terms above and submits these answers as yours. "
               "It goes on your Mac's next run, and only if nothing on the form changed."),
    "terms": ("A terms box needs your tap", "✅ Accept terms and continue",
              "Accept terms and continue: your tap agrees to the terms above, and your Mac's next run carries on to the "
              "review page. Nothing is submitted yet: you get one more card with every answer first."),
    "account": ("New account needs your tap", "✅ Create account and continue",
                "Create account and continue: your tap makes this site's account with the e-mail above and agrees to its "
                "terms, on your Mac's next run. Nothing is submitted yet."),
}


def card_text(row: dict, answers: list[dict], terms: list[dict], system: str, stage: str = "submit") -> str:
    esc = notify.esc
    head, _, closing = STAGES.get(stage, STAGES["submit"])
    where = "filled to the last step, not submitted" if stage == "submit" else "not submitted"
    lines = [f"<b>👆 {head}</b> · {esc(row.get('company'))}: {esc(row.get('title'))}",
             f"📍 {esc(row.get('city') or row.get('location') or '')} · {esc(system)} · {where}"]
    shown = [a for a in answers if a.get("value") not in (None, "", False)]
    key_ones = [a for a in shown if KEY_RX.search(a.get("label") or "") or a.get("source") == "assumed"]
    rest = [a for a in shown if a not in key_ones]
    if key_ones:
        lines += ["", "<b>Check these first</b>"]
        for a in key_ones:
            mark = " (guessed)" if a.get("source") == "assumed" else ""
            lines.append(f"• {esc(str(a.get('label'))[:110])} → <b>{esc(str(a.get('value'))[:160])}</b>{mark}")
    if rest:
        lines += ["", "<b>Everything else filled</b>"]
        for a in rest:
            lines.append(f"• {esc(str(a.get('label'))[:90])} → {esc(str(a.get('value'))[:200])}")
    if terms:
        lines += ["", "<b>Terms you would accept</b>"]
        for t in terms:
            lines.append(f"• {esc(t['label'][:300])}")
            if t.get("url"):
                lines.append(f"  {esc(t['url'])}")
            if t.get("text"):
                lines.append(f"<blockquote expandable>{esc(t['text'][:3000])}</blockquote>")
    else:
        lines += ["", "No terms box on this form."]
    lines += ["", closing]
    return "\n".join(lines)


def send_card(row: dict, answers: list[dict], terms: list[dict], system: str, fp: str, photo: str | None = None,
              stage: str = "submit") -> bool:
    key = row.get("key") or ""
    buttons = [[{"text": STAGES.get(stage, STAGES["submit"])[1], "callback_data": callback("submit", key, fp)}],
               [{"text": "⏭ Skip", "callback_data": callback("skip", key, fp)}]]
    if row.get("url"):
        buttons.append([{"text": "Open posting", "url": row["url"]}])
    return notify.send(card_text(row, answers, terms, system, stage), photo=photo, url=row.get("url"), markup={"inline_keyboard": buttons})


# ------------------------------------------------------------------ taps
def read_taps() -> dict:
    try:
        return json.loads(TAPS.read_text()) if TAPS.exists() else {}
    except ValueError:
        return {}


def record(key: str, fp: str, action: str) -> dict:
    if action not in ACTIONS or not re.fullmatch(r"[0-9a-f]{8}", fp or "") or not re.fullmatch(r"[A-Za-z0-9:_\-.]{1,40}", key or ""):
        raise ValueError("bad tap")
    taps = read_taps()
    taps[key] = {"fp": fp, "action": action, "at": ledger.now()}
    TAPS.parent.mkdir(parents=True, exist_ok=True)
    TAPS.write_text(json.dumps(taps, indent=1, sort_keys=True) + "\n")
    if action == "skip":
        ledger.update_queue(key, status="skipped", note="you tapped Skip")
    return taps[key]


def tap_for(key: str) -> dict | None:
    return read_taps().get(key)


def consume(key: str) -> None:
    taps = read_taps()
    if taps.pop(key, None) is not None:
        TAPS.write_text(json.dumps(taps, indent=1, sort_keys=True) + "\n")


def matches(key: str, fp: str) -> bool:
    t = tap_for(key)
    return bool(t and t.get("action") == "submit" and t.get("fp") == fp)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--key", required=True)
    r.add_argument("--fp", required=True)
    r.add_argument("--action", required=True, choices=ACTIONS)
    sub.add_parser("list")
    a = ap.parse_args(argv)
    if a.cmd == "record":
        print(json.dumps(record(a.key, a.fp, a.action)))
    else:
        print(json.dumps(read_taps(), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
