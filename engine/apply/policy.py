"""Whether an application may be filled and whether it may be submitted.

Everything here reads apply/answers.yaml (policy:) and the ledger. The rules:
- SET_ME values that a form needs stop that application (status needs_you).
- never_submit_companies are not opened at all: the job and its link go to Telegram, to apply by hand.
- auto_submit: none | unknown | all. "unknown" submits only to companies that
  are not tier-listed in the watcher (tiers.yaml is not available here, so the
  row's `tier` field from the dispatch payload is used; missing tier = unknown).
- caps, the daily limit, one application per company per day, and a cooldown
  on the same role are enforced from the ledger.
- one job posted on two boards (one Greenhouse opening, the row's `opening`) is
  applied to once (engine/apply/jobid.py looks the opening up), and boards that
  share an opening (the row's `siblings`) count as one company for the day.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from .forms import norm


@dataclass
class Decision:
    proceed: bool                      # open the form at all
    submit: bool                       # press submit if everything fills cleanly
    reasons: list[str] = field(default_factory=list)   # why not (first one is the headline)
    status_if_blocked: str = "skipped"  # status to record when proceed is False


def _company_match(name: str, company: str) -> bool:
    a, b = norm(name), norm(company)
    return bool(a and b) and (a == b or (len(a) >= 4 and re.search(rf"\b{re.escape(a)}\b", b) is not None))


def never_submit(row: dict, answers: dict) -> str:
    """The never-submit company a row belongs to ("" = none): by its company name, or by the address of the posting when a
    row carries no name (stripe.com/jobs, jobs.ashbyhq.com/ramp/...)."""
    names = [str(n) for n in ((answers.get("policy") or {}).get("never_submit_companies") or [])]
    company = row.get("company") or ""
    if company:
        return next((n for n in names if _company_match(n, company)), "")
    parts = [x for x in re.split(r"[/.?#&=:]+", (row.get("url") or row.get("apply_url") or "").lower()) if x]
    return next((n for n in names if norm(n).replace(" ", "") in parts), "")


def role_key(row: dict) -> str:
    return f"{norm(row.get('company') or '')}|{norm(row.get('title') or '')}"


def precheck(row: dict, answers: dict, ledger: list[dict], today: dt.date | None = None) -> Decision:
    today = today or dt.datetime.now(dt.timezone.utc).date()   # ledger timestamps are UTC; the Mac's local date is not
    pol = answers.get("policy") or {}
    company = row.get("company") or ""
    key = row.get("key") or row.get("url") or ""
    submitted = [e for e in ledger if e.get("status") == "submitted"]

    def days_ago(e) -> float:
        try:
            return max(0, (today - dt.date.fromisoformat(str(e.get("at", ""))[:10])).days)
        except ValueError:
            return 10**6

    # duplicates
    if any(e.get("key") == key for e in submitted):
        return Decision(False, False, ["already submitted to this posting"], "duplicate")
    opening = row.get("opening")   # one job posted on two boards (engine/apply/jobid.py); a pressed submit counts too
    twin = next((e for e in ledger if opening and e.get("opening") == opening and e.get("key") != key
                 and (e.get("status") == "submitted" or e.get("submit_pressed"))), None)
    if twin is not None:
        same = bool(row.get("url")) and twin.get("url") == row.get("url")   # a --url run names a posting by its address
        return Decision(False, False, ["already submitted to this posting" if same else
                                       "already applied to this job through another of its postings"], "duplicate")
    cooldown = int(pol.get("cooldown_days_same_role", 180))
    if any(role_key(e) == role_key(row) and days_ago(e) <= cooldown for e in submitted):
        return Decision(False, False, [f"same role at {company} submitted in the last {cooldown} days"], "duplicate")
    # daily limit and one per company per day (neither holds back a company you apply to by hand)
    by_hand = never_submit(row, answers)
    today_rows = [e for e in submitted if days_ago(e) == 0]
    if not by_hand and len(today_rows) >= int(pol.get("daily_limit", 30)):
        return Decision(False, False, [f"daily limit of {pol.get('daily_limit', 30)} reached"], "deferred")
    if not by_hand and pol.get("one_per_company_per_day", True):
        sib = set(row.get("siblings") or ())   # the same employer's other boards (they share an opening): one employer
        same = next((e for e in today_rows if _company_match(company, e.get("company", "")) or norm(e.get("company") or "") in sib), None)
        if same is not None:
            via = "" if _company_match(company, same.get("company", "")) else f" (through {same.get('company')})"
            return Decision(False, False, [f"already applied to {company} today{via}"], "deferred")
    # caps
    for name, cap in (pol.get("caps") or {}).items():
        if not _company_match(name, company):
            continue
        if cap.get("blocked_until") and today < dt.date.fromisoformat(str(cap["blocked_until"])):
            return Decision(False, False, [f"{name}: blocked until {cap['blocked_until']} ({cap.get('note', 'cap')})"], "capped")
        n = sum(1 for e in submitted if _company_match(name, e.get("company", "")) and days_ago(e) <= int(cap.get("per_days", 365)))
        if n >= int(cap.get("max", 1)):
            return Decision(False, False, [f"{name}: cap of {cap.get('max')} per {cap.get('per_days')} days reached"], "capped")
    if by_hand:   # not opened, not filled: the job and its link are yours
        return Decision(False, False, [f"{company or by_hand} is on your never-submit list: not opened, apply by hand"], "needs_you")

    reasons: list[str] = []
    submit = True
    mode = str(pol.get("auto_submit", "none")).lower()
    if mode == "none":
        submit, reasons = False, ["auto_submit is none: you press submit"]
    elif mode == "unknown" and row.get("tier"):
        submit, reasons = False, [f"auto_submit is unknown and {company} is a tier {row.get('tier')} company"]
    notes = [n for n in (row.get("notes") or []) if n]
    if notes and pol.get("notes_block_submit", True):
        submit, reasons = False, ["posting needs a look: " + "; ".join(notes)] + reasons
    if str(row.get("status", "ready")) == "check":
        submit, reasons = False, ["the resume build reported a problem; check the PDF"] + reasons
    return Decision(True, submit, reasons)


def may_draft_freetext(answers: dict) -> bool:
    return str((answers.get("policy") or {}).get("freetext", "review")).lower() == "auto"
