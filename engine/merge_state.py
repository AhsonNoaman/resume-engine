#!/usr/bin/env python3
"""Merge apply/queue.json and apply/log.jsonl when a git rebase hits a conflict.

    python engine/merge_state.py          # run inside the conflicted rebase; then `git rebase --continue`

Two runners (the cloud run and your Mac) can commit at the same time. The ledger
is a union of lines. A queue row that only one side changed since the commit both
started from is taken from that side (the Mac's "waiting for your tap" survives a
cloud run that never touched the row); a row both sides changed is kept from
whichever is further along, so a submitted application is never forgotten and
never repeated. A row on only one side is kept. apply/taps.json merges by key the
same way, so a tap recorded while the Mac used another one is not lost. Any other
file keeps the upstream copy (ours), as before, read as bytes so a screenshot or a
PDF both sides wrote no longer stops the merge.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORDER = ["ready", "check", "filled", "needs_local", "needs_you", "awaiting_tap", "deferred", "error", "capped", "skipped",
         "duplicate", "closed", "submitted"]   # later = further along; submitted always wins


def stage(path: str, n: int) -> str:
    """The file as stage n has it (1 the base both started from, 2 ours, 3 theirs); "" when that stage has none."""
    r = subprocess.run(["git", "show", f":{n}:{path}"], capture_output=True, cwd=ROOT)
    return r.stdout.decode("utf-8") if r.returncode == 0 else ""


def keep_one_side(path: str) -> None:
    """A file that is not merged as text: the upstream copy (ours), else the other side's, else gone on both."""
    for side in ("--ours", "--theirs"):
        if subprocess.run(["git", "checkout", side, "--", path], capture_output=True, cwd=ROOT).returncode == 0:
            subprocess.run(["git", "add", "--", path], capture_output=True, cwd=ROOT)
            return
    subprocess.run(["git", "rm", "-q", "--cached", "--ignore-unmatch", "--", path], capture_output=True, cwd=ROOT)


def conflicted() -> list[str]:
    r = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"], capture_output=True, text=True, cwd=ROOT)
    return [x.strip() for x in r.stdout.splitlines() if x.strip()]


def _rows(text: str, side: str = "") -> dict[str, dict]:
    try:
        return {r["key"]: r for r in json.loads(text or "[]") if isinstance(r, dict) and r.get("key")}
    except ValueError:
        if side:
            print(f"[merge] WARNING: apply/queue.json on the {side} side does not parse; only the other side's rows are kept", file=sys.stderr)
        return {}


def _rank(r: dict) -> int:
    return ORDER.index(r.get("status", "ready")) if r.get("status") in ORDER else 0


def merge_queue(a: str, b: str, base: str = "") -> str:
    """Both sides' rows, by key. `base` is the queue both sides started from (git's stage 1), when there is one."""
    ra, rb, ro = _rows(a, "ours"), _rows(b, "theirs"), _rows(base)
    rows: dict[str, dict] = {}
    for k in list(ra) + [k for k in rb if k not in ra]:
        x, y, o = ra.get(k), rb.get(k), ro.get(k)
        if x is None or y is None:
            rows[k] = x if y is None else y   # a row on one side only is kept
        elif o is not None and x == o:
            rows[k] = y                     # only b changed it
        elif o is not None and y == o:
            rows[k] = x                     # only a changed it
        else:
            rows[k] = {**x, **y} if _rank(y) >= _rank(x) else x
    out = sorted(rows.values(), key=lambda r: r.get("built") or "")
    return json.dumps(out, indent=1, ensure_ascii=False)


def merge_taps(a: str, b: str, base: str = "") -> str:
    """apply/taps.json, by key: a tap one side used up (removed) and the other left alone is gone; a tap recorded on either
    side is kept, the newer one when both changed it."""
    def load(text: str) -> dict | None:
        try:
            d = json.loads(text or "{}")
            return d if isinstance(d, dict) else None
        except ValueError:
            return None
    ta, tb, to = load(a), load(b), load(base)
    if ta is None or tb is None:   # one side does not parse: the upstream copy, as before
        print("[merge] WARNING: apply/taps.json on one side does not parse; keeping ours", file=sys.stderr)
        return a if ta is not None else b
    to = to or {}
    out: dict = {}
    for k in list(ta) + [k for k in tb if k not in ta]:
        x, y, o = ta.get(k), tb.get(k), to.get(k)
        if x is None or y is None:
            kept = x if y is None else y
            if o is not None and kept == o:
                continue
            out[k] = kept
        elif o is not None and x == o:
            out[k] = y
        elif o is not None and y == o:
            out[k] = x
        else:
            out[k] = y if str((y or {}).get("at", "")) >= str((x or {}).get("at", "")) else x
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
        try:
            if path.endswith("queue.json"):
                merged = merge_queue(stage(path, 2), stage(path, 3), stage(path, 1))
            elif path.endswith("taps.json"):
                merged = merge_taps(stage(path, 2), stage(path, 3), stage(path, 1))
            elif path.endswith((".jsonl", ".md", ".txt")):
                merged = merge_lines(stage(path, 2), stage(path, 3))
            else:
                merged = None
        except UnicodeDecodeError:
            merged = None
        if merged is None:   # a screenshot, a PDF both sides built: one side's bytes
            print(f"[merge] {path}: kept one side's copy", file=sys.stderr)
            keep_one_side(path)
        else:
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
