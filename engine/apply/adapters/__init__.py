"""One adapter per applicant-tracking system. pick() chooses by URL and ats."""
from __future__ import annotations

import os
import re

from . import ashby, greenhouse, lever

ADAPTERS = [greenhouse.Greenhouse, lever.Lever, ashby.Ashby]
try:  # the generic adapter never matches by itself; the runner opts in via policy.unknown_forms
    from . import generic
    ADAPTERS.append(generic.Generic)
except ImportError:  # pragma: no cover
    generic = None


def fallback():
    """The generic adapter for systems nobody wrote one for, or None when it is not available."""
    return generic.Generic() if generic is not None else None


def pick(row: dict):
    """Return an adapter instance for this queue row, or None when no adapter
    knows the system (Workday, SmartRecruiters, custom career sites)."""
    url, ats = (row.get("apply_url") or row.get("url") or "").lower(), (row.get("ats") or "").lower()
    forced = os.environ.get("APPLY_FORCE_ADAPTER", "").lower()   # tests against local fixture files
    if forced:
        for cls in ADAPTERS:
            if cls.name == forced:
                return cls()
    for cls in ADAPTERS:
        if cls.matches(url, ats):
            return cls()
    return None


def system_name(row: dict) -> str:
    url = (row.get("apply_url") or row.get("url") or "").lower()
    for name, pat in (("greenhouse", r"greenhouse\.io|gh_jid="), ("lever", r"lever\.co"), ("ashby", r"ashbyhq\.com"),
                      ("workday", r"myworkday(jobs|site)\.com"), ("smartrecruiters", r"smartrecruiters\.com"),
                      ("workable", r"workable\.com"), ("icims", r"icims\.com"), ("bamboohr", r"bamboohr\.com"),
                      ("rippling", r"rippling\.com"), ("jazzhr", r"applytojob\.com"), ("jobvite", r"jobvite\.com"),
                      ("taleo", r"taleo\.net"), ("successfactors", r"successfactors\.com"), ("breezy", r"breezy\.hr"),
                      ("recruitee", r"recruitee\.com"), ("teamtailor", r"teamtailor\.com"), ("personio", r"personio\."),
                      ("adp", r"adp\.com"), ("ultipro", r"ultipro\.com|ukg\.com"), ("paylocity", r"paylocity\.com"),
                      ("dover", r"dover\.com"), ("wellfound", r"wellfound\.com"), ("pinpoint", r"pinpointhq\.com")):
        if re.search(pat, url):
            return name
    ats = (row.get("ats") or "").lower()
    return ats if ats and ats not in ("simplify", "unknown", "other", "") else "the company's own site"


def step_adapter(row: dict):
    """A multi-step adapter for your Mac (Workday), or None. Never in ADAPTERS: the cloud never opens these sites,
    and pick() keeps answering None for them, so everything the cloud does stays as it was."""
    from .workday import Workday
    url, ats = (row.get("apply_url") or row.get("url") or "").lower(), (row.get("ats") or "").lower()
    return Workday() if Workday.matches(url, ats) else None
