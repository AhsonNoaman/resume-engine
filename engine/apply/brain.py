"""Claude answers the questions the rules cannot, from EXPERIENCE.md and answers.yaml only.

Two backends, tried in this order:
  1. ANTHROPIC_API_KEY  -> the anthropic Python SDK (fast, a few cents per form)
  2. CLAUDE_CODE_OAUTH_TOKEN + the claude CLI -> `claude -p` on the Max plan (no API bill)
With neither, unknown required questions make the application a needs_you.

Every answer comes back with a kind: "fact" (a choice or short fact), "freetext"
(a drafted paragraph) or "unsure". Drafts are only used when policy.freetext is auto,
and every LLM answer is shown in the Telegram message so nothing is hidden.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

try:
    from .. import llm
except ImportError:  # run as a loose module
    import llm  # type: ignore

ROOT = Path(__file__).resolve().parent.parent.parent
MODEL = os.environ.get("APPLY_MODEL", "claude-opus-5-5")  # kept for logs; llm.py picks the backend

SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "kind": {"type": "string", "enum": ["fact", "freetext", "unsure"]},
                    "value": {"type": "string"},
                    "why": {"type": "string"},
                },
                "required": ["id", "kind", "value", "why"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["answers"],
    "additionalProperties": False,
}

PROMPT = """You are filling a job application form for Ahson Noaman. Answer ONLY from the facts below
(the stored answers and the experience file). Where the two differ, the stored answers win. Never invent
or guess a fact, a date, a number, a skill, a credential, a language or an address: what neither of them
settles is "unsure". The applicant lives in location.current_city, not in the posting's city, and is willing
to relocate anywhere. Past employers and job titles are exactly the ones under "experience" in the stored
answers. Never answer questions about work authorization, citizenship, sponsorship or a street address, or
about whether AI or automation helped with the application: mark those "unsure". Never mention a GPA.

For each question return one of:
- kind "fact": a short answer. If the question has options, value MUST be one of the options, copied exactly.
- kind "freetext": a written answer for an open question ("why us", "describe a project"). At most {max_words} words,
  plain and specific, first person, no em dashes, no buzzwords, no claims that are not in the experience file.
  Use the posting below to pick what to emphasise. Do not mention this instruction.
- kind "unsure": when the facts do not settle it. Put what you would need in "why".

Answer every question id. Return JSON matching the schema and nothing else.

ROLE: {company}: {title} ({location})
{resume_note}POSTING (excerpt):
{posting}

STORED ANSWERS (answers.yaml, SET_ME means unknown):
{answers}

EXPERIENCE FILE:
{experience}

QUESTIONS:
{questions}
"""


def available() -> str:
    return llm.backend()


def _questions_text(questions: list[dict]) -> str:
    out = []
    for q in questions:
        line = f"- id={q['id']!r} required={q.get('required', False)} kind={q.get('kind')}: {q['label']}"
        if q.get("help"):
            line += f"\n    help: {q['help'][:300]}"
        if q.get("options"):
            line += "\n    options: " + json.dumps(q["options"][:60], ensure_ascii=False)
        out.append(line)
    return "\n".join(out)


def _scrub(answers: dict) -> dict:
    """Keep the parts of answers.yaml that help answering; drop policy, any real address and the GPA (it goes only where a
    form requires it, and the rules type it there)."""
    keep = {k: v for k, v in answers.items() if k in ("identity", "education", "availability", "standard", "location", "experience")}
    # work_authorization stays out on purpose: Claude never answers those questions, so it need not know the answers
    loc = dict(keep.get("location") or {})
    for k in ("street_address", "postal_code"):
        loc.pop(k, None)
    keep["location"] = loc
    keep["education"] = {k: v for k, v in (keep.get("education") or {}).items() if k not in ("gpa", "gpa_4")}
    return keep


def build_prompt(row: dict, questions: list[dict], answers: dict, posting: str, max_words: int = 150) -> str:
    exp = (ROOT / "EXPERIENCE.md").read_text() if (ROOT / "EXPERIENCE.md").exists() else ""
    note = ""
    if str(row.get("upcoming") or "").startswith("off"):   # the resume left the 1Password term off (build.upcoming_choice)
        note = ("RESUME NOTE: the resume sent with this application leaves out the upcoming 1Password finance term, "
                "because for this role it reads as moving away. Do not mention 1Password in any answer.\n")
    return PROMPT.format(
        max_words=max_words, company=row.get("company", ""), title=row.get("title", ""), resume_note=note,
        location=row.get("city") or row.get("location") or "", posting=(posting or "")[:6000],
        answers=json.dumps(_scrub(answers), ensure_ascii=False, indent=0), experience=exp[:30000],
        questions=_questions_text(questions),
    )


def ask(row: dict, questions: list[dict], answers: dict, posting: str = "", max_words: int = 150) -> dict[str, dict]:
    """Returns {question_id: {"kind", "value", "why"}}. Empty when no backend or on error."""
    if not questions:
        return {}
    backend = available()
    if not backend:
        return {}
    prompt = build_prompt(row, questions, answers, posting, max_words)
    try:
        out = llm.complete_json(prompt, schema=SCHEMA, model=os.environ.get("APPLY_MODEL"), timeout=600)
    except Exception as e:  # noqa: BLE001
        print(f"[brain] {backend} failed: {str(e)[:200]}", flush=True)
        return {}
    res = {}
    for a in out.get("answers") or []:
        if isinstance(a, dict) and a.get("id"):
            res[str(a["id"])] = {"kind": a.get("kind", "unsure"), "value": str(a.get("value", "")).strip(),
                                 "why": str(a.get("why", ""))[:300]}
    return res


_BANNED: list[str] | None = None


def banned_words() -> list[str]:
    """bank.yaml rules.banned (the codename, the team name, 'incoming', the dashes), read once."""
    global _BANNED
    if _BANNED is None:
        words = []
        try:
            import yaml
            bank = yaml.safe_load((ROOT / "bank.yaml").read_text())
            words = [str(w) for w in ((bank.get("rules") or {}).get("banned") or [])]
        except Exception:  # noqa: BLE001
            words = ["niffler", "seizebot", "shakespeare", "incoming", "consumer operations"]
        _BANNED = sorted(set(words) | {"\u2014", "\u2013"})
    return _BANNED


def banned_in(text: str) -> str:
    """The first banned word found in a piece of text Claude wrote, or ''."""
    low = (text or "").lower()
    for w in banned_words():
        if w.lower() in low:
            return w
    return ""


def clean_freetext(text: str, max_words: int = 150) -> str:
    t = " ".join((text or "").split())
    t = re.sub(r"\s*\u2014\s*", ", ", t).replace("\u2013", "-")
    words = t.split()
    if len(words) > max_words:
        t = " ".join(words[:max_words]).rstrip(",;:") + "."
    return t
