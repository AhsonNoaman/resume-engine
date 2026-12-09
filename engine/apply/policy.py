"""Whether an application may be filled and whether it may be submitted.

Everything here reads apply/answers.yaml (policy:) and the ledger. The rules:
- SET_ME values that a form needs stop that application (status needs_you).
- never_submit_companies are filled but never submitted by the machine.
- auto_submit: none | unknown | all. "unknown" submits only to companies that
  are not tier-listed in the watcher (tiers.yaml is not available here, so the
  row's `tier` field from the dispatch payload is used; missing tier = unknown).
- caps, the daily limit, one application per company per day, and a cooldown
  on the same role are enforced from the ledger.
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
    cooldown = int(pol.get("cooldown_days_same_role", 180))
    if any(role_key(e) == role_key(row) and days_ago(e) <= cooldown for e in submitted):
        return Decision(False, False, [f"same role at {company} submitted in the last {cooldown} days"], "duplicate")
    # daily limit and one per company per day
    today_rows = [e for e in submitted if days_ago(e) == 0]
    if len(today_rows) >= int(pol.get("daily_limit", 30)):
        return Decision(False, False, [f"daily limit of {pol.get('daily_limit', 30)} reached"], "deferred")
    if pol.get("one_per_company_per_day", True) and any(_company_match(company, e.get("company", "")) for e in today_rows):
        return Decision(False, False, [f"already applied to {company} today"], "deferred")
    # caps
    for name, cap in (pol.get("caps") or {}).items():
        if not _company_match(name, company):
            continue
        if cap.get("blocked_until") and today < dt.date.fromisoformat(str(cap["blocked_until"])):
            return Decision(False, False, [f"{name}: blocked until {cap['blocked_until']} ({cap.get('note', 'cap')})"], "capped")
        n = sum(1 for e in submitted if _company_match(name, e.get("company", "")) and days_ago(e) <= int(cap.get("per_days", 365)))
        if n >= int(cap.get("max", 1)):
            return Decision(False, False, [f"{name}: cap of {cap.get('max')} per {cap.get('per_days')} days reached"], "capped")

    reasons: list[str] = []
    submit = True
    mode = str(pol.get("auto_submit", "none")).lower()
    if mode == "none":
        submit, reasons = False, ["auto_submit is none: you press submit"]
    elif mode == "unknown" and row.get("tier"):
        submit, reasons = False, [f"auto_submit is unknown and {company} is a tier {row.get('tier')} company"]
    if any(_company_match(n, company) for n in (pol.get("never_submit_companies") or [])):
        submit, reasons = False, [f"{company} is on your never-submit list"] + reasons
    notes = [n for n in (row.get("notes") or []) if n]
    if notes and pol.get("notes_block_submit", True):
        submit, reasons = False, ["posting needs a look: " + "; ".join(notes)] + reasons
    if str(row.get("status", "ready")) == "check":
        submit, reasons = False, ["the resume build reported a problem; check the PDF"] + reasons
    return Decision(True, submit, reasons)


def may_draft_freetext(answers: dict) -> bool:
    return str((answers.get("policy") or {}).get("freetext", "review")).lower() == "auto"
