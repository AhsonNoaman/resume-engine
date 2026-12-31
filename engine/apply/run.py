#!/usr/bin/env python3
"""Apply to the queued postings with a real browser.

    python -m engine.apply.run --where cloud            # GitHub Actions: headless, rows with status ready
    python -m engine.apply.run --where local            # your computer: your Chrome, rows ready or needs_local
    python -m engine.apply.run --key gh:123 --dry-run   # fill one posting, screenshot, never submit, record nothing
    python -m engine.apply.run --url https://jobs.lever.co/x/y --dry-run --answers apply/answers.test.yaml

Per posting: policy check -> open the form -> read every field -> answer from
answers.yaml -> ask Claude about the rest -> fill -> upload the resume ->
screenshot -> submit when policy allows -> log, update the queue, Telegram.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

from . import adapters, brain, confirm, cover, jobid, ledger, notify, policy, steps, tap, verify, writer
from .answers import assume_any, Answer, Context, assume_default, is_protected, load_answers, plan
from .browser import launch
from .forms import norm

ROOT = ledger.ROOT
SHOTS = ROOT / "apply" / "shots"
MASK = re.compile(r"street|address|postal|zip", re.I)
GPA_RX = re.compile(r"\bc?gpa\b|grade point|grade average|cumulative average|academic average", re.I)


def shot(page, key: str, stage: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9]+", "_", key)[:60]
    p = SHOTS / f"{safe}_{stage}.png"
    try:
        page.screenshot(path=str(p), full_page=True)
    except Exception:  # noqa: BLE001
        return ""
    return str(p)


def masked_shot(page, key: str, stage: str, decided) -> str:
    """A screenshot with the street address and postal code hidden (the picture goes to Telegram).
    When a field cannot be hidden there is no picture at all."""
    hidden = []
    for f, a in decided or []:
        if MASK.search(f.label or "") and a.value not in (None, "", False) and f.kind in ("text", "textarea", "select", "combobox", "number"):
            try:
                f.locator.first.evaluate("e => { e.dataset.prevStyle = e.getAttribute('style') || ''; e.style.color = 'transparent'; e.style.textShadow = '0 0 9px #000'; }")
                hidden.append(f)
            except Exception:  # noqa: BLE001
                return ""
    try:
        return shot(page, key, stage)
    finally:
        for f in hidden:
            try:
                f.locator.first.evaluate("e => e.setAttribute('style', e.dataset.prevStyle || '')")
            except Exception:  # noqa: BLE001
                pass


def posting_text(row: dict) -> str:
    if row.get("jd"):
        return row["jd"]
    p = ROOT / "out" / (Path(row.get("resume", "")).stem + ".jd.txt")
    return p.read_text() if p.exists() else ""


def full_posting(row: dict, page=None) -> str:
    """The whole posting, for the questions that need more than its first lines (a required salary: the posted range): the
    text saved with the resume, else the posting read again from its public page, else what the open page shows."""
    p = ROOT / "out" / (Path(row.get("resume") or "none").stem + ".jd.txt")
    saved = p.read_text() if p.exists() else ""
    if len(saved) > 400:   # shorter is only the page's title: the posting could not be read that day
        return saved
    text = row.get("jd") or saved
    try:
        from .. import tailor
        text = tailor.fetch_jd(row) or text
    except Exception:  # noqa: BLE001
        pass
    if len(text) < 1600 and page is not None:
        try:
            text += "\n" + page.locator("body").inner_text(timeout=4000)
        except Exception:  # noqa: BLE001
            pass
    return text


def _wait_for_human(page, adapter, minutes: int = 8) -> bool:
    """Local mode: a CAPTCHA appeared; give the person time to solve it in the headed browser."""
    notify.send("🧩 A CAPTCHA came up. Solve it in the browser window within 8 minutes and the run continues.")
    end = time.time() + minutes * 60
    while time.time() < end:
        time.sleep(5)
        try:
            if not adapter.captcha_present(page):
                return True
        except Exception:  # noqa: BLE001
            return False
    return False


def decide_answers(fields, ctx, row: dict, answers: dict, cached: dict | None = None):
    """Every answer for the fields on the page: the rules, then Claude for the rest, then the bank's drafts, then the
    assumed answers (policy.assume_defaults). Returns (decided, drafts_used). `cached` (label -> value, from an
    earlier run of the same form in the tap path) keeps Claude's and the drafted answers the same from run to run,
    so the card you tapped still matches."""
    decided = plan(fields, ctx)
    cached = cached or {}

    # ask Claude about what the rules could not settle
    open_q = [(f, a) for f, a in decided if a.source == "unknown" and f.kind != "file"]
    llm = {}
    if open_q:
        qs = [{**f.summary(), "help": f.help} for f, _ in open_q]
        llm = brain.ask(row, qs, answers, posting_text(row))
    drafts_used = []
    for f, a in open_q:
        got = llm.get(f.id)
        if not got or got["kind"] == "unsure" or not got["value"]:
            a.source, a.note = "unknown", (got or {}).get("why", a.note) or a.note
            continue
        if got["kind"] == "freetext":
            if not policy.may_draft_freetext(answers):
                a.source, a.note = "unknown", "needs a written answer (policy.freetext is review)"
                continue
            a.value, a.source = brain.clean_freetext(got["value"]), "draft"
            drafts_used.append(f.id)
        else:
            if f.options:
                from .forms import match_option
                pick = match_option(got["value"], f.options)
                if not pick:
                    a.source, a.note = "unknown", f"Claude chose {got['value']!r}, not an option"
                    continue
                got["value"] = pick
            a.value, a.source, a.note = got["value"], "llm", got.get("why", "")
    for f, a in decided:
        # never a Claude answer for work status or an address, whatever the model said (the rules are the only source)
        if a.source in ("llm", "draft") and is_protected(f.label):
            a.value, a.source, a.note = None, "protected", "only you answer this one"
        # nothing Claude wrote may carry a banned word or a dash
        if a.source in ("llm", "draft") and isinstance(a.value, str) and brain.banned_in(a.value):
            a.note = f"Claude's text used a banned word ({brain.banned_in(a.value)!r})"
            a.value, a.source = None, "unknown"
        # a SET_ME value that slipped through a rule stops the application like any other
        if a.source != "set_me" and "SET_ME" in str(a.value or ""):
            a.value, a.source = None, "set_me"
    if policy.may_draft_freetext(answers):
        # a written answer for an open question Claude did not draft (no backend, or unsure): from the bank;
        # a required box always gets one (the general frame), an optional one only when a frame fits the question.
        # Only for a question that wants sentences: a name, a title, a date or "how did you hear" never gets a paragraph
        for f, a in decided:
            if a.source == "unknown" and f.kind in ("textarea", "text") and not f.options and not is_protected(f.label) \
                    and writer.wants_sentences(f.label, f.kind) and (f.required or writer.kind_of(f.label)) and a.value in (None, ""):
                text = writer.draft(f.label, row, answers, force=bool(f.required and (f.kind == "textarea" or writer.kind_of(f.label))))
                if text:
                    a.value, a.source, a.note = brain.clean_freetext(text), "draft", "written from the bank (no Claude answer)"
                    drafts_used.append(f.id)
    if (answers.get("policy") or {}).get("assume_defaults", True):
        # the last resort for a required question nobody could answer: what follows from a saved answer, a standing no,
        # a yes to willingness and acknowledgements, the option closest to the posting for a preference, marked "assumed"
        # so you see it in Telegram. A fact about you that nothing saved settles is not guessed: the form stops and asks
        for f, a in decided:
            if f.required and a.source in ("unknown", "skip") and a.value in (None, "") and f.kind != "file":
                v = assume_any(ctx, f)
                if v is not None and v.value not in (None, ""):
                    a.value, a.source, a.note = v.value, "assumed", v.note or "assumed, no rule and no Claude answer"
    for f, a in decided:
        # Your GPA goes only where a form requires it: an optional GPA box stays empty whoever filled it
        # (a rule, Claude, a draft or a saved answer).
        if not f.required and GPA_RX.search(f.label or "") and a.value not in (None, ""):
            a.value, a.source, a.note = None, "skip", "GPA only when required"
    if cached:
        for f, a in decided:
            c = cached.get(f.label[:160])
            if isinstance(c, dict) and c.get("value") not in (None, "") and a.source not in ("rule", "set_me", "protected", "skip") \
                    and not is_protected(f.label):
                a.value, a.source = c["value"], c.get("source") or a.source
    return decided, drafts_used


def remembered(decided) -> dict:
    """The answers a later run must repeat word for word for the tap card to still match (Claude's, drafted, assumed)."""
    return {f.label[:160]: {"value": a.value, "source": a.source} for f, a in decided
            if a.source in ("llm", "draft", "assumed") and a.value not in (None, "") and f.kind != "file"}


def apply_one(pw, row: dict, answers: dict, where: str, dry_run: bool = False, headed: bool | None = None,
              led: list[dict] | None = None) -> dict:
    """Returns the ledger entry written (or that would be written in a dry run)."""
    key = row.get("key") or row.get("url") or f"{row.get('company')}|{row.get('title')}"
    entry = {"key": key, "company": row.get("company"), "title": row.get("title"), "url": row.get("url"),
             "where": where, "status": "error", "note": "", "answers": [], "shots": []}
    led = ledger.read_ledger() if led is None else led
    decision = policy.precheck(row, answers, led)
    if not decision.proceed:
        entry.update(status=decision.status_if_blocked, note="; ".join(decision.reasons))
        return entry
    adapter = adapters.pick(row)
    stepper = adapters.step_adapter(row) if adapter is None else None
    if stepper is not None and where == "local" and tap.enabled() and decision.submit:
        # Workday on your Mac: step by step, with your tap before an account, a terms box and the submit
        # (engine/apply/steps.py). A row held back for any other reason (a flag, auto_submit) goes on as before.
        return steps.apply_steps(pw, row, answers, where, stepper, launch, shot, masked_shot, decide_answers, remembered,
                                 dry_run=dry_run)
    if adapter is None:
        # Workday, iCIMS, a company's own form: fill what can be filled with the generic adapter and
        # leave it for a person (never submitted), or do not open it at all (policy.unknown_forms: skip).
        sysname = adapters.system_name(row)
        mode = str((answers.get("policy") or {}).get("unknown_forms") or "fill").lower()
        adapter = adapters.fallback() if mode == "fill" else None
        if adapter is None:
            entry.update(status="needs_you", note=f"no automatic adapter for {sysname}: apply by hand with the PDF above")
            return entry
        entry["note"] = f"{sysname} has no adapter: filled with the generic adapter for you to finish; "
        decision = dataclasses.replace(decision, submit=False, reasons=decision.reasons + [f"no adapter for {sysname}"])
    resume = ROOT / (row.get("resume") or "")
    if not row.get("resume") or not resume.exists():
        entry.update(status="needs_you", note="resume PDF not found; rebuild it with engine/tailor.py")
        return entry

    ctx = Context(answers, row)
    browser, context = launch(pw, where, headed if headed is not None else None)
    page = context.new_page()
    ctx.posting_source = lambda: full_posting(row, page)   # read only when a question needs it
    page.set_default_timeout(20000)
    try:
        opened = adapter.open(page, row)
        if not opened.ok:
            entry.update(status="closed" if opened.reason in ("closed", "not_found") else "needs_you",
                         note=f"could not open the form ({opened.reason or 'unknown'})")
            entry["shots"].append(shot(page, key, "open"))
            return entry
        if opened.title and row.get("title") and policy.norm(opened.title) and \
                policy.norm(row["title"])[:20] not in policy.norm(opened.title) and \
                policy.norm(opened.title)[:20] not in policy.norm(row["title"]):
            entry["note"] = f"page title {opened.title!r} differs from the queued title; "
        if adapter.captcha_present(page) and where != "local":
            entry.update(status="needs_local", note=entry["note"] + "a CAPTCHA is on the form; your own computer can do this one")
            return entry

        fields = adapter.fields(page)
        if not fields:
            entry.update(status="needs_you", note=entry["note"] + "no form fields found on the page")
            entry["shots"].append(shot(page, key, "nofields"))
            return entry
        decided, drafts_used = decide_answers(fields, ctx, row, answers, cached=row.get("tap_answers"))
        # what is still open after every pass (an assumed or drafted answer is an answer)
        unresolved = [f for f, a in decided if f.required and f.kind != "file" and (a.source in ("protected", "unknown") or a.value in (None, ""))]
        set_me = [f for f, a in decided if a.source == "set_me" and (f.required or f.kind in ("text", "select", "combobox"))]

        # fill
        attached = None   # the resume: a form without a usable file input is finished by a person, not a crash
        if getattr(adapter, "upload_first", True):
            try:
                adapter.upload_resume(page, str(resume))
                attached = True
            except Exception as e:  # noqa: BLE001
                attached = f"{type(e).__name__}: {str(e)[:120]}"
        filled = 0
        for f, a in decided:
            if f.kind == "file":
                continue
            if a.value in (None, "") or a.source in ("skip", "unknown", "set_me", "protected"):
                continue
            try:
                adapter.fill(page, f, a.value)
                filled += 1
            except Exception as e:  # noqa: BLE001
                a.note = f"fill failed: {type(e).__name__}: {str(e)[:120]}"
                if f.required:
                    unresolved.append(f)
        if not getattr(adapter, "upload_first", True):
            try:
                adapter.upload_resume(page, str(resume))
                attached = True
            except Exception as e:  # noqa: BLE001
                attached = f"{type(e).__name__}: {str(e)[:120]}"

        if attached is True:   # a required cover-letter upload: a letter built from bank.yaml only (engine/apply/cover.py)
            again = bool(re.search(r"cover letter is required|required cover letter", (row.get("note") or ""), re.I))
            done_cover = False
            for f, a in decided:
                if f.kind == "file" and (cover.wanted(f) or (again and cover.COVER_RX.search(f"{f.label} {f.id}"))):
                    done_cover = True
                    try:
                        path = cover.write(row)
                        attach_file(page, f, path)
                        entry["note"] += f"cover letter attached (from your experience file: {os.path.basename(path)}); "
                    except Exception as e:  # noqa: BLE001
                        entry["note"] += f"the cover letter could not be attached ({type(e).__name__}); "
            if not done_cover and hasattr(adapter, "upload_cover"):   # an upload the field scan does not list (hidden input)
                try:
                    path = cover.write(row)
                    if adapter.upload_cover(page, path, only_required=not again):
                        entry["note"] += f"cover letter attached (from your experience file: {os.path.basename(path)}); "
                except Exception as e:  # noqa: BLE001
                    entry["note"] += f"the cover letter could not be attached ({type(e).__name__}); "

        entry["answers"] = [{"id": f.id, "label": f.label[:160], "required": f.required, "source": a.source,
                             "value": ("***" if MASK.search(f.label) and a.value else
                                       (a.value if isinstance(a.value, (bool, list)) else str(a.value or "")[:400])),
                             "note": a.note} for f, a in decided if f.kind != "file"]
        entry["shots"].append(masked_shot(page, key, "filled", decided))

        if attached is not True:
            if where == "cloud" and adapter.name != "generic":
                # a system with an adapter, but the cloud browser could not attach the file (an upload that the site
                # refuses from a datacenter, a slow runner): your own computer, with your own Chrome and IP, takes it
                entry.update(status="needs_local", note=entry["note"] + f"the resume could not be attached from the cloud ({attached}); your computer can do this one")
            else:
                entry.update(status="needs_you", note=entry["note"] + f"the resume could not be attached ({attached}); attach it and submit yourself")
            return entry
        if set_me:
            entry["blocked_on"] = sorted(set(ctx.set_me_hits))
            entry.update(status="needs_you", note=entry["note"] + "answers.yaml still says SET_ME for: " +
                         ", ".join(entry["blocked_on"]) + ". Fill those lines; the next run picks this one up again.")
            return entry
        if unresolved:
            broken = [f for f in unresolved if any(a.note.startswith("fill failed") for g, a in decided if g is f)]
            if broken and len(broken) == len(unresolved) and where == "cloud" and adapter.name != "generic":
                # every open field has an answer; the cloud browser could not put it in (a typeahead the runner cannot
                # geocode): your own computer, with your own Chrome and IP, takes it
                entry.update(status="needs_local", note=entry["note"] + "fields the cloud browser could not fill: " +
                             "; ".join(f.label[:60] for f in broken[:4]) + "; your computer can do this one")
                return entry
            entry.update(status="needs_you", note=entry["note"] + "questions I could not answer: " +
                         "; ".join(f.label[:80] for f in unresolved[:5]))
            return entry
        if adapter.captcha_present(page):
            if where == "local":
                if not _wait_for_human(page, adapter):
                    entry.update(status="needs_you", note=entry["note"] + "CAPTCHA not solved in time")
                    return entry
            else:
                entry.update(status="needs_local", note=entry["note"] + "a CAPTCHA appeared at submit; your own computer can finish this one")
                return entry
        if dry_run:
            entry.update(status="filled", note=entry["note"] + f"dry run: {filled} fields filled, not submitted")
            return entry
        tapped = False
        if not decision.submit and _tap_path(decision, where):
            # Tap-to-submit (engine/apply/tap.py): a system with no adapter, filled on your Mac. The card shows every
            # answer and the terms; only your tap, matched to this exact form, ticks the terms boxes and submits.
            terms = tap.terms_items(page, [f for f, _ in decided])
            fp = tap.fingerprint(key, entry["answers"], terms)
            entry["tap_fp"] = fp
            entry["tap_answers"] = remembered(decided)
            earlier = tap.tap_for(key)
            if tap.matches(key, fp):
                tap.tick_terms(adapter, page, [f for f, _ in decided], terms)
                entry["note"] += "you tapped Accept terms and submit; "
                entry["tapped"] = True
                tapped = True
            else:
                why = "the form changed since your tap, so here is a new card" if earlier and earlier.get("action") == "submit" else ""
                sysname = adapters.system_name(row)
                sent = tap.send_card(row, entry["answers"], terms, sysname, fp,
                                     photo=next((s for s in reversed(entry["shots"]) if s), None))
                entry.update(status=tap.STATUS if sent else "needs_you",
                             note=entry["note"] + (why + "; " if why else "") +
                             ("filled to the last step; waiting for your tap in Telegram" if sent else
                              "filled to the last step; the Telegram card could not be sent, so finish it by hand"))
                if earlier:
                    tap.consume(key)   # an old tap never submits a different form
                return entry
        if not decision.submit and not tapped:
            entry.update(status="needs_you", note=entry["note"] + "filled but not submitted: " + "; ".join(decision.reasons))
            return entry
        try:
            result = adapter.submit(page)
        except Exception as e:  # noqa: BLE001
            if not (getattr(adapter, "_submit_clicked", False) or getattr(adapter, "_pressed", False)):
                raise
            # the page changed under the browser after the click (a navigation, a re-render): it may well have
            # gone through, so no machine presses it again; he checks his email before applying by hand
            entry.update(status="needs_you", submit_pressed=True,
                         note=entry["note"] + f"submit pressed, then the page changed under the browser ({type(e).__name__}): "
                                              "check your email for a confirmation before applying again")
            entry["shots"].append(masked_shot(page, key, "aftersubmit", decided))
            return entry
        if result.ok:
            entry.update(status="submitted", note=entry["note"] + (result.message or "confirmation page seen"))
            entry["drafts"] = drafts_used
            entry["shots"].append(masked_shot(page, key, "confirmed", decided))
        else:
            errs = adapter.validation_errors(page)
            if adapter.captcha_present(page) and where != "local":
                entry.update(status="needs_local", note=entry["note"] + "CAPTCHA blocked the submit; your own computer can finish this one")
            elif (result.message or "").startswith("verification code"):
                # the board e-mailed a code and nobody could read it: nothing was submitted. The row waits
                # (code_pending) until the inbox credentials exist, then goes again by itself
                unread = "could not be read" in (result.message or "")
                hint = (". Set GMAIL_USER and GMAIL_APP_PASSWORD (SETUP.md, section 7) and this row goes again by itself; "
                        "or reply with the code on Telegram next time it asks.") if unread and not verify.imap_configured() else (
                        ". Goes again by itself with a new code." if unread else
                        ". The code was read; the page did not take it, so this row goes again by itself with a new code.")
                entry.update(status="needs_you", code_pending=True, note=entry["note"] + result.message + hint)
            else:
                entry.update(status="needs_you", note=entry["note"] + "submit did not confirm: " + (result.message or "; ".join(errs) or "unknown"))
                if not errs and not (result.message or "").startswith(("no submit button", "could not click")):
                    # the button was pressed and nothing came back in time: it may well have gone through, so no
                    # machine presses it again; he checks his email (the confirmation) before applying by hand
                    entry["submit_pressed"] = True
                    entry["note"] += "; the button WAS pressed: check your email for a confirmation before applying again"
            entry["shots"].append(masked_shot(page, key, "aftersubmit", decided))
        return entry
    except Exception as e:  # noqa: BLE001
        entry.update(status="error", note=entry["note"] + f"{type(e).__name__}: {str(e)[:200]}")
        entry["trace"] = traceback.format_exc()[-1500:]
        try:
            entry["shots"].append(masked_shot(page, key, "error", locals().get("decided") or []))
        except Exception:  # noqa: BLE001
            pass
        return entry
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass


def _tap_path(decision, where: str) -> bool:
    """The tap path takes a row only when the one thing holding the submit back is a missing adapter (a system the
    machine does not submit to by itself), on your Mac. A never-submit company, a flagged posting, auto_submit none
    or a check row keeps its own verdict and is never offered as a tap."""
    return (tap.enabled() and where == "local" and bool(decision.reasons)
            and all(str(r).startswith("no adapter for ") for r in decision.reasons))


def _handed_over(r: dict) -> bool:
    """A row the cloud handed over without opening it (no adapter there): the Mac can fill it for a tap."""
    return r.get("status") == "needs_you" and "no automatic adapter" in (r.get("note") or "") and not r.get("submit_pressed")


BY_HAND = ("ready", "check", "needs_local", tap.STATUS)
FINISHED = jobid.FINISHED


def safe_retire(led: list[dict], pending: set) -> int:
    """retire_applied, never in the way of a run: the policy check still stops every duplicate a run reaches."""
    try:
        return jobid.retire_applied(led, pending)
    except Exception as e:  # noqa: BLE001
        print(f"[apply] taking duplicates off the to-do list skipped ({type(e).__name__}: {str(e)[:120]})", flush=True)
        return 0


def hand_over_never_submit(answers: dict, led: list[dict], where: str) -> int:
    """Every waiting row of a never-submit company, at the start of a run: not opened, one Telegram message each with the
    link, and the row is yours from then on (so it is announced once). The resume was built and sent as usual."""
    n = 0
    for row in ledger.read_queue():
        if row.get("status") not in BY_HAND or not row.get("key") or not policy.never_submit(row, answers):
            continue
        decision = policy.precheck(row, answers, led)
        if decision.proceed or decision.status_if_blocked != "needs_you":
            continue   # already applied, or a cap: the run gives that verdict as for any other row
        note = "; ".join(decision.reasons)
        entry = {"key": row["key"], "company": row.get("company"), "title": row.get("title"), "url": row.get("url"), "where": where,
                 "status": "needs_you", "note": note, "answers": [], "shots": [], "seconds": 0}
        led.append({"at": ledger.now(), **entry})
        ledger.append(entry)
        ledger.update_queue(row["key"], status="needs_you", note=note)
        notify.send(notify.result_message(row, "needs_you", note, [], where), url=row.get("url") or row.get("apply_url"))
        print(f"[apply] {row.get('company')}: {row.get('title')}: {note}", flush=True)
        n += 1
    return n


def order(r: dict) -> tuple:
    """Priority first, then the newest posting. A referrals board (DFO Referrals) goes after the company's own board
    at the same priority: when one job is posted on both, the application lands on the company's own posting and the
    referrals one is then a duplicate (engine/apply/jobid.py)."""
    referrals = bool(re.search(r"referrals?\b", f"{r.get('board') or ''} {r.get('company') or ''}", re.I))   # not "Preferred"
    return int(r.get("priority") or 3), referrals, -(r.get("posted") or 0), r.get("built") or ""


def pick_rows(args, answers: dict | None = None) -> list[dict]:
    if args.url:
        return [{"key": args.key or args.url, "url": args.url, "apply_url": args.url, "company": args.company or "",
                 "title": args.title or "", "city": args.city or "", "graduation": args.graduation or "",
                 "resume": args.resume or "", "status": "ready"}]
    rows = ledger.read_queue()
    if args.key:
        return [r for r in rows if r.get("key") == args.key]
    want = {"cloud": {"ready", "check"}, "local": {"needs_local"}}[args.where]
    if args.where == "local" and getattr(args, "all", False):
        want = {"ready", "check", "needs_local"}   # the Mac does the cloud's work too
    if args.status:
        want = set(args.status.split(","))
    taps = tap.read_taps() if args.where == "local" else {}
    rows = [r for r in rows if r.get("status") in want
            or (args.where == "local" and r.get("status") == tap.STATUS and (taps.get(r.get("key")) or {}).get("action") == "submit")
            or (args.where == "local" and getattr(args, "tap", False) and _handed_over(r) and not policy.never_submit(r, answers or {}))]
    if args.dry_run:
        rows = [r for r in rows if not r.get("rehearsed")]  # each row is rehearsed once
    rows.sort(key=order)
    if args.where == "cloud":
        # the limit is for the rows a browser will work on; a system with no adapter is handed over without a
        # browser (see main) and costs nothing, so every one of those goes in this run
        auto = [r for r in rows if adapters.pick(r) is not None]
        return auto[: args.limit] + [r for r in rows if adapters.pick(r) is None]
    return rows[: args.limit]


EVIDENCE = ROOT / "apply" / "evidence"


def keep_evidence(key: str, shot: str) -> None:
    """The last screenshot of a row that stopped, kept in the repository for three days (the Actions artifact store
    is not reachable from every network; the queue's note points at the file)."""
    try:
        import shutil
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9]+", "_", key)[:60] + "_" + Path(shot).stem.split("_")[-1] + ".png"
        shutil.copyfile(shot, EVIDENCE / name)
        cutoff = time.time() - 3 * 86400
        for old in EVIDENCE.glob("*.png"):
            if old.stat().st_mtime < cutoff:
                old.unlink()
    except Exception:  # noqa: BLE001
        pass


