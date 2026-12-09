"""The adapter interface. Each ATS adapter turns a live application form into
a list of Field objects, fills them, uploads the resume and submits.

Adapters never decide WHAT to answer: engine/apply/answers.py does, from
apply/answers.yaml. Adapters only know WHERE things are on the page.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Field:
    id: str                       # stable id for logs ("first_name", "question_123")
    label: str                    # the question as the applicant reads it
    kind: str                     # text | email | tel | textarea | select | combobox | radio | checkbox | file | date | number | multiselect
    required: bool = False
    options: list[str] = field(default_factory=list)   # choices for select/combobox/radio/checkbox groups
    section: str = "main"         # main | eeo | demographic
    locator: Any = None           # Playwright Locator of the input (or the group container)
    help: str = ""                # help text under the question, when any
    raw: dict = field(default_factory=dict)

    def summary(self) -> dict:
        return {"id": self.id, "label": self.label, "kind": self.kind, "required": self.required,
                "options": self.options[:40], "section": self.section}


@dataclass
class OpenResult:
    ok: bool
    reason: str = ""              # "closed" | "not_found" | "no_form" | "blocked" | ""
    title: str = ""               # job title as shown on the page


@dataclass
class SubmitResult:
    ok: bool
    message: str = ""


class Adapter:
    """Subclass per ATS. All page interactions use Playwright's sync API."""
    name = "base"

    @staticmethod
    def matches(url: str, ats: str) -> bool:
        raise NotImplementedError

    def apply_url(self, row: dict) -> str:
        """The URL of the form itself (not the job description page)."""
        return row.get("apply_url") or row.get("url") or ""

    def open(self, page, row: dict) -> OpenResult:
        raise NotImplementedError

    def fields(self, page) -> list[Field]:
        raise NotImplementedError

    def fill(self, page, f: Field, value) -> None:
        """value is a str for text-like fields, a str option label for select/radio/combobox,
        a list[str] for multiselect/checkbox groups, True/False for a single checkbox."""
        raise NotImplementedError

    def upload_resume(self, page, path: str) -> None:
        raise NotImplementedError

    def captcha_present(self, page) -> bool:
        return False

    def validation_errors(self, page) -> list[str]:
        """Error messages the form shows after a submit attempt (empty when none)."""
        return []

    def submit(self, page, dry_run: bool = False) -> SubmitResult:
        raise NotImplementedError
