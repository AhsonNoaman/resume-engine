"""One opening, more than one board.

A company can post one opening on several Greenhouse boards: its own and a referrals board (Dalio Family Office and
DFO Referrals), a parent company's and a subsidiary's (AEG Worldwide and AXS). Each post has its own id and address, so
the engine saw two postings and applied to both, two minutes apart (December 30 and 31, 2026). Greenhouse gives every
post of one opening the same internal_job_id. The engine looks it up before it decides on a row and the ledger keeps it
("opening"), so the second post of a job already applied to is a duplicate (policy.precheck).

Three answers: "greenhouse:<internal_job_id>"; "" when the row is not a Greenhouse post or the board says the post is gone;
None when Greenhouse did not answer. run.py holds a row back for an hour when its own lookup, or that of an earlier
application with a close title, got no answer and the two could be one job (possible_twin, unresolved): a duplicate cannot
be taken back, an hour can. Every real run also takes off the to-do list the posts of jobs already applied to
(retire_applied).

Limits: an application made through a company's careers page (an address with gh_jid= and no board) before the ledger kept
boards cannot be looked up again, and neither can a post that has closed since.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .adapters.greenhouse import Greenhouse
from .forms import norm

FINISHED = {"submitted", "closed", "duplicate", "skipped", "capped"}   # as tailor.DONE_STATUSES: nothing left to do
_cache: dict[tuple[str, str, bool], str] = {}   # answers only: an opening, or "" for a post that is gone
_misses = 0          # lookups in a row that got no answer
_pause_until = 0.0   # after three of those, none until this time (one minute); the next answer starts the count again
PAUSE = 60.0


def _fetch(url: str) -> dict | None:
    """The board's public job record (no key needed): {} when the board says there is no such post (404, 410), None
    when there is no answer to go by (a timeout, an outage, 403, 429, a reply that is not JSON)."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "resume-engine"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.load(r)
            return d if isinstance(d, dict) else None
    except urllib.error.HTTPError as e:
        return {} if e.code in (404, 410) else None
    except Exception:  # noqa: BLE001
        return None


def _greenhouse(row: dict) -> tuple[str, str, bool]:
    """(board, post id, EU) when the row is a Greenhouse posting the engine can name, else ("", "", False)."""
    urls = f"{row.get('apply_url') or ''} {row.get('url') or ''}"
    if not (row.get("ats") == "greenhouse" or "greenhouse.io" in urls or "gh_jid=" in urls
            or str(row.get("key") or "").startswith("gh:")):
        return "", "", False
    board, jid, eu = Greenhouse._ids(row)
    return (board, jid, eu) if board and jid else ("", "", False)


def lookup(row: dict) -> str | None:
    """The row's opening ("greenhouse:<internal_job_id>"); "" when it is not a Greenhouse post or the post is gone; None
    when Greenhouse did not answer. An answer is kept for the run; no answer is asked again next time, unless three
    lookups in a row went unanswered in the last minute."""
    global _misses, _pause_until
    if row.get("opening"):
        return str(row["opening"])
    board, jid, eu = _greenhouse(row)
    if not board:
        return ""
    k = (board.lower(), jid, eu)
    if k in _cache:
        return _cache[k]
    if _misses >= 3 and time.monotonic() < _pause_until:
        return None
    d = _fetch(f"https://boards-api{'.eu' if eu else ''}.greenhouse.io/v1/boards/{board}/jobs/{jid}")
    if d is None:
        _misses += 1
        if _misses >= 3:
            _pause_until = time.monotonic() + PAUSE
            print(f"[apply] Greenhouse did not answer {_misses} lookups in a row: none for a minute", flush=True)
        return None
    _misses = 0
    internal = d.get("internal_job_id")
    _cache[k] = f"greenhouse:{internal}" if internal else ""
    return _cache[k]


def opening(row: dict) -> str:
    """lookup(), with no answer read as no opening."""
    return lookup(row) or ""


def _words(title: str) -> set[str]:
    return set(norm(title or "").split())


def close_titles(a: str, b: str) -> bool:
    """One opening keeps its title on every board, or nearly ("Programs and Operations Intern" and "Philanthropies
    Programs and Operations Intern")."""
    x, y = _words(a), _words(b)
    return bool(x and y) and (x <= y or y <= x or len(x & y) / len(x | y) >= 0.6)