def attach_file(page, f, path: str) -> None:
    """Put a file into one field's upload: its own file input, else the Attach button in its block (file chooser)."""
    loc = f.locator.first if hasattr(f.locator, "first") else f.locator
    is_input = False
    try:
        is_input = bool(loc.evaluate("el => el.tagName === 'INPUT' && el.type === 'file'"))
    except Exception:  # noqa: BLE001
        pass
    if is_input:
        loc.set_input_files(path)
    else:
        inp = loc.locator('input[type="file"]')
        if inp.count():
            inp.first.set_input_files(path)
        else:
            btn = loc.get_by_role("button", name=re.compile(r"attach|upload|choose|browse", re.I)).first
            with page.expect_file_chooser(timeout=10000) as fc:
                btn.click()
            fc.value.set_files(path)
    name = os.path.basename(path)
    end = time.time() + 15
    while time.time() < end:   # the board shows the file name once it has the file
        if page.get_by_text(name[:24], exact=False).count():
            return
        page.wait_for_timeout(300)
    raise RuntimeError("the file name did not show on the page")


def reopen_unblocked(answers: dict) -> int:
    """Rows that stopped on SET_ME lines go back to 'ready' once those lines are filled in; rows that stopped on an
    e-mailed verification code go back once the inbox can be read (GMAIL_USER + GMAIL_APP_PASSWORD)."""
    rows, n = ledger.read_queue(), 0
    for r in rows:
        if r.get("status") == "needs_you" and r.get("code_pending"):
            # Try again when the code can be read: from the inbox an hour later (a late e-mail; a broken login
            # does not make every run press submit and send him another code), else on Telegram six hours later
            asked = r.get("code_pending") if isinstance(r.get("code_pending"), str) else ""
            age = 10 ** 9
            try:
                age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(asked.replace("Z", "+00:00"))).total_seconds()
            except Exception:  # noqa: BLE001
                pass
            if (verify.imap_configured() and age > 3600) or (verify.telegram_configured() and age > 6 * 3600):
                r.update(status="ready", note="the inbox can be read now; trying again" if verify.imap_configured() else
                         "asking for the e-mailed code on Telegram again", updated=ledger.now())
                r.pop("code_pending", None)
                n += 1
            continue
        keys = r.get("blocked_on") or []
        if r.get("status") != "needs_you" or not keys:
            continue
        ctx = Context(answers, r)
        if all(ctx.val(*k.split(".")) != "SET_ME" for k in keys):
            r.update(status="ready", note="answers.yaml filled in; trying again", updated=ledger.now())
            r.pop("blocked_on", None)
            n += 1
    if n:
        ledger.write_queue(rows)
        print(f"[apply] {n} row(s) reopened: their SET_ME lines are filled now", flush=True)
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--where", choices=["cloud", "local"], default="cloud")
    ap.add_argument("--key")
    ap.add_argument("--url")
    ap.add_argument("--company")
    ap.add_argument("--title")
    ap.add_argument("--city")
    ap.add_argument("--graduation")
    ap.add_argument("--resume", help="PDF path relative to the repo root (for --url)")
    ap.add_argument("--status", help="comma-separated queue statuses to pick up")
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--dry-run", action="store_true", help="fill and screenshot, never submit, record nothing")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--answers", help="alternative answers.yaml (tests)")
    ap.add_argument("--all", action="store_true", help="local: also take the ready and check rows, not only CAPTCHA leftovers")
    ap.add_argument("--tap", action="store_true", help="local: also fill the rows the cloud handed over (Workday and other "
                    "systems with no adapter) and send each one to Telegram for your tap")
    args = ap.parse_args(argv)

    if args.where == "local":   # the Mac honours the same two switches as the cloud (from .env)
        if os.environ.get("APPLY_ENABLED", "true").strip().lower() in ("false", "0", "no"):
            print("[apply] APPLY_ENABLED is false: nothing applied", flush=True)
            return 0
        if os.environ.get("APPLY_DRY_RUN", "").strip().lower() in ("true", "1", "yes"):
            args.dry_run = True
    answers = load_answers(Path(args.answers)) if args.answers else load_answers()
    if not args.url:
        if not args.dry_run and verify.imap_configured():
            try:   # "submit pressed, no confirmation" rows: settled from the inbox before anything else
                confirm.settle()
            except Exception as e:  # noqa: BLE001
                print(f"[apply] confirmation check skipped ({type(e).__name__})", flush=True)
        reopen_unblocked(answers)
        if not args.dry_run and not args.key:
            hand_over_never_submit(answers, ledger.read_ledger() + ledger.manual_entries(), args.where)
        if not args.dry_run:
            # a job applied to through one of its postings (by the engine, or by hand and recorded with `ledger mark`):
            # its other postings leave the to-do list before anything is picked (engine/apply/jobid.py)
            safe_retire(ledger.read_ledger() + ledger.manual_entries(), set())
    rows = pick_rows(args, answers)
    if not rows:
        print("[apply] nothing to do", flush=True)
        return 0
    from playwright.sync_api import sync_playwright

    failures, digest = 0, []
    with sync_playwright() as pw:
        led = ledger.read_ledger() + ledger.manual_entries()   # hand-done rows count for caps and duplicates too
        # One job posted on two boards is applied to once (engine/apply/jobid.py). The openings of this run's rows, and of
        # earlier applications with a close title, are looked up before anything is decided, so an employer's boards are
        # known as one company from the first row on.
        unanswered = set()
        for row in rows:
            got = jobid.lookup(row)
            row["opening"] = got or ""
            if got is None:
                unanswered.add(id(row))
            jobid.fill_in(led, row)
        pending = {r.get("key") for r in rows}
        waiting = [r for r in ledger.read_queue() if r.get("status") not in FINISHED]
        for row in rows:
            t = time.time()
            held = False
            if id(row) in unanswered:   # asked again: a minute or more may have passed
                got = jobid.lookup(row)
                row["opening"] = got or ""
                if got is not None:
                    unanswered.discard(id(row))
            if row.get("opening"):
                jobid.fill_in(led, row)   # again: an earlier application asked during a pause is asked now
            row["siblings"] = sorted(jobid.siblings(rows + led).get(norm(row.get("company") or ""), ()))
            unsure = ((id(row) in unanswered and jobid.possible_twin(row, waiting, led))
                      or (bool(row.get("opening")) and jobid.unresolved(led, row)))
            held_before = sum(1 for e in led if e.get("key") == row.get("key") and e.get("status") == "deferred"
                              and str(e.get("note") or "").startswith("Greenhouse did not answer"))
            # six hours of no answer is not an outage any more: the row goes as it would have before (never held forever)
            held = unsure and held_before < 6 and not args.url and policy.precheck(row, answers, led).proceed
            if held:
                # Greenhouse did not say which job this post (or an earlier application it may be a copy of) belongs to: a
                # duplicate cannot be taken back, an hour can (the row stays ready and goes on a later run)
                entry = {"key": row.get("key"), "company": row.get("company"), "title": row.get("title"), "url": row.get("url"),
                         "where": args.where, "status": "deferred", "answers": [], "shots": [],
                         "note": "Greenhouse did not answer which job this posting, or an earlier one with a close title, belongs "
                                 "to: it goes on a later run, so that one job is not applied to twice"}
            elif args.where == "cloud" and not args.url and adapters.pick(row) is None:
                # Workday and the other systems without an adapter block datacenter browsers (HTTP 429) or need an
                # account: no browser is opened in the cloud; the row is his, with the resume PDF already built
                if args.dry_run:
                    continue   # nothing to rehearse
                sysname = adapters.system_name(row)
                entry = {"key": row.get("key"), "company": row.get("company"), "title": row.get("title"), "url": row.get("url"),
                         "where": args.where, "status": "needs_you", "answers": [], "shots": [], "seconds": 0,
                         "note": f"{sysname}: no automatic adapter, and the cloud browser is blocked there; apply by hand with the PDF"}
                decision = policy.precheck(row, answers, led)
                if not decision.proceed:   # a duplicate, a cap, the daily limit: the same verdict as for any other row
                    entry.update(status=decision.status_if_blocked, note="; ".join(decision.reasons))
            else:
                entry = apply_one(pw, row, answers, args.where, dry_run=args.dry_run, headed=True if args.headed else None, led=led)
            if row.get("opening"):
                entry["opening"] = row["opening"]   # the ledger keeps it: the job's other postings are duplicates
            if jobid._greenhouse(row)[0] and row.get("board"):
                entry["board"] = row["board"]       # a careers-page address (gh_jid=) names no board: kept to look it up again
            entry["seconds"] = round(time.time() - t, 1)
            print(json.dumps({k: v for k, v in entry.items() if k not in ("answers", "trace")}, ensure_ascii=False), flush=True)
            for a in entry.get("answers", []):
                print(f"   {a['source']:8} {('*' if a['required'] else ' ')} {a['label'][:70]!r} -> {str(a['value'])[:80]!r} {a['note'][:80]}", flush=True)
            if entry.get("trace"):
                print(entry["trace"], flush=True)
            if entry["status"] == "error" and not args.dry_run and not args.url and row.get("key") and not entry.get("submit_pressed"):
                attempts = int(row.get("attempts") or 0) + 1
                if attempts < 3:   # a flaky page load is not a verdict: try again on a later run, quietly
                    led.append({"at": ledger.now(), **{k: v for k, v in entry.items() if k != "trace"}})
                    ledger.append({k: v for k, v in entry.items() if k != "trace"})
                    ledger.update_queue(row["key"], status="ready", attempts=attempts,
                                        note=f"attempt {attempts} failed ({entry['note'][:160]}); will try again")
                    continue
                entry["note"] = f"gave up after {attempts} attempts: " + entry["note"]
            if entry["status"] in ("error",):
                failures += 1
            if args.dry_run:
                # A rehearsal: tell the person what would have happened, remember that this row was
                # rehearsed (so the next dry run moves on), and record nothing else. A row held back for a Greenhouse
                # lookup was not rehearsed at all: it is neither stamped nor announced, so a later rehearsal fills it.
                if held:
                    continue
                if not args.url and row.get("key"):
                    ledger.update_queue(row["key"], rehearsed=ledger.now())
                notify.send("🧪 REHEARSAL (nothing submitted)\n" +
                            notify.result_message(row, entry["status"], entry["note"], entry.get("answers", []), args.where),
                            photo=next((s for s in reversed(entry.get("shots", [])) if s), None), url=row.get("url"), silent=True)
                continue
            led.append({"at": ledger.now(), **{k: v for k, v in entry.items() if k != "trace"}})
            ledger.append({k: v for k, v in entry.items() if k != "trace"})
            pending.discard(row.get("key"))
            if row.get("opening") and (entry["status"] == "submitted" or entry.get("submit_pressed")):
                safe_retire(led, pending)
            if entry["status"] in ("needs_you", "needs_local", "error") and entry.get("shots"):
                keep_evidence(row.get("key") or "", entry["shots"][-1])
            if entry["status"] not in ("deferred",):
                extra = {"blocked_on": entry["blocked_on"]} if entry.get("blocked_on") else {}
                if entry.get("submit_pressed"):
                    extra["submit_pressed"] = ledger.now()   # never pressed again by a machine
                if entry.get("code_pending"):
                    extra["code_pending"] = ledger.now()     # goes again by itself once the inbox can be read
                if entry.get("tap_fp"):
                    extra["tap_fp"] = entry["tap_fp"]        # the card's fingerprint: a tap must match it
                    extra["tap_answers"] = entry.get("tap_answers") or {}   # the next run repeats these answers exactly
                if entry.get("terms_ok"):
                    extra["terms_ok"] = entry["terms_ok"]    # terms boxes you tapped through (Workday steps)
                if entry["status"] == "submitted" and entry.get("tapped"):
                    tap.consume(row.get("key") or "")
                ledger.update_queue(row.get("key"), status=entry["status"], note=entry["note"][:300], **extra)
            if entry["status"] == tap.STATUS:
                pass   # the card is its Telegram message already
            elif entry["status"] == "submitted" or (args.where == "local" and entry["status"] not in ("deferred", "duplicate", "skipped")):
                # a submitted application gets its own message with every answer, to look over afterwards
                notify.send(notify.result_message(row, entry["status"], entry["note"], entry.get("answers", []), args.where),
                            photo=next((s for s in reversed(entry.get("shots", [])) if s), None), url=row.get("url"))
            elif entry["status"] not in ("deferred", "duplicate", "skipped"):
                digest.append({"row": row, "status": entry["status"], "note": entry["note"],
                               "shot": next((s for s in reversed(entry.get("shots", [])) if s), None)})
    if digest:
        shot_of = next((d.get("shot") for d in digest if d.get("shot")), None)
        notify.send(notify.digest_message(digest, args.where), photo=shot_of, silent=True)
    return 1 if failures and failures == len(rows) else 0   # red only when nothing could be processed at all


if __name__ == "__main__":
    sys.exit(main())
