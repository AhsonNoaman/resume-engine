"""Multi-step applications (Workday) on your Mac, with your tap at every point that speaks for you.

    sign in  ->  (no account: card "Create a Workday account at X with <email>?", your tap creates it)
    each step: read the questions, answer them (rules, Claude, the bank), upload the resume, Save and Continue
    a terms box on a step: card "Accept terms and continue", your tap ticks it on the next run
    the review page: card with every answer, "Accept terms and submit", your tap submits on the next run

A tap only counts for the exact card it was made on (tap.fingerprint over the answers and terms shown), and the
answers Claude wrote are saved on the row so the next run repeats them word for word. Nothing here runs in the
cloud: Workday blocks GitHub's servers, and the cloud keeps handing these rows over exactly as before.

Needs on your Mac, in the repo's .env (never committed): WORKDAY_PASSWORD, the one password for every Workday site.
"""
from __future__ import annotations

import os
import traceback
from pathlib import Path

from . import tap
from .answers import Context

MAX_STEPS = 12


def _card(row, answers, terms, system, fp, stage, photo):
    return tap.send_card(row, answers, terms, system, fp, photo=photo, stage=stage)


def apply_steps(pw, row: dict, answers: dict, where: str, adapter, launch, shot, masked_shot, decide_answers, remembered,
                dry_run: bool = False) -> dict:
    """Returns the ledger entry, in the same shape as run.apply_one's."""
    key = row.get("key") or row.get("url") or ""
    entry = {"key": key, "company": row.get("company"), "title": row.get("title"), "url": row.get("url"),
             "where": where, "status": "error", "note": "", "answers": [], "shots": []}
    root = Path(__file__).resolve().parent.parent.parent
    resume = root / (row.get("resume") or "")
    if not row.get("resume") or not resume.exists():
        entry.update(status="needs_you", note="resume PDF not found; rebuild it with engine/tailor.py")
        return entry
    email = str(((answers.get("identity") or {}).get("email")) or "").strip()
    password = os.environ.get("WORKDAY_PASSWORD", "")
    ctx = Context(answers, row)
    cached = dict(row.get("tap_answers") or {})
    terms_ok = set(row.get("terms_ok") or [])
    browser, context = launch(pw, where, None)
    page = context.new_page()
    page.set_default_timeout(20000)

    def photo():
        return next((s for s in reversed(entry["shots"]) if s), None)

    try:
        opened = adapter.open(page, row)
        if not opened.ok:
            entry.update(status="closed" if opened.reason in ("closed", "not_found") else "needs_you",
                         note=f"could not open the Workday form ({opened.reason or 'unknown'})")
            entry["shots"].append(shot(page, key, "open"))
            return entry

        # ---------------------------------------------------------------- account
        st = adapter.state(page)
        if st in ("signin", "create"):
            if not password:
                entry.update(status="needs_you", note="Workday asks you to sign in: add WORKDAY_PASSWORD to the repo's .env on "
                                                      "your Mac (one password for every Workday site); nothing was typed")
                return entry
            if not email:
                entry.update(status="needs_you", note="no application e-mail in answers.yaml (identity.email)")
                return entry
            if st == "signin":
                ok, why = adapter.sign_in(page, email, password)
                if not ok and not adapter.to_create(page):
                    entry.update(status="needs_you", note=f"Workday sign-in did not work ({why}); nothing else was done")
                    entry["shots"].append(shot(page, key, "signin"))
                    return entry
                st = adapter.state(page)
            if st == "create":
                terms = adapter.account_terms(page)
                shown = [{"label": f"New Workday account at {row.get('company') or 'this company'}", "value": email, "source": "rule"}]
                fp = tap.fingerprint(key + "#account", shown, terms)
                entry["tap_fp"] = fp
                if tap.matches(key, fp):
                    ok, why = adapter.create_account(page, email, password)
                    tap.consume(key)
                    if not ok:
                        note = (f"Workday sent a verification e-mail to {email}: open its link, and the next run signs in"
                                if why == "verify" else f"the Workday account was not created ({why})")
                        entry.update(status="needs_you", note=note)
                        entry["shots"].append(shot(page, key, "account"))
                        return entry
                    entry["note"] += "Workday account created after your tap; "
                else:
                    entry["shots"].append(shot(page, key, "account"))
                    if dry_run:
                        entry.update(status="filled", note="dry run: stopped at Workday's create-account page")
                        return entry
                    sent = _card(row, shown, terms, "Workday", fp, "account", photo())
                    entry.update(status=tap.STATUS if sent else "needs_you",
                                 note="no Workday account here yet: waiting for your tap to create one" if sent else
                                      "no Workday account here yet, and the Telegram card could not be sent")
                    return entry

        # ---------------------------------------------------------------- steps
        uploaded, shown_all, terms_all = False, [], []
        for _ in range(MAX_STEPS):
            st = adapter.state(page)
            if st in ("review", "done"):
                break
            if adapter.captcha_present(page):
                entry.update(status="needs_you", note=entry["note"] + "a CAPTCHA is on the Workday step: finish it in Chrome")
                return entry
            if adapter.has_upload(page) and not uploaded:
                adapter.upload_resume(page, str(resume))
                uploaded = True
            fields = adapter.fields(page)
            decided, _ = decide_answers([f for f in fields if f.kind != "file"], ctx, row, answers, cached=cached)
            cached.update(remembered(decided))
            terms = tap.terms_items(page, [f for f, _ in decided])
            term_ids = {t["id"] for t in terms}
            unresolved = []
            for f, a in decided:
                if f.id in term_ids:
                    continue
                if a.value in (None, "") or a.source in ("skip", "unknown", "set_me", "protected"):
                    if f.required:
                        unresolved.append(f)
                    continue
                try:
                    adapter.fill(page, f, a.value)
                except Exception as e:  # noqa: BLE001
                    a.note = f"fill failed: {type(e).__name__}: {str(e)[:120]}"
                    if f.required:
                        unresolved.append(f)
                shown_all.append({"label": f.label[:160], "value": a.value if isinstance(a.value, (bool, list)) else str(a.value)[:400],
                                  "source": a.source, "required": f.required, "id": f.id, "note": a.note})
            entry["answers"] = shown_all
            entry["shots"].append(masked_shot(page, key, "step", decided))
            if unresolved:
                entry.update(status="needs_you", note=entry["note"] + "Workday questions I could not answer: " +
                             "; ".join(f.label[:80] for f in unresolved[:5]))
                return entry
            if terms:
                fp = tap.fingerprint(key + "#terms", shown_all, terms)
                if fp in terms_ok or tap.matches(key, fp):
                    tap.tick_terms(adapter, page, [f for f, _ in decided], terms)
                    if tap.matches(key, fp):
                        tap.consume(key)
                    terms_ok.add(fp)
                    entry["terms_ok"] = sorted(terms_ok)
                    terms_all += terms
                else:
                    entry["tap_fp"], entry["tap_answers"] = fp, cached
                    if dry_run:
                        entry.update(status="filled", note=entry["note"] + "dry run: stopped at a Workday terms box")
                        return entry
                    sent = _card(row, shown_all, terms, "Workday", fp, "terms", photo())
                    entry.update(status=tap.STATUS if sent else "needs_you",
                                 note=entry["note"] + ("filled up to a terms box: waiting for your tap" if sent else
                                                       "filled up to a terms box; the Telegram card could not be sent"))
                    return entry
            errs = adapter.next_step(page)
            if errs:
                entry.update(status="needs_you", note=entry["note"] + "Workday did not move to the next step: " + "; ".join(errs)[:250])
                entry["shots"].append(shot(page, key, "stepError"))
                return entry
        else:
            entry.update(status="needs_you", note=entry["note"] + f"more than {MAX_STEPS} Workday steps: finish it in Chrome")
            return entry

        if adapter.state(page) == "done":
            entry.update(status="needs_you", note=entry["note"] + "Workday already shows this application as submitted")
            return entry
        if not uploaded:
            entry.update(status="needs_you", note=entry["note"] + "the resume was never asked for: check the application in Chrome")
            return entry

        # ---------------------------------------------------------------- review: your tap submits
        entry["shots"].append(shot(page, key, "review"))
        fp = tap.fingerprint(key, shown_all, terms_all)
        entry["tap_fp"], entry["tap_answers"] = fp, cached
        if dry_run:
            entry.update(status="filled", note=entry["note"] + f"dry run: reached Workday's review page with {len(shown_all)} answers")
            return entry
        if not tap.matches(key, fp):
            sent = _card(row, shown_all, terms_all, "Workday", fp, "submit", photo())
            entry.update(status=tap.STATUS if sent else "needs_you",
                         note=entry["note"] + ("on Workday's review page: waiting for your tap to submit" if sent else
                                               "on Workday's review page; the Telegram card could not be sent"))
            return entry
        entry["tapped"] = True
        tap.consume(key)   # one tap, one press: never pressed again by a later run
        result = adapter.submit(page)
        entry["shots"].append(shot(page, key, "aftersubmit"))
        if result.ok:
            entry.update(status="submitted", note=entry["note"] + "submitted after your tap: " + result.message)
        else:
            entry.update(status="needs_you", submit_pressed=True,
                         note=entry["note"] + f"submit pressed after your tap, no confirmation ({result.message}): "
                                              "check your e-mail before applying again")
        return entry
    except Exception as e:  # noqa: BLE001
        entry.update(status="error", note=entry["note"] + f"{type(e).__name__}: {str(e)[:200]}")
        entry["trace"] = traceback.format_exc()[-1500:]
        try:
            entry["shots"].append(shot(page, key, "error"))
        except Exception:  # noqa: BLE001
            pass
        return entry
    finally:
        try:
            browser.close()
        except Exception:  # noqa: BLE001
            pass
