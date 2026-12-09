#!/usr/bin/env python3
"""Catch up on matches the watcher found, straight from its repo.

    python engine/inbox.py                 # print the jobs that still need a resume, as JSON
    python engine/inbox.py --prune         # also delete out/ files of rows that left the queue

The watcher dispatches a payload for each run, but GitHub drops a queued run
when a second one is already waiting. So the pipeline treats the dispatch as a
wake-up call and reads data/hits.jsonl from the (public) watcher repo as the
real inbox: every match of priority <= TAILOR_MIN_PRIORITY found in the last
INBOX_HOURS that has no row in apply/queue.json gets a resume.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "apply" / "state.json"


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(st: dict):
    STATE.write_text(json.dumps(st, indent=1))


def watcher_repo(payload: dict | None = None) -> str:
    """owner/name of the watcher repo: payload, then WATCHER_REPO, then what the last run saw."""
    st = load_state()
    repo = ((payload or {}).get("watcher") or os.environ.get("WATCHER_REPO") or st.get("watcher") or "").strip()
    if repo and repo != st.get("watcher"):
        st["watcher"] = repo
        save_state(st)
    return repo


def fetch_hits(repo: str, branch: str = "main") -> list[dict]:
    """data/hits.jsonl of the watcher repo (public: raw URL; private: the API with GITHUB_TOKEN)."""
    if not repo:
        return []
    headers, token = {"User-Agent": "resume-engine"}, os.environ.get("WATCHER_TOKEN") or os.environ.get("GITHUB_TOKEN")
    urls = [f"https://raw.githubusercontent.com/{repo}/{branch}/data/hits.jsonl"]
    if token:
        urls.append(f"https://api.github.com/repos/{repo}/contents/data/hits.jsonl?ref={branch}")
    for url in urls:
        try:
            h = dict(headers)
            if "api.github.com" in url and token:
                h.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw+json"})
            r = requests.get(url, headers=h, timeout=30)
            if r.status_code == 200 and r.text.strip():
                out = []
                for line in r.text.splitlines():
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
                return out
        except requests.RequestException:
            continue
    return []


LATE_APPLY_DAYS = 14   # same rule as the watcher: a strong match seen late still gets a resume while fresh


def wants_resume(d: dict, job: dict, found: float, floor: int) -> bool:
    if int(d.get("priority") or 3) <= floor:
        return True
    if d.get("late") and int(d.get("priority_fresh") or 3) <= floor:
        posted = job.get("posted")
        return bool(posted) and found - posted <= LATE_APPLY_DAYS * 86400
    return False


AUTO_ATS = ("greenhouse", "lever", "ashby")   # systems the apply step can submit to itself


def pending(hits: list[dict], known: set[str], floor: int, hours: float, limit: int) -> list[dict]:
    """Jobs that still need a resume: P1 before P2, then systems the apply step can submit to itself,
    then the newest posting. The limit cuts the tail, never the strongest matches."""
    cutoff, seen, out = time.time() - hours * 3600, set(), []
    for h in reversed(hits):
        job, d = h.get("job") or {}, h.get("decision") or {}
        key = job.get("key") or job.get("url")
        found = h.get("found") or 0
        if not key or key in known or key in seen or found < cutoff:
            continue
        if not wants_resume(d, job, found, floor):
            continue
        seen.add(key)
        out.append({**{k: job.get(k) for k in ("key", "ats", "board", "company", "title", "location", "country",
                                               "url", "posted")},
                    **{k: d.get(k) for k in ("family", "level", "priority", "priority_fresh", "late", "tier",
                                             "geo", "score")}})
    out.sort(key=lambda j: (int(j.get("priority_fresh") or j.get("priority") or 3), 0 if (j.get("ats") or "") in AUTO_ATS else 1,
                            -(j.get("posted") or 0)))
    return out[:limit]


def known_keys() -> set[str]:
    keys = set()
    q = ROOT / "apply" / "queue.json"
    if q.exists():
        keys |= {r.get("key") for r in json.loads(q.read_text()) if r.get("key")}
    led = ROOT / "apply" / "log.jsonl"
    if led.exists():
        for line in led.read_text().splitlines():
            try:
                keys.add(json.loads(line).get("key"))
            except json.JSONDecodeError:
                pass
    return {k for k in keys if k}


def prune(keep_days: int = 90):
    """Delete out/ files that belong to no queue row. (The queue caps itself, so this is what keeps the
    repo small; file times are useless here because every Actions checkout rewrites them.)"""
    q = ROOT / "apply" / "queue.json"
    rows = json.loads(q.read_text()) if q.exists() else []
    if not rows:
        print("[prune] empty queue: nothing removed", file=sys.stderr, flush=True)
        return
    live = {Path(r.get("resume") or "").name.split(".")[0] for r in rows}
    gone = 0
    for f in (ROOT / "out").glob("*"):
        if f.name.split(".")[0] not in live and f.suffix in (".pdf", ".tex", ".json", ".txt") and not f.name.startswith("."):
            f.unlink()
            gone += 1
    print(f"[prune] removed {gone} file(s) from out/ that no queue row refers to", file=sys.stderr, flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prune", action="store_true")
    ap.add_argument("--hours", type=float, default=float(os.environ.get("INBOX_HOURS", "48")))
    ap.add_argument("--limit", type=int, default=int(os.environ.get("INBOX_LIMIT", "16")))
    args = ap.parse_args(argv)
    payload = json.loads(os.environ.get("CLIENT_PAYLOAD") or "{}") if os.environ.get("CLIENT_PAYLOAD", "null") != "null" else {}
    jobs = list((payload or {}).get("jobs") or [])
    repo = watcher_repo(payload)
    floor = int(os.environ.get("TAILOR_MIN_PRIORITY", "2"))
    known = known_keys()
    have = {j.get("key") for j in jobs}
    hits = fetch_hits(repo) if repo else []
    extra = [j for j in pending(hits, known | have, floor, args.hours, args.limit) if j.get("key") not in have]
    jobs = [j for j in jobs if j.get("key") not in known] + extra
    print(f"[inbox] watcher={repo or '-'} payload={len(payload.get('jobs') or [])} hits_read={len(hits)} "
          f"catch_up={len(extra)} to_build={len(jobs)}", file=sys.stderr, flush=True)
    if args.prune:
        prune()
    print(json.dumps(jobs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
