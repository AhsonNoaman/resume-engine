"""Workday (myworkdayjobs.com / myworkdaysite.com), for your Mac only.

Workday blocks GitHub's servers, so the cloud never opens it (engine/apply/run.py hands those rows over as before).
On your Mac, in your own Chrome with its own profile, engine/apply/steps.py walks the application one step at a
time with this adapter: sign in (or create the account after your tap), fill each step, upload the resume, and stop
at the review page. Nothing is submitted and no terms box is ticked without your tap on a Telegram card
(engine/apply/tap.py).

Workday pages are built from `data-automation-id` attributes that are the same on every company's site, so this
adapter keys on those: each question sits in a `formField-*` block; dropdowns are buttons that open a listbox;
"prompt" pickers are search boxes that list `promptOption` items; dates are month and year boxes; the step's main
button is `bottom-navigation-next-button` ("Save and Continue", "Next", and "Submit" on the review page).

Built against a copy of Workday's form (tests/fixtures/workday/apply.html). Tenants differ; a question this adapter
cannot read stops the row with the question named, and nothing is pressed.
"""
from __future__ import annotations

import re
import time

from .base import Field, OpenResult, SubmitResult
from .generic import Generic
from ..forms import match_option, norm, pick_shown

WD_URL = re.compile(r"myworkday(jobs|site)\.com|\.wd\d+\.myworkday", re.I)
CONFIRM_RE = re.compile(r"application (has been |was )?submitted|thank you for (applying|your application)|congratulations|"
                        r"we('| ha)ve received your application", re.I)
CLOSED_RE = re.compile(r"(this|the) (job|position|posting) (is no longer|has been) (available|filled|closed)|"
                       r"no longer accepting applications|page you are looking for doesn'?t exist", re.I)

SEL = {
    "apply": '[data-automation-id="adventureButton"], a[data-automation-id="applyButton"], button[data-automation-id="applyButton"]',
    "apply_manually": '[data-automation-id="applyManually"]',
    "email": 'input[data-automation-id="email"]',
    "password": 'input[data-automation-id="password"]',
    "verify_password": 'input[data-automation-id="verifyPassword"]',
    "create_link": '[data-automation-id="createAccountLink"]',
    "signin_link": '[data-automation-id="signInLink"]',
    "signin_button": '[data-automation-id="signInSubmitButton"]',
    "create_button": '[data-automation-id="createAccountSubmitButton"]',
    "create_checkbox": 'input[data-automation-id="createAccountCheckbox"]',
    "next": '[data-automation-id="bottom-navigation-next-button"]',
    "file": 'input[data-automation-id="file-upload-input-ref"], input[type="file"]',
    "uploaded": '[data-automation-id="file-upload-successful"], [data-automation-id="file-upload-item"]',
    "errors": '[data-automation-id="errorMessage"], [data-automation-id="errorBanner"] li, [role="alert"]',
    "confirm": '[data-automation-id="congratulationsPopup"], [data-automation-id="applicationSubmitted"]',
}

# Every visible question block on the step, tagged data-wd-i so a Locator can find it again.
FIELDS_JS = r"""() => {
  const vis = e => !!e && e.getClientRects().length > 0;
  const txt = e => (e ? (e.innerText || e.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const out = [];
  [...document.querySelectorAll('[data-automation-id^="formField-"]')].filter(vis).forEach((box, i) => {
    if (box.parentElement && box.parentElement.closest('[data-automation-id^="formField-"]')) return;   // nested: the outer block counts
    box.setAttribute('data-wd-i', String(i));
    const labEl = box.querySelector('label, legend');
    let label = txt(labEl);
    const required = /\*/.test(label) || !!box.querySelector('[aria-required="true"], [required]');
    label = label.replace(/\s*\*\s*$/, '').replace(/\*/g, '').trim();
    const id = box.getAttribute('data-automation-id').replace(/^formField-/, '');
    let kind = 'text', options = [];
    const btn = box.querySelector('button[aria-haspopup="listbox"]');
    const prompt = box.querySelector('[data-automation-id="multiselectInputContainer"] input, input[data-uxi-widget-type="selectinput"]');
    const radios = [...box.querySelectorAll('input[type="radio"]')];
    const checks = [...box.querySelectorAll('input[type="checkbox"]')];
    const month = box.querySelector('[data-automation-id="dateSectionMonth-input"]');
    if (box.querySelector('input[type="file"]')) kind = 'file';
    else if (month) kind = 'date';
    else if (btn) kind = 'select';
    else if (prompt) kind = 'combobox';
    else if (radios.length) { kind = 'radio'; options = radios.map(r => txt(box.querySelector('label[for="' + r.id + '"]')) || r.value); }
    else if (checks.length === 1) kind = 'checkbox';
    else if (checks.length > 1) { kind = 'multiselect'; options = checks.map(c => txt(box.querySelector('label[for="' + c.id + '"]')) || c.value); }
    else if (box.querySelector('textarea')) kind = 'textarea';
    else {
      const inp = box.querySelector('input:not([type="hidden"])');
      if (!inp) return;
      kind = ({email: 'email', tel: 'tel', number: 'number'})[inp.type] || 'text';
    }
    if (kind === 'checkbox' && !label) label = txt(box.querySelector('label[for="' + checks[0].id + '"]')) || txt(box);
    out.push({i: String(i), id, label: label || id, kind, required, options});
  });
  return out;
}"""


