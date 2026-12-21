"""A short cover letter for a form that requires one (Aircapture: "Attach: Cover Letter is required").

Every fact in it comes from bank.yaml, the one experience file: the school and degree, and the bullets the resume for
this job already uses (out/<resume>.json lists their ids), word for word. The sentences around them are fixed. Nothing
is invented and nothing is rewritten, so the letter says no more than the resume it goes with.

The letter is written to the system's temp folder, never into the repository (it is not committed), and carries no
phone number or e-mail address: those are on the resume. A PDF when pdflatex is there (the cloud runner), else a .txt
(Greenhouse, Lever and Ashby all take .txt).

    python -m engine.apply.cover out/<resume>.pdf "Company" "Title"     # print the letter's text
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MAX_POINTS = 3


def _bank() -> dict:
    return yaml.safe_load((ROOT / "bank.yaml").read_text())


def _chosen(resume: str) -> dict:
    """{role id: [bullet ids]} the resume for this job used, in its order."""
    p = ROOT / "out" / (Path(resume or "").stem + ".json")
    try:
        return json.loads(p.read_text()).get("bullets") or {}
    except Exception:  # noqa: BLE001
        return {}


def points(bank: dict, resume: str) -> list[tuple[str, str, str]]:
    """(company, title, bullet text) for up to three bullets: the resume's own picks, one per role first, never a role
    that has not started yet."""
    roles = {r["id"]: r for r in bank.get("roles", [])}
    chosen = _chosen(resume)
    if not chosen:   # no build report: the top-weighted bullet of each past role
        chosen = {rid: [max(r.get("bullets") or [{}], key=lambda b: b.get("w", 0)).get("id")]
                  for rid, r in roles.items() if not r.get("upcoming") and r.get("section") == "experience"}
    picks: list[tuple[str, str, str]] = []
    order = sorted(chosen.items(), key=lambda kv: (roles.get(kv[0], {}).get("section") != "experience"))   # work first
    for depth in range(3):
        for rid, ids in order:
            r = roles.get(rid)
            if not r or r.get("upcoming") or depth >= len(ids or []):
                continue
            b = next((b for b in r.get("bullets") or [] if b.get("id") == ids[depth]), None)
            if b and b.get("text") and len(picks) < MAX_POINTS:
                picks.append((r.get("company", ""), r.get("title", ""), b["text"].strip()))
    return picks


def degree(bank: dict, company: str) -> str:
    d = bank.get("rules", {}).get("degree", {})
    text = d.get("default", "")
    if any(re.sub(r"\W", "", n.lower()) == re.sub(r"\W", "", (company or "").lower()) for n in d.get("no_minor", [])):
        text = text.split(",")[0]
    return text


def letter(row: dict, bank: dict | None = None, today: dt.date | None = None) -> str:
    bank = bank or _bank()
    company, title = (row.get("company") or "").strip(), (row.get("title") or "").strip()
    edu = bank.get("education", {})
    name = bank.get("person", {}).get("name", "")
    grad = row.get("graduation") or bank.get("rules", {}).get("graduation", {}).get("default", "")
    lines = [
        name,
        " | ".join(x for x in (row.get("city"), bank.get("person", {}).get("linkedin"), bank.get("person", {}).get("site")) if x),
        (today or dt.date.today()).strftime("%B %-d, %Y"),
        "",
        f"Dear {company} hiring team,",
        "",
        f"I am applying for the {title} role. I am studying for a {degree(bank, company)} at {edu.get('school', '')}"
        + (f", graduating in {grad}." if grad else "."),
        "",
        "A few things from my recent work that fit this role:",
        "",
    ]
    for co, ti, text in points(bank, row.get("resume", "")):
        lines.append(f"- At {co}, as {ti}: {text}")
    lines += ["", "My resume has the rest. Thank you for considering my application.", "", name]
    return "\n".join(lines).strip() + "\n"


def write(row: dict, bank: dict | None = None) -> str:
    """The letter as a file in a fresh temp folder; its path."""
    text = letter(row, bank)
    stem = re.sub(r"[^A-Za-z0-9]+", "_", f"{(bank or {}).get('person', {}).get('name', 'Ahson Noaman')} Cover Letter {row.get('company', '')}").strip("_")
    d = Path(tempfile.mkdtemp(prefix="cover-"))
    if shutil.which("pdflatex"):
        from engine.build import tex   # the resume's own escaping
        paras = [tex(x) if x else "" for x in text.splitlines()]
        body = "\n".join((p + r"\\") if p else r"\medskip" for p in paras)
        src = (r"\documentclass[11pt]{article}\usepackage[margin=1in]{geometry}\usepackage[T1]{fontenc}"
               r"\setlength{\parindent}{0pt}\pagestyle{empty}\begin{document}" + "\n" + body + "\n" + r"\end{document}")
        (d / f"{stem}.tex").write_text(src)
        try:
            subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", f"{stem}.tex"], cwd=d,
                           capture_output=True, timeout=60, check=True)
            if (d / f"{stem}.pdf").exists():
                return str(d / f"{stem}.pdf")
        except Exception:  # noqa: BLE001  (fall back to text)
            pass
    (d / f"{stem}.txt").write_text(text)
    return str(d / f"{stem}.txt")


COVER_RX = re.compile(r"cover\s*letter|motivation letter|letter of (interest|motivation)", re.I)


def wanted(f) -> bool:
    """A required upload for a cover letter. Optional ones stay empty, as before."""
    return f.kind == "file" and f.required and bool(COVER_RX.search(f"{f.label} {f.id}"))


if __name__ == "__main__":
    r = {"resume": sys.argv[1] if len(sys.argv) > 1 else "", "company": sys.argv[2] if len(sys.argv) > 2 else "Acme",
         "title": sys.argv[3] if len(sys.argv) > 3 else "Intern"}
    print(letter(r))
