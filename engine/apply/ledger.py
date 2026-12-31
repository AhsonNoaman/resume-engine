"""apply/log.jsonl is the ledger: one line per attempt, append-only. apply/log.md
is regenerated from it for reading on GitHub. apply/queue.json rows carry the
latest status so the next run knows what to pick up."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
APPLY = ROOT / "apply"
STATUSES = ("submitted", "needs_you", "needs_local", "closed", "capped", "duplicate", "deferred", "skipped", "error", "filled", "awaiting_tap")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_ledger(path: Path | None = None) -> list[dict]:
    p = path or APPLY / "log.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


import re as _re

# This repository is public: the log keeps which questions were answered, never your phone, e-mail or address.
LOG_MASK = _re.compile(r"street|address|postal|zip|phone|mobile|cell|e-?mail", _re.I)


def _masked(entry: dict) -> dict:
    out = dict(entry)
    if isinstance(out.get("answers"), list):
        out["answers"] = [{**a, "value": "***"} if isinstance(a, dict) and LOG_MASK.search(str(a.get("label") or ""))
                          and a.get("value") not in (None, "", False) else a for a in out["answers"]]
    if isinstance(out.get("tap_answers"), dict):
        out["tap_answers"] = {k: ({**v, "value": "***"} if LOG_MASK.search(k) else v) for k, v in out["tap_answers"].items()}
    return out


def append(entry: dict, path: Path | None = None) -> None:
    p = path or APPLY / "log.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at": now(), **_masked(entry)}
    with p.open("a") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
    render_md(read_ledger(p), p.with_suffix(".md"))


def render_md(entries: list[dict], out: Path) -> None:
    """apply/log.md: one line per attempt, newest first, with the answers Claude chose folded under it."""
    rows = ["# Application log", "", "Newest first. Every attempt is here; `apply/log.jsonl` is the same record for programs.", "",
            "| When (UTC) | Status | Company | Role | Where | Note |", "|---|---|---|---|---|---|"]
    esc = lambda s: str(s or "").replace("|", "/").replace("\n", " ")  # noqa: E731
    for e in reversed(entries):
        link = f"[{esc(e.get('title'))}]({e.get('url')})" if e.get("url") else esc(e.get("title"))
        rows.append(f"| {e.get('at', '')[:16].replace('T', ' ')} | {esc(e.get('status'))} | {esc(e.get('company'))} | "
                    f"{link} | {esc(e.get('where'))} | {esc(e.get('note'))[:160]} |")
    details = [e for e in reversed(entries) if any(a.get("source") in ("llm", "draft") for a in e.get("answers") or [])]
    if details:
        rows += ["", "## Answers Claude chose", ""]
        for e in details:
            rows.append(f"<details><summary>{esc(e.get('at', ''))[:16]} {esc(e.get('company'))}: {esc(e.get('title'))} ({esc(e.get('status'))})</summary>")
            rows.append("")
            for a in e.get("answers") or []:
                if a.get("source") in ("llm", "draft"):
                    rows.append(f"- {esc(a.get('label'))[:120]}: {esc(a.get('value'))[:600]}")
            rows += ["", "</details>", ""]
    out.write_text("\n".join(rows) + "\n")


def read_queue() -> list[dict]:
    q = APPLY / "queue.json"
    try:
        return json.loads(q.read_text()) if q.exists() else []
    except ValueError:
        return []


def write_queue(rows: list[dict]) -> None:
    (APPLY / "queue.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))


def manual_entries() -> list[dict]:
    """Queue rows marked submitted by hand, as ledger entries, so caps, duplicates and the once-a-day
    rule see them. Rows the log already knows are left out."""
    known = {e.get("key") for e in read_ledger() if e.get("status") == "submitted"}
    out = []
    for r in read_queue():
        if r.get("status") == "submitted" and r.get("key") not in known:
            out.append({"at": r.get("submitted_at") or r.get("updated") or r.get("built") or now(), "key": r.get("key"),
                        "company": r.get("company"), "title": r.get("title"), "url": r.get("url"),
                        "status": "submitted", "where": "manual", "note": r.get("note", ""), **_board(r)})
    return out


def _board(r: dict) -> dict:
    """The board of a row (a careers-page address names none), so engine/apply/jobid.py can look its opening up again."""
    return {k: r[k] for k in ("board", "opening") if r.get(k)}


def mark(key: str, status: str, note: str = "", where: str = "manual") -> bool:
    """Record a row you finished (or skipped) yourself: the log, the queue and log.md all learn about it. A submission
    keeps the job's opening, and the job's other postings leave the to-do list (engine/apply/jobid.py)."""
    from . import jobid   # here, not at the top: jobid uses this module
    row = next((r for r in read_queue() if r.get("key") == key), None)
    if row is None:
        return False
    entry = {"at": now(), "key": key, "company": row.get("company"), "title": row.get("title"), "url": row.get("url"),
             "status": status, "where": where, "note": note, **_board(row)}
    if status == "submitted" and not entry.get("opening"):
        opening = jobid.opening(row)   # the job behind the posting, while the post is up: its other postings are duplicates
        if opening:
            entry["opening"] = opening
    append(entry)
    update_queue(key, status=status, note=note, submitted_at=now() if status == "submitted" else row.get("submitted_at"))
    if status == "submitted":
        try:   # the job's other postings leave the to-do list now, not on the next run
            jobid.retire_applied(read_ledger() + manual_entries(), set())
        except Exception as e:  # noqa: BLE001
            print(f"[ledger] taking duplicates off the to-do list skipped ({type(e).__name__})")
    return True


def update_queue(key: str, **changes) -> None:
    rows = read_queue()
    for r in rows:
        if r.get("key") == key:
            r.update(changes)
            r["updated"] = now()
    write_queue(rows)


def list_rows(priority: str = "1,2", days: int = 7, status: str = "", company: str = "") -> list[dict]:
    """Queue rows of these priorities posted (or added) in the last `days`, newest first."""
    import datetime as dt
    want = {x.strip() for x in str(priority).split(",") if x.strip()}
    statuses = {x.strip() for x in status.split(",") if x.strip()}
    since = dt.datetime.now(dt.timezone.utc).timestamp() - days * 86400 if days else 0
    out = []
    for r in read_queue():
        if want and str(r.get("priority") or "") not in want:
            continue
        if statuses and r.get("status") not in statuses:
            continue
        if company and company.lower() not in (r.get("company") or "").lower():
            continue
        when = r.get("posted") or 0
        if not when:   # no posting date known: the day the resume was built
            try:
                when = dt.datetime.fromisoformat((r.get("built") or "1970-01-01T00:00") + "+00:00").timestamp()
            except Exception:  # noqa: BLE001
                when = 0
        if since and when < since:
            continue
        out.append((when, r))
    out.sort(key=lambda x: -x[0])
    return [dict(r, _when=w) for w, r in out]


def format_rows(rows: list[dict]) -> str:
    import datetime as dt
    lines = []
    for r in rows:
        day = dt.datetime.fromtimestamp(r["_when"], dt.timezone.utc).strftime("%b %d") if r.get("_when") else "?"
        lines.append(f"P{r.get('priority')}  {str(r.get('status') or ''):11} {day}  {r.get('company')}: {r.get('title')}"
                     f"  ({r.get('city') or r.get('location') or ''})\n      {r.get('url')}")
    return "\n".join(lines) if lines else "nothing matches"


def main(argv=None) -> int:
    """python -m engine.apply.ledger list [--priority 1,2] [--days 7] [--status submitted,needs_you] [--company x]
    python -m engine.apply.ledger mark <key> submitted|skipped [--note "..."]"""
    import argparse
    ap = argparse.ArgumentParser(description=main.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="the recent matches: P1 and P2 by default, newest first")
    ls.add_argument("--priority", default="1,2", help="comma-separated priorities (default 1,2; 'all' for every row)")
    ls.add_argument("--days", type=int, default=7, help="how far back (default 7; 0 = everything)")
    ls.add_argument("--status", default="", help="only these statuses, comma-separated (submitted, needs_you, needs_local, ready...)")
    ls.add_argument("--company", default="", help="only companies whose name contains this")
    m = sub.add_parser("mark", help="record a row you handled yourself")
    m.add_argument("key")
    m.add_argument("status", choices=["submitted", "skipped", "closed", "ready"])
    m.add_argument("--note", default="")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        rows = list_rows("" if args.priority == "all" else args.priority, args.days, args.status, args.company)
        print(format_rows(rows))
        print(f"\n{len(rows)} row(s)")
    elif args.cmd == "mark":
        if not mark(args.key, args.status, args.note):
            print(f"no queue row with key {args.key!r}")
            return 1
        print(f"{args.key}: {args.status}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