def fill_in(led: list[dict], row: dict, limit: int = 6) -> int:
    """Applications from before the ledger kept openings: the ones whose title is close to this row's are looked up, so a
    job applied to before this change is still recognised on its other board. At most `limit` lookups for a row; an
    answer is kept on the entry for the run, no answer is asked again for the next row. Returns the lookups made."""
    if not row.get("opening"):
        return 0
    title = row.get("title") or ""
    todo = [e for e in led if "opening" not in e and e.get("key") != row.get("key")
            and (e.get("status") == "submitted" or e.get("submit_pressed")) and close_titles(title, e.get("title") or "")]
    def closeness(e: dict) -> float:
        a, b = _words(title), _words(e.get("title") or "")
        return len(a & b) / max(1, len(a | b))
    # the closest title first and, among equals ("Business Operations Intern" at many companies), the newest: a twin is
    # posted at the same moment as this row, so it is never left behind the limit by years of older applications
    todo.sort(key=lambda e: (closeness(e), str(e.get("at") or "")), reverse=True)
    n = 0
    for e in todo:
        if n >= limit:
            break
        if not _greenhouse(e)[0]:
            e["opening"] = ""   # not a post the engine can name again (a careers-page address without its board)
            continue
        got = lookup(e)
        n += 1
        if got is not None:
            e["opening"] = got
            e.pop("_unanswered", None)
        else:
            e["_unanswered"] = True   # in memory only: the ledger file is never written from these entries
    return n


def unresolved(led: list[dict], row: dict) -> bool:
    """An earlier application with a close title whose lookup went unanswered: it may be this job, so the row waits."""
    title = row.get("title") or ""
    return any(e.get("_unanswered") and "opening" not in e and e.get("key") != row.get("key")
               and close_titles(title, e.get("title") or "") for e in led)


def possible_twin(row: dict, waiting: list[dict], led: list[dict]) -> bool:
    """Another posting that may be this row's job, still waiting or already applied to: a close title, or an application
    to the same board or company (one opening's posts for two cities: "... Intern - New York" and "... - Toronto")."""
    key, title = row.get("key"), row.get("title") or ""
    board, company = _greenhouse(row)[0].lower(), norm(row.get("company") or "")

    def same_place(x: dict) -> bool:
        return bool(board and _greenhouse(x)[0].lower() == board) or bool(company and norm(x.get("company") or "") == company)
    return any(r.get("key") != key and close_titles(title, r.get("title") or "") for r in waiting) or \
        any(e.get("key") != key and (e.get("status") == "submitted" or e.get("submit_pressed"))
            and (close_titles(title, e.get("title") or "") or same_place(e)) for e in led)


def siblings(items: list[dict]) -> dict[str, set[str]]:
    """Company names that share an opening, as one employer (norm(name) -> the other names): Dalio Family Office and
    DFO Referrals. Joined through any chain of shared openings."""
    parent: dict[str, str] = {}

    def root(x: str) -> str:
        while parent.setdefault(x, x) != x:
            x = parent[x]
        return x
    first: dict[str, str] = {}
    for x in items:
        o, c = x.get("opening"), norm(x.get("company") or "")
        if not (o and c):
            continue
        if o in first:
            parent[root(c)] = root(first[o])
        else:
            first[o] = c
            root(c)
    groups: dict[str, set[str]] = {}
    for c in parent:
        groups.setdefault(root(c), set()).add(c)
    return {c: g - {c} for g in groups.values() if len(g) > 1 for c in g}


def retire_applied(led: list[dict], pending: set) -> int:
    """Waiting Greenhouse rows whose job was already applied to, through another of its postings (by the engine, a pressed
    submit, or by hand and recorded with `ledger mark`), leave the to-do list as duplicates, so nobody applies to the job
    again by hand. Run at the start of every real run and after each submission. Openings are compared, not titles, so
    one opening's posts for several cities are caught too; applications from before the ledger kept openings are looked up
    by close title (fill_in). A lookup that goes unanswered is simply tried again on the next run. Rows of this run
    not reached yet (`pending`) are left to the policy check. Returns how many."""
    from . import ledger   # here, not at the top: ledger.mark calls this module
    n = 0
    for other in ledger.read_queue():
        if (other.get("key") in pending or other.get("status") in FINISHED or other.get("submit_pressed")
                or not _greenhouse(other)[0]):
            continue
        opening = lookup(other)
        if not opening:
            continue
        fill_in(led, {**other, "opening": opening})
        twin = next((e for e in led if e.get("opening") == opening and e.get("key") != other.get("key")
                     and (e.get("status") == "submitted" or e.get("submit_pressed"))), None)
        if twin is None:
            continue
        note = f"already applied to this job through another of its postings ({twin.get('company')}, {twin.get('key')})"
        entry = {"key": other.get("key"), "company": other.get("company"), "title": other.get("title"), "url": other.get("url"),
                 "where": "retired", "status": "duplicate", "note": note, "answers": [], "shots": [], "opening": opening}
        led.append({"at": ledger.now(), **entry})
        ledger.append(entry)
        ledger.update_queue(other["key"], status="duplicate", note=note)
        n += 1
    return n