class Workday(Generic):
    name = "workday"
    multi_step = True
    upload_first = True

    @staticmethod
    def matches(url: str, ats: str) -> bool:
        return bool(WD_URL.search(url or "")) or (ats or "").lower() == "workday"

    # ------------------------------------------------------------------ open
    def _wait(self, page, ms: int = 15000) -> None:
        try:
            page.wait_for_load_state("networkidle", timeout=ms)
        except Exception:  # noqa: BLE001
            pass

    def _first_visible(self, page, sel: str, timeout_ms: int = 0):
        end = time.time() + timeout_ms / 1000
        while True:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 8)):
                if loc.nth(i).is_visible():
                    return loc.nth(i)
            if time.time() >= end:
                return None
            page.wait_for_timeout(250)

    def _press(self, page, loc) -> None:
        """Workday often lays a transparent click_filter over its buttons: click that when the button is covered."""
        try:
            loc.click(timeout=5000)
        except Exception:  # noqa: BLE001
            cover = loc.locator('xpath=..').locator('[data-automation-id="click_filter"]')
            if cover.count():
                cover.first.click(timeout=5000)
            else:
                loc.click(timeout=5000, force=True)

    def open(self, page, row: dict) -> OpenResult:
        url = self.apply_url(row)
        if not url:
            return OpenResult(False, "no_form")
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        self._wait(page)
        self._dismiss(page)
        body = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 20000)")
        if CLOSED_RE.search(body):
            return OpenResult(False, "closed")
        title = self._title(page)
        if self.state(page) == "job":
            btn = self._first_visible(page, SEL["apply"], 8000)
            if btn is None:
                return OpenResult(False, "no_form")
            self._press(page, btn)
            manual = self._first_visible(page, SEL["apply_manually"], 8000)
            if manual is not None:
                self._press(page, manual)
            self._wait(page)
        return OpenResult(True, title=title) if self.state(page) != "job" else OpenResult(False, "no_form")

    def state(self, page) -> str:
        """Where the browser is: job (the posting), signin, create (create account), form (a step), review, done."""
        if self._first_visible(page, SEL["confirm"]) is not None or CONFIRM_RE.search(self._step_text(page)):
            return "done"
        if self._first_visible(page, SEL["verify_password"]) is not None:
            return "create"
        if self._first_visible(page, SEL["password"]) is not None:
            return "signin"
        nxt = self._first_visible(page, SEL["next"])
        if nxt is not None:
            return "review" if re.fullmatch(r"\s*submit\s*", nxt.inner_text() or "", re.I) else "form"
        if page.locator('[data-automation-id^="formField-"]').count():
            return "form"
        return "job"

    def _step_text(self, page) -> str:
        try:
            return page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 5000)")
        except Exception:  # noqa: BLE001
            return ""

    # ------------------------------------------------------------------ account
    def account_terms(self, page) -> list[dict]:
        """The create-account page's terms box: its words and the link next to it."""
        box = self._first_visible(page, SEL["create_checkbox"])
        if box is None:
            return []
        info = box.evaluate("""el => { const l = document.querySelector('label[for="' + el.id + '"]') || el.closest('label') || el.parentElement;
            const a = l && (l.querySelector('a[href]') || (l.parentElement && l.parentElement.querySelector('a[href]')));
            return {label: (l ? l.innerText : '').replace(/\\s+/g, ' ').trim(), url: a ? a.href : ''}; }""")
        return [{"id": "createAccountCheckbox", "label": info.get("label") or "I agree to the terms", "url": info.get("url") or "", "text": ""}]

    def sign_in(self, page, email: str, password: str) -> tuple[bool, str]:
        self._first_visible(page, SEL["email"]).fill(email)
        self._first_visible(page, SEL["password"]).fill(password)
        btn = self._first_visible(page, SEL["signin_button"])
        if btn is None:
            return False, "no sign-in button"
        self._press(page, btn)
        end = time.time() + 20
        while time.time() < end:
            page.wait_for_timeout(500)
            st = self.state(page)
            if st not in ("signin", "create"):
                return True, ""
            errs = self.validation_errors(page)
            if errs:
                return False, "; ".join(errs)[:200]
        return False, "the sign-in did not finish"

    def to_create(self, page) -> bool:
        link = self._first_visible(page, SEL["create_link"])
        if link is None:
            return self.state(page) == "create"
        self._press(page, link)
        return self._first_visible(page, SEL["verify_password"], 8000) is not None

    def create_account(self, page, email: str, password: str) -> tuple[bool, str]:
        """Only after your tap on the account card (engine/apply/steps.py checks that)."""
        self._first_visible(page, SEL["email"]).fill(email)
        self._first_visible(page, SEL["password"]).fill(password)
        self._first_visible(page, SEL["verify_password"]).fill(password)
        box = self._first_visible(page, SEL["create_checkbox"])
        if box is not None and not box.is_checked():
            try:
                box.check(timeout=3000)
            except Exception:  # noqa: BLE001
                lab = page.locator(f'label[for="{box.get_attribute("id")}"]')
                lab.first.click(timeout=3000)
        btn = self._first_visible(page, SEL["create_button"])
        if btn is None:
            return False, "no create-account button"
        self._press(page, btn)
        end = time.time() + 25
        while time.time() < end:
            page.wait_for_timeout(500)
            if re.search(r"verify your (email|account)|verification (email|link)", self._step_text(page), re.I):
                return False, "verify"
            if self.state(page) not in ("create",):
                return True, ""
            errs = self.validation_errors(page)
            if errs:
                return False, "; ".join(errs)[:200]
        return False, "the account was not created"

    # ------------------------------------------------------------------ a step
    def fields(self, page) -> list[Field]:
        self._dismiss(page)
        out = []
        for d in page.evaluate(FIELDS_JS):
            loc = page.locator(f'[data-wd-i="{d["i"]}"]')
            out.append(Field(id=d["id"], label=d["label"], kind=d["kind"], required=bool(d["required"]),
                             options=list(d.get("options") or []), locator=loc, raw={"box": True}))
        for f in out:
            if f.kind == "select":
                f.options = self._list_options(page, f)
        return out

    def _list_options(self, page, f: Field) -> list[str]:
        btn = f.locator.locator('button[aria-haspopup="listbox"]').first
        try:
            btn.click(timeout=4000)
            page.wait_for_selector('[role="listbox"] [role="option"]', timeout=4000)
            opts = [t.strip() for t in page.locator('[role="listbox"] [role="option"]').all_inner_texts() if t.strip()]
        except Exception:  # noqa: BLE001
            opts = []
        finally:
            try:
                page.keyboard.press("Escape")
            except Exception:  # noqa: BLE001
                pass
        return [o for o in opts if not re.fullmatch(r"select one", o, re.I)]

    def fill(self, page, f: Field, value) -> None:
        box = f.locator
        if f.kind in ("text", "email", "tel", "number", "textarea"):
            inp = box.locator("textarea" if f.kind == "textarea" else 'input:not([type="hidden"])').first
            sub = Field(id=f.id, label=f.label, kind=f.kind, required=f.required, locator=inp)
            self._fill_text(sub, str(value))
        elif f.kind == "select":
            want = match_option(value, f.options)
            if not want:
                raise RuntimeError(f"{f.label[:60]}: no option matches the answer")
            box.locator('button[aria-haspopup="listbox"]').first.click(timeout=4000)
            opt = page.locator('[role="listbox"] [role="option"]').filter(has_text=re.compile(rf"^\s*{re.escape(want)}\s*$"))
            opt.first.click(timeout=4000)
            page.wait_for_timeout(200)
            shown = box.locator('button[aria-haspopup="listbox"]').first.inner_text()
            if norm(want) not in norm(shown):
                raise RuntimeError(f"{f.label[:60]}: the chosen option is not shown in the control")
        elif f.kind == "combobox":
            inp = box.locator('input:not([type="hidden"])').first
            inp.fill("")
            inp.press_sequentially(str(value), delay=15)
            inp.press("Enter")
            page.wait_for_selector('[data-automation-id="promptOption"]', timeout=6000)
            opts = [t.strip() for t in page.locator('[data-automation-id="promptOption"]').all_inner_texts()]
            pick = pick_shown(value, opts)
            if not pick:
                raise RuntimeError(f"{f.label[:60]}: the list offered no option for the answer")
            # by its place in the list, never by its words: "United States" is also in "United States Minor Outlying Islands"
            page.locator('[data-automation-id="promptOption"]').nth(opts.index(pick)).click(timeout=4000)
            page.wait_for_timeout(200)
            if norm(pick) not in norm(box.inner_text()):
                raise RuntimeError(f"{f.label[:60]}: the chosen option is not shown in the control")
        elif f.kind == "radio":
            opt = match_option(value, f.options)
            if not opt:
                raise RuntimeError(f"{f.label[:60]}: no radio option matches the answer")
            r = box.locator('input[type="radio"]').nth(f.options.index(opt))
            r.check(timeout=3000, force=True)
            if not r.is_checked():
                raise RuntimeError(f"{f.label[:60]}: the option was not selected")
        elif f.kind == "checkbox":
            want = bool(value) if isinstance(value, bool) else str(value).strip().lower() in ("yes", "true", "1", "i agree", "agree")
            c = box.locator('input[type="checkbox"]').first
            if c.is_checked() != want:
                c.set_checked(want, timeout=3000, force=True)
        elif f.kind == "multiselect":
            vals = list(value) if isinstance(value, (list, tuple, set)) else [value]
            want = {match_option(v, f.options) for v in vals} - {None}
            if not want:
                raise RuntimeError(f"{f.label[:60]}: no checkbox option matches the answer")
            boxes = box.locator('input[type="checkbox"]')
            for i, lab in enumerate(f.options):
                boxes.nth(i).set_checked(lab in want, timeout=3000, force=True)
        elif f.kind == "date":
            m = re.match(r"(\d{4})-(\d{2})", str(value)) or re.match(r"(\d{1,2})/(\d{4})", str(value))
            if not m:
                raise RuntimeError(f"{f.label[:60]}: the date is not in a form Workday takes")
            year, month = (m.group(1), m.group(2)) if len(m.group(1)) == 4 else (m.group(2), m.group(1).zfill(2))
            box.locator('[data-automation-id="dateSectionMonth-input"]').first.fill(month)
            box.locator('[data-automation-id="dateSectionYear-input"]').first.fill(year)
        elif f.kind == "file":
            raise RuntimeError("file fields are filled by upload_resume")
        else:
            raise RuntimeError(f"unknown field kind {f.kind}")

    def upload_resume(self, page, path: str) -> None:
        inp = page.locator(SEL["file"]).first
        inp.set_input_files(path, timeout=10000)
        try:
            page.wait_for_selector(SEL["uploaded"], timeout=20000)
        except Exception:  # noqa: BLE001
            raise RuntimeError("the resume upload did not finish")

    def has_upload(self, page) -> bool:
        return page.locator(SEL["file"]).count() > 0 and page.locator(SEL["uploaded"]).count() == 0

    def validation_errors(self, page) -> list[str]:
        try:
            return [t.strip()[:200] for t in page.locator(SEL["errors"]).all_inner_texts() if t.strip()]
        except Exception:  # noqa: BLE001
            return []

    def next_step(self, page) -> list[str]:
        """Press Save and Continue; returns the errors the step shows (empty when it moved on)."""
        btn = self._first_visible(page, SEL["next"])
        if btn is None:
            return ["no Save and Continue button"]
        before = self._step_text(page)[:400]
        self._press(page, btn)
        end = time.time() + 20
        while time.time() < end:
            page.wait_for_timeout(400)
            errs = self.validation_errors(page)
            if errs:
                return errs
            if self._step_text(page)[:400] != before:
                self._wait(page, 5000)
                return []
        return ["the step did not move on"]

    def captcha_present(self, page) -> bool:
        try:
            return page.locator('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[title*="challenge" i]').count() > 0
        except Exception:  # noqa: BLE001
            return False

    def submit(self, page, dry_run: bool = False) -> SubmitResult:
        """The review page's Submit, only after your tap (engine/apply/steps.py checks that)."""
        if dry_run:
            return SubmitResult(False, "dry run: submit not pressed")
        if self.state(page) != "review":
            return SubmitResult(False, "not on the review page")
        self._press(page, self._first_visible(page, SEL["next"]))
        end = time.time() + 30
        while time.time() < end:
            page.wait_for_timeout(500)
            errs = self.validation_errors(page)
            if errs:
                return SubmitResult(False, "; ".join(errs)[:300])
            if self.state(page) == "done":
                m = CONFIRM_RE.search(self._step_text(page))
                return SubmitResult(True, m.group(0) if m else "Workday shows the application as submitted")
            if self.captcha_present(page):
                return SubmitResult(False, "a captcha challenge appeared at submit")
        return SubmitResult(False, "no confirmation")
