#!/usr/bin/env python3
"""Tailor a resume for each new posting and send it to your phone.

    JOBS_JSON='[{...}]' python engine/tailor.py            (what the workflow does)
    python engine/tailor.py --url https://job-boards.greenhouse.io/figureai/jobs/123 \
        --company Figure --title "Commercial Operations Intern" --location "San Jose, CA" --family strategy_ops

For each job: read the posting, choose and order bullets from bank.yaml, let
Claude sharpen the wording when it is available (it may only use facts in the
bank, and every line is checked), build the PDF, check it, and queue it in
apply/queue.json. Without Claude the rule-based selection is used as is.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402
import llm  # noqa: E402

ROOT = B.ROOT
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/130.0 Safari/537.36"}
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


# ------------------------------------------------------------ the posting
def fetch_jd(job: dict) -> str:
    """Plain text of the posting. Empty when the page cannot be read."""
    url, raw = job.get("url") or "", ""
    try:
        m = re.search(r"greenhouse\.io/([^/?#]+)/jobs/(\d+)", url)
        board, jid = (m.group(1), m.group(2)) if m else (None, None)
        if not m and job.get("board") and (job.get("ats") == "greenhouse" or str(job.get("key", "")).startswith("gh:")):
            g = re.search(r"gh_jid=(\d+)", url)
            board, jid = job["board"], g.group(1) if g else str(job.get("key", ""))[3:]
        if board and jid:
            r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}", headers=UA, timeout=25)
            if r.status_code == 200:
                raw = html.unescape(r.json().get("content") or "")
        m = re.search(r"lever\.co/([^/?#]+)/(" + UUID + ")", url.lower())
        if not raw and m:
            r = requests.get(f"https://api.lever.co/v0/postings/{m.group(1)}/{m.group(2)}", headers=UA, timeout=25)
            if r.status_code == 200:
                d = r.json()
                raw = "\n".join([d.get("descriptionPlain") or ""] + [
                    f"{x.get('text', '')}: {x.get('content', '')}" for x in (d.get("lists") or [])
                ] + [d.get("additionalPlain") or ""])
        m = re.search(r"ashbyhq\.com/([^/?#]+)/(" + UUID + ")", url)
        if not raw and m:
            r = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}", headers=UA, timeout=40)
            if r.status_code == 200:
                for j in r.json().get("jobs", []):
                    if j.get("id") == m.group(2):
                        raw = j.get("descriptionPlain") or ""
        m = re.search(r"https?://([^/]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[a-z]{2}/)?([^/?#]+)(/job/.+?)(?:/apply)?(?:[?#]|$)", url, re.I)
        if not raw and m:
            tenant, wd, site, path = m.groups()
            r = requests.get(f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{path}",
                             headers={**UA, "Accept": "application/json"}, timeout=25)
            if r.status_code == 200:
                info = (r.json() or {}).get("jobPostingInfo") or {}
                raw = "\n".join(x for x in (info.get("title"), info.get("location"), info.get("jobDescription")) if x)
        m = re.search(r"smartrecruiters\.com/([^/?#]+)/(\d{9,})", url, re.I)
        if not raw and m:
            r = requests.get(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{m.group(2)}",
                             headers=UA, timeout=25)
            if r.status_code == 200:
                ad = ((r.json() or {}).get("jobAd") or {}).get("sections") or {}
                raw = "\n".join(f"{(v or {}).get('title', '')}\n{(v or {}).get('text', '')}" for v in ad.values() if isinstance(v, dict))
        if not raw and url:
            r = requests.get(url, headers={**UA, "Accept": "text/html"}, timeout=25)
            if r.status_code == 200:
                raw = r.text
    except Exception:  # noqa: BLE001
        return ""
    t = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    t = re.sub(r"(?i)<(br|/p|/li|/h\d|/div)[^>]*>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()[:12000]


def eligibility_notes(jd: str, graduation: str) -> list[str]:
    """Things in the posting worth a human look before applying."""
    notes, low = [], jd.lower()
    for pat, msg in (
        (r"\bmba\b|master'?s (degree|student|candidate)|\bph\.?d\b", "posting mentions a graduate degree"),
        (r"u\.?s\.? (citizen|person)|security clearance|itar|export control", "posting mentions citizenship, clearance or export control"),
        (r"sponsor", "posting mentions sponsorship: check the work authorization answer"),
        (r"(graduat\w+|degree)[^.\n]{0,60}(20\d\d)", None),
    ):
        m = re.search(pat, low)
        if m and msg:
            notes.append(msg)
        elif m:
            years = set(re.findall(r"20\d\d", low[max(0, m.start() - 40): m.end() + 80]))
            if years and graduation[-4:] not in years:
                notes.append(f"posting names graduation years {sorted(years)}; this resume says {graduation}")
    return notes


# ---------------------------------------------------- Claude (optional step)
def ai_available() -> bool:
    return llm.available()


def ai_refine(bank: dict, plan: dict, job: dict, jd: str) -> dict:
    """Ask Claude to order the bullets and sharpen wording. Every change is
    checked against bank.yaml; anything that fails keeps the original wording."""
    roles = {r["id"]: r for r in bank["roles"]}
    payload = {
        "job": {k: job.get(k) for k in ("company", "title", "location")},
        "job_description": jd[:7000],
        "rules": bank["rules"]["writing"],
        "roles": {rid: {"company": roles[rid]["company"], "title": roles[rid]["title"], "facts": roles[rid].get("facts", []),
                        "bullets": [{"id": b["id"], "text": b["text"]} for b in bl]}
                  for rid, bl in plan["roles"].items() if rid in ("gemini", "uber", "books", "hottakes", "arenax")},
        "current_order": {rid: [b["id"] for b in bl] for rid, bl in plan["roles"].items()},
        "skills_lines": list(bank["skills"]), "current_skills": plan["skills"],
    }
    prompt = (ROOT / "prompts" / "tailor.md").read_text() + "\n\nINPUT\n" + json.dumps(payload, ensure_ascii=False)
    try:
        out = llm.complete_json(prompt, model=os.environ.get("TAILOR_MODEL"), timeout=900)
    except Exception as e:  # noqa: BLE001
        print(f"[ai] skipped: {str(e)[:200]}", flush=True)
        return plan
    used, rejected = 0, []
    for rid, ids in (out.get("order") or {}).items():
        if rid in plan["roles"] and isinstance(ids, list):
            by_id = {b["id"]: b for b in plan["roles"][rid]}
            first = [by_id[i] for i in ids if i in by_id]
            plan["roles"][rid] = first + [b for b in plan["roles"][rid] if b not in first]
    # only the bullets Claude was shown may change, and never an upcoming role (its bank entry says upcoming: true)
    sent = {b["id"] for r in payload["roles"].values() for b in r["bullets"]}
    role_of = {b["id"]: rid for rid, bl in plan["roles"].items() for b in bl}
    by_id = {b["id"]: b for rid, bl in plan["roles"].items() for b in bl if b["id"] in sent and not roles[rid].get("upcoming")}
    discreet_numbers = {n.lower() for n in bank["rules"].get("discreet_numbers", [])}
    plan.setdefault("rewritten", [])
    for bid, text in (out.get("rewrites") or {}).items():
        if bid not in by_id or not isinstance(text, str):
            continue
        text = " ".join(text.split())
        role = roles[role_of[bid]]   # a rewrite may only use this role's own facts and bullets
        allowed = B.numbers(json.dumps({k: v for k, v in role.items() if k != "id"}, ensure_ascii=False))
        if plan.get("discreet"):
            allowed -= discreet_numbers
        problems = B.fact_check(text, bank, allowed=allowed)
        if not (40 <= len(text) <= 225):
            problems.append("length")
        if re.search(r"\b(I|[Mm]y|[Mm]e|[Ww]e|[Oo]ur)\b", text):
            problems.append("first person")
        if problems:
            rejected.append((bid, problems[:2]))
        else:
            by_id[bid]["text"], by_id[bid]["short"], used = text, None, used + 1   # the short form is the old wording
            plan["rewritten"].append(bid)
    skills = [s for s in (out.get("skills") or []) if s in bank["skills"]]
    if len(skills) >= 3:
        plan["skills"] = skills[:4]
    plan["angle"] = " ".join(str(out.get("angle", "")).split())[:240]
    print(f"[ai] rewrites used {used}, rejected {len(rejected)} {rejected[:3]}", flush=True)
    return plan


# ------------------------------------------------------------------ output
def notify(report: dict, job: dict, notes: list[str]):
    cap = (f"<b>{html.escape(job.get('company', ''))}</b>: {html.escape(job.get('title', ''))}\n"
           f"Resume ready. {report['city']}, grad {report['graduation']}, checks "
           f"{'passed' if report['ok'] else 'FAILED'}.\n")
    if str(report.get("upcoming", "")).startswith("off"):
        cap += "1Password left " + html.escape(report["upcoming"]) + "\n"
    if notes:
        cap += "Look first: " + html.escape("; ".join(notes)) + "\n"
    if job.get("url"):
        cap += f"<a href=\"{html.escape(job['url'], quote=True)}\">Apply here</a>"
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat:
        try:
            with open(report["pdf"], "rb") as fh:
                requests.post(f"https://api.telegram.org/bot{token}/sendDocument",
                              data={"chat_id": chat, "caption": cap[:1000], "parse_mode": "HTML"},
                              files={"document": (Path(report["pdf"]).name, fh, "application/pdf")}, timeout=60)
        except requests.RequestException as e:
            print(f"[notify] telegram failed: {type(e).__name__}", flush=True)
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if topic:
        # ntfy topics are open to anyone who knows the name, so only a link is sent, never the PDF
        repo, server = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        link = f"{server}/{repo}/blob/main/out/{Path(report['pdf']).name}" if repo else job.get("url", "")
        try:
            requests.post((os.environ.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/"), timeout=20, json={
                "topic": topic, "title": f"Resume ready: {job.get('company', '')}"[:120],
                "message": f"{job.get('title', '')}\n{report['city']}, grad {report['graduation']}"
                           + (f"\nLook first: {'; '.join(notes)}" if notes else ""),
                "tags": ["page_facing_up"], "click": link,
                "actions": [{"action": "view", "label": "Resume", "url": link}]
                + ([{"action": "view", "label": "Apply", "url": job["url"]}] if job.get("url") else [])})
        except requests.RequestException as e:
            print(f"[notify] ntfy failed: {type(e).__name__}", flush=True)


QUEUE_KEEP = int(os.environ.get("QUEUE_KEEP", "300"))      # rows kept in apply/queue.json
# The only rows the cap may drop: nothing is left to do on them. Every other row stays, whatever its status: one
# waiting for your tap, one that failed, one filled but not sent (the cap once dropped an RBC row awaiting a tap).
DONE_STATUSES = {"submitted", "closed", "duplicate", "skipped", "capped"}


def apply_url(job: dict) -> str:
    """The URL of the application form itself, when the ATS has a known one."""
    url = job.get("url") or ""
    m = re.search(r"(https?://jobs\.lever\.co/[^/?#]+/" + UUID + ")", url, re.I)
    if m:
        return m.group(1) + "/apply"
    m = re.search(r"(https?://jobs\.ashbyhq\.com/[^/?#]+/" + UUID + ")", url, re.I)
    if m:
        return m.group(1) + "/application"
    return url


HOLD_NOTE = ("resume made on request; not applied. To let the engine apply: "
             "python -m engine.apply.ledger mark {key} ready")


def record(report: dict, job: dict, notes: list[str], jd: str = "", hold: bool = False) -> dict:
    """Add the build to apply/queue.json (one row per posting) and refresh apply/QUEUE.md.

    The row carries everything the apply step needs so that it never has to
    look the posting up again: the posting text goes next to the PDF as
    out/<name>.jd.txt, the row keeps a short excerpt. hold=True (tailor.py --hold) queues it as needs_you:
    the PDF is kept and nothing is applied until the row is marked ready.
    """
    q = ROOT / "apply" / "queue.json"
    rows = json.loads(q.read_text()) if q.exists() else []
    key = job.get("key") or job.get("url") or f"{job.get('company')}|{job.get('title')}"
    old = next((r for r in rows if r.get("key") == key), None)
    rows = [r for r in rows if r.get("key") != key]
    pdf = Path(report["pdf"])
    if jd:
        (pdf.parent / (pdf.stem + ".jd.txt")).write_text(jd)
    row = {"key": key, "status": "ready" if report["ok"] else "check",
           "company": job.get("company"), "title": job.get("title"), "location": job.get("location"),
           "url": job.get("url"), "apply_url": apply_url(job), "ats": job.get("ats"), "board": job.get("board"),
           "country": job.get("country"), "tier": job.get("tier"), "geo": job.get("geo"),
           "family": report.get("family") or job.get("family"), "level": job.get("level"),
           "priority": job.get("priority"), "score": job.get("score"), "posted": job.get("posted"),
           "resume": f"out/{pdf.name}", "city": report["city"], "graduation": report["graduation"],
           "upcoming": report.get("upcoming", ""), "notes": notes, "jd": (jd or "")[:1500],
           "built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M")}
    if hold:
        row["status"], row["note"] = "needs_you", HOLD_NOTE.format(key=key)
    if old and old.get("status") in DONE_STATUSES:
        row["status"], row["note"] = old["status"], old.get("note", "")   # a rebuild never reopens a finished row
    rows.append(row)
    if len(rows) > QUEUE_KEEP:            # cap: drop the oldest finished rows first
        finished = [r for r in rows if r.get("status") in DONE_STATUSES]
        drop = {id(r) for r in finished[: len(rows) - QUEUE_KEEP]}
        rows = [r for r in rows if id(r) not in drop]
    q.write_text(json.dumps(rows, indent=1, ensure_ascii=False))   # as ledger.write_queue writes it: no churn between the two
    rows_md = ["# Resumes built", "", "| Built (UTC) | Status | Company | Role | City | Grad | Resume | Posting |",
               "|---|---|---|---|---|---|---|---|"]
    for r in reversed(rows[-150:]):
        rows_md.append(f"| {r['built']} | {r.get('status', '')} | {r['company']} | {r['title']} | {r['city']} | "
                       f"{r['graduation']} | [pdf](../{r['resume']}) | [link]({r['url']}) |")
    (ROOT / "apply" / "QUEUE.md").write_text("\n".join(rows_md) + "\n")
    return row


def run(job: dict, use_ai: bool = True, hold: bool = False) -> dict:
    bank = B.load_bank()
    jd = job.get("jd") or fetch_jd(job)
    family = job.get("family") or "strategy_ops"
    if re.search(r"\bdeploy(ment|ed)\s+strateg|\bforward[- ]deployed\b(?!.*\bengineer)", job.get("title") or "", re.I):
        family = "deployment"   # deployment strategist roles get their own preset (bank.yaml presets.deployment)
    plan = B.select(bank, family, jd, job.get("company", ""), job.get("title", ""))
    if use_ai and ai_available() and jd:
        plan = ai_refine(bank, plan, job, jd)
    job = {**job, "city": job.get("city") or B.header_city(bank, job.get("location", ""), job.get("title", ""))}
    report = B.build(job, jd, ROOT / "out", bank=bank, plan=plan)
    notes = eligibility_notes(jd, report["graduation"]) if jd else ["could not read the posting; built from the title only"]
    report.pop("text", None)
    record(report, job, notes, jd, hold=hold or bool(job.get("hold")))
    notify(report, job, notes)
    print(json.dumps({k: report[k] for k in ("company", "title", "city", "graduation", "fill", "ok", "ats_problems",
                                             "fact_problems", "angle", "upcoming")} | {"notes": notes}), flush=True)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ("url", "company", "title", "location", "family", "graduation", "city", "ats", "board", "country"):
        ap.add_argument(f"--{a}")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--hold", action="store_true", help="queue it as needs_you: build the resume, never apply until marked ready")
    args = ap.parse_args(argv)
    jobs = json.loads(os.environ.get("JOBS_JSON") or "[]")
    if args.company or args.url:
        jobs.append({k: v for k, v in vars(args).items() if v and k not in ("no_ai", "hold")})
    if not jobs:
        ap.error("no jobs: set JOBS_JSON or pass --company and --title")
    failed = 0
    for job in jobs:
        try:
            failed += 0 if run(job, use_ai=not args.no_ai, hold=args.hold)["ok"] else 1
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[error] {job.get('company')}: {str(e)[:300]}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
