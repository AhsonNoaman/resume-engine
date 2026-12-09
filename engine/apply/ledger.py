"""apply/log.jsonl is the ledger: one line per attempt, append-only. apply/log.md
is regenerated from it for reading on GitHub. apply/queue.json rows carry the
latest status so the next run knows what to pick up."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
APPLY = ROOT / "apply"
STATUSES = ("submitted", "needs_you", "needs_local", "closed", "capped", "duplicate", "deferred", "skipped", "error", "filled")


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


def append(entry: dict, path: Path | None = None) -> None:
    p = path or APPLY / "log.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at": now(), **entry}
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
                        "status": "submitted", "where": "manual", "note": r.get("note", "")})
    return out


def mark(key: str, status: str, note: str = "", where: str = "manual") -> bool:
    """Record a row you finished (or skipped) yourself: the log, the queue and log.md all learn about it."""
    row = next((r for r in read_queue() if r.get("key") == key), None)
    if row is None:
        return False
    entry = {"at": now(), "key": key, "company": row.get("company"), "title": row.get("title"), "url": row.get("url"),
             "status": status, "where": where, "note": note}
    append(entry)
    update_queue(key, status=status, note=note, submitted_at=now() if status == "submitted" else row.get("submitted_at"))
    return True


def update_queue(key: str, **changes) -> None:
    rows = read_queue()
    for r in rows:
        if r.get("key") == key:
            r.update(changes)
            r["updated"] = now()
    write_queue(rows)


def main(argv=None) -> int:
    """python -m engine.apply.ledger mark <key> submitted|skipped [--note "..."]"""
    import argparse
    ap = argparse.ArgumentParser(description=main.__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mark", help="record a row you handled yourself")
    m.add_argument("key")
    m.add_argument("status", choices=["submitted", "skipped", "closed", "ready"])
    m.add_argument("--note", default="")
    args = ap.parse_args(argv)
    if args.cmd == "mark":
        if not mark(args.key, args.status, args.note):
            print(f"no queue row with key {args.key!r}")
            return 1
        print(f"{args.key}: {args.status}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
