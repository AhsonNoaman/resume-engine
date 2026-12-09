#!/usr/bin/env python3
"""Merge apply/queue.json and apply/log.jsonl when a git rebase hits a conflict.

    python engine/merge_state.py          # run inside the conflicted rebase; then `git rebase --continue`

Two runners (the cloud run and your Mac) can commit at the same time. The ledger
is a union of lines; a queue row is kept from whichever side is further along,
so a submitted application is never forgotten and never repeated.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORDER = ["ready", "check", "filled", "needs_local", "needs_you", "deferred", "error", "capped", "skipped",
         "duplicate", "closed", "submitted"]   # later = further along; submitted always wins


def stage(path: str, n: int) -> str:
    r = subprocess.run(["git", "show", f":{n}:{path}"], capture_output=True, text=True, cwd=ROOT)
    return r.stdout if r.returncode == 0 else ""


def conflicted() -> list[str]:
    r = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"], capture_output=True, text=True, cwd=ROOT)
    return [x.strip() for x in r.stdout.splitlines() if x.strip()]


def merge_queue(a: str, b: str) -> str:
    rows: dict[str, dict] = {}
    for text in (a, b):
        try:
            for r in json.loads(text or "[]"):
                k = r.get("key")
                if not k:
                    continue
                old = rows.get(k)
                if old is None or (ORDER.index(r.get("status", "ready")) if r.get("status") in ORDER else 0) >= \
                        (ORDER.index(old.get("status", "ready")) if old.get("status") in ORDER else 0):
                    rows[k] = r if old is None else {**old, **r}
        except ValueError:
            continue
    out = sorted(rows.values(), key=lambda r: r.get("built") or "")
    return json.dumps(out, indent=1, ensure_ascii=False)


def merge_lines(a: str, b: str) -> str:
    seen, out = set(), []
    for line in (a or "").splitlines() + (b or "").splitlines():
        if line.strip() and line not in seen:
            seen.add(line)
            out.append(line)
    return "\n".join(out) + ("\n" if out else "")


def main() -> int:
    done = 0
    for path in conflicted():
        ours, theirs = stage(path, 2), stage(path, 3)
        if path.endswith("queue.json"):
            merged = merge_queue(ours, theirs)
        elif path.endswith((".jsonl", ".md", ".txt")):
            merged = merge_lines(ours, theirs)
        else:
            print(f"[merge] cannot merge {path}; keeping ours", file=sys.stderr)
            merged = ours
        (ROOT / path).write_text(merged)
        subprocess.run(["git", "add", path], cwd=ROOT, check=False)
        done += 1
    print(f"[merge] resolved {done} file(s)", file=sys.stderr)
    bad = 0
    q = ROOT / "apply" / "queue.json"
    if q.exists():
        try:
            json.loads(q.read_text())
        except ValueError:
            print("[merge] apply/queue.json does not parse", file=sys.stderr)
            bad += 1
    for f in (ROOT / "apply").glob("*"):
        if f.is_file() and f.suffix in (".json", ".jsonl", ".md") and "<<<<<<< " in f.read_text(errors="ignore"):
            print(f"[merge] conflict markers left in {f.name}", file=sys.stderr)
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
