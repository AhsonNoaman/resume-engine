"""Lever adapter: jobs.lever.co/<company>/<uuid>/apply, the classic server-rendered form.

Built on the Greenhouse adapter: the same label-driven SCAN_JS finds the controls, the same fill/verify code
sets them. What differs on Lever: every question is a li/div.application-question whose text lives in
div.application-label (with a span.required-label "✱" marker, which the generic scan would otherwise read as
the label), the Links block has five inputs under one "Links" label (placeholders tell them apart), the
"Current location" input is a typeahead whose list is div.dropdown-container > ul.dropdown-results > li and
which also accepts plain text, the resume input is #resume-upload-input (Lever parses the file and autofills
name/email/phone/org, so upload_first), required controls carry `required` so the browser itself blocks a
bad post (:invalid controls are reported by label), and success moves to /<company>/<uuid>/thanks.
"""
from __future__ import annotations

import os
import re
import time
from collections import Counter

from ..forms import norm
from .base import Field, OpenResult, SubmitResult
from .greenhouse import CLOSED_RE, CONFIRM_RE, COOKIE_JS, NOT_FOUND_RE, Greenhouse

LEVER_FORM_SELS = ('form#application-form', 'form[action$="/apply"]', '.application-form form', 'form:has(#resume-upload-input)',
                   'form:has(input[name="resume"])')
LEVER_OPT_SEL = '.dropdown-results li, [role="option"]'
LEVER_URL_RE = re.compile(r"^https?://(jobs(?:\.eu)?\.lever\.co)/([^/?#]+)/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
                          r"(?:/[^?#]*)?(?:[?#].*)?$", re.I)   # posting, /apply, /thanks, any tracking query: always the /apply page
LEVER_CLOSED_RE = re.compile(CLOSED_RE.pattern + r"|no longer accepting applications|posting (is )?no longer available|"
                             r"this (job|posting|role|position) (is|has been) (closed|filled)|applications? (are|is|have) (now )?closed|"
                             r"(position|job|role|posting) (you('| a)re|you were) looking for (has been|is|was) (filled|closed)|"
                             r"(position|role|job) has (already )?been filled", re.I)
LEVER_NOT_FOUND_RE = re.compile(NOT_FOUND_RE.pattern + r"|doesn'?t exist|no longer exists|page you'?re looking for", re.I)
# strong: only ever shown after a post went in.  weak: also common in posting intros ("Thank you for your interest in X"),
# so it counts only when it is new since the click AND the application form is gone
LEVER_CONFIRM_RE = re.compile(CONFIRM_RE.pattern + r"|application (was |has been )?submitted|application (was |has been )?received", re.I)
LEVER_WEAK_CONFIRM_RE = re.compile(r"thank you for (your )?(application|interest)|thanks for (your )?(application|interest)", re.I)
# Lever's own cookie pass on top of the shared COOKIE_JS: Cookiebot / OneTrust ids and "Allow all cookies"-style buttons
LEVER_COOKIE_JS = r"""() => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const ids = ['#onetrust-accept-btn-handler', '#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll', '#CybotCookiebotDialogBodyButtonAccept',
               '#truste-consent-button', '.cc-allow', '.cc-dismiss'];
  for (const s of ids) { const b = document.querySelector(s); if (b && vis(b)) { b.click(); return true; } }
  const boxes = [...document.querySelectorAll('[id*="onetrust"], [id*="cookie" i], [class*="cookie" i], [id*="consent" i], [class*="consent" i], [id*="Cybot"], [role="dialog"], [role="alertdialog"]')]
    .filter(b => vis(b) && !b.closest('form') && /cookie/i.test(b.innerText || ''));
  for (const b of boxes) {
    const btn = [...b.querySelectorAll('button, [role="button"], a')].find(x => vis(x) &&
      /^((accept|allow)( all)?( cookies)?|ok(ay)?|got it|i agree|agree( and (close|continue))?|i accept)$/i.test((x.innerText || '').trim()));
    if (btn) { btn.click(); return true; }
  }
  return false;
}"""

# per control: the question text / required marker / description of its .application-question, Lever style
META_JS = r"""el => {
  const txt = e => ((e.innerText ?? e.textContent) || '').replace(/\s+/g, ' ').trim();
  const strip = s => s.replace(/[✱*]+/g, ' ').replace(/\s*\((required|optional)\)\s*$/i, '').replace(/\s+/g, ' ').trim();
  const q = el.closest('.application-question');
  if (!q) return null;
  const lab = q.querySelector('.application-label');
  const required = !!(lab && (lab.querySelector('.required-label') || /[✱*]/.test(txt(lab)))) || !!q.querySelector('.required-label');
  let label = lab ? strip(txt(lab)) : '';
  const name = el.getAttribute('name') || '';
  const m = /^urls\[([^\]]+)\]$/.exec(name);
  // the classic shared "Links" row: one label for five inputs, the placeholder tells them apart; a row of its own keeps its label
  const shared = !label || /^links?$/i.test(label) || q.querySelectorAll('input[name^="urls["]').length > 1;
  const ph = strip(el.getAttribute('placeholder') || '');
  if (m && shared) label = ph && !/^(https?:|www\.)/i.test(ph) ? ph : m[1] + ' URL';
  const d = [...q.querySelectorAll('.application-question-description, .description, .helper-text, .application-additional, small')]
    .find(x => !x.matches('.error-message, [class*="error"]') && x.getClientRects().length && !x.contains(el));
  return { label, required, help: d ? txt(d).slice(0, 300) : '', name };
}"""

UPLOAD_STATE_JS = r"""(el, n) => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const c = el.closest('.resume-upload-container, .application-field, .application-question, li') || el.parentElement;
  const st = [...c.querySelectorAll('[class*="uploading"], [class*="spinner"], [class*="progress"], [class*="status"], [aria-busy="true"]')].filter(vis);
  const busy = st.some(e => e.matches('[class*="uploading"], [class*="spinner"], [aria-busy="true"]') || /\b(uploading|parsing|processing)\b/i.test(e.innerText || ''));
  return { busy, shown: (c.innerText || '').includes(n), files: el.files.length };
}"""

# visible error text with its question label, plus (once submit was pressed, or the form already shows errors)
# every control the browser itself holds invalid: Lever relies on `required`, so a bad post may show nothing
LEVER_ERRORS_JS = r"""afterSubmit => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const txt = e => ((e.innerText ?? e.textContent) || '').replace(/\s+/g, ' ').trim();
  const strip = s => s.replace(/[✱*]+/g, ' ').replace(/\s+/g, ' ').trim();
  const labelOf = c => {
    const q = c.closest('.application-question'), l = q && q.querySelector('.application-label');
    let t = l ? txt(l) : '';
    if (!t) { const lf = c.id && document.querySelector('label[for="' + CSS.escape(c.id) + '"]');
      t = lf ? txt(lf) : (c.closest('label') ? txt(c.closest('label')) : (c.getAttribute('aria-label') || c.name || c.id || '')); }
    return strip(t);
  };
  const out = [], seen = new Set();
  const push = (lab, t) => { const s = lab && !t.toLowerCase().includes(lab.toLowerCase()) ? lab + ': ' + t : t;
    if (!seen.has(s)) { seen.add(s); out.push(s); } };
  const SEL = '.error-message, .error, .errors, .field-error, .validation-error, [role="alert"], [class*="error-text"], ' +
    '[class*="error-msg"], .invalid-feedback, [aria-live="assertive"]';
  const form = document.querySelector('form#application-form') || document.querySelector('form[action$="/apply"]') ||
    (document.querySelector('#resume-upload-input') || {closest: () => null}).closest('form') || document;
  for (const e of form.querySelectorAll(SEL)) {
    if (!vis(e) || e.querySelector(SEL)) continue;
    const t = txt(e); if (!t || t.length > 300) continue;
    const q = e.closest('.application-question, li, [class*="field"], [class*="question"]') || e.parentElement;
    const ctl = q.querySelector('input:not([type="hidden"]), select, textarea');
    push(ctl ? labelOf(ctl) : '', t);
  }
  const pending = afterSubmit || out.length > 0 || !!form.querySelector('.invalid, [aria-invalid="true"]');
  if (pending) for (const c of form.querySelectorAll('input, select, textarea')) {
    if (c.type === 'hidden' || c.disabled || !c.willValidate || c.validity.valid) continue;
    if (!['file', 'radio', 'checkbox'].includes(c.type) && !vis(c)) continue;
    const lab = labelOf(c);
    if (lab && !out.some(o => o.toLowerCase().startsWith(lab.toLowerCase())))
      push(lab, c.validity.valueMissing ? 'This field is required' : (c.validationMessage || 'invalid'));
  }
  return out;
}"""

CONFIRM_JS = r"""() => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const clip = s => s.replace(/\s+/g, ' ').trim().slice(0, 200);
  const boxes = [...document.querySelectorAll('.confirmation, [class*="confirmation"], [class*="thank"], [id*="thank"], [id*="confirmation"]')]
    .filter(e => vis(e) && e.innerText.trim() && !e.querySelector('form') && !e.closest('form')).map(e => clip(e.innerText));
  return { boxes, body: (document.body && document.body.innerText || '').slice(0, 50000) };
}"""

class Lever(Greenhouse):
    name = "lever"
    upload_first = True   # Lever parses the resume and autofills name/email/phone/org; the fills then overwrite

    def __init__(self) -> None:
        self._pressed = False   # submit was clicked on this page: :invalid controls count as errors from then on

    @staticmethod
    def matches(url: str, ats: str) -> bool:
        return ats == "lever" or "lever.co" in url

    # ------------------------------------------------------------------ urls
    def apply_url(self, row: dict) -> str:
        for u in (row.get("apply_url") or "", row.get("url") or ""):
            m = LEVER_URL_RE.match(str(u).strip())
            if m:   # posting / apply / thanks url, with or without tracking query: the https /apply page, eu host kept
                return f"https://{m.group(1).lower()}/{m.group(2)}/{m.group(3).lower()}/apply"
        m = re.match(r"^lv:([0-9a-f-]{36})$", str(row.get("key") or "").strip(), re.I)
        board = str(row.get("board") or "").strip().strip("/")
        if m and board:
            return f"https://jobs.lever.co/{board}/{m.group(1).lower()}/apply"
        u = str(row.get("apply_url") or row.get("url") or "").strip()
        if re.match(r"^https?://[^/]*lever\.co/", u, re.I):   # a non-uuid Lever path: https, no query, /thanks swapped for /apply
            u = re.sub(r"^http://", "https://", u.split("#")[0].split("?")[0], flags=re.I).rstrip("/")
            base = re.sub(r"/(thanks|apply)$", "", u)
            return base + "/apply" if len(re.sub(r"^https://[^/]+", "", base).strip("/").split("/")) >= 2 else base   # board list: no /apply
        return u   # not a Lever url (a company careers page, a local fixture): left exactly as given

    # ------------------------------------------------------------------ open
    def _form(self, page):
        for sel in LEVER_FORM_SELS:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 3)):
                if loc.nth(i).is_visible():
                    return loc.nth(i)
        return super()._form(page)

    def _title(self, page) -> str:
        for sel in (".posting-headline h2", ".posting-header h2", "h2.posting-headline", ".section-wrapper h2"):
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                t = " ".join(loc.first.inner_text().split())
                if t:
                    return t
        return re.sub(r"^.+? - ", "", page.title() or "", count=1).strip()   # "<Company> - <Job title>"

    def _check(self, page) -> OpenResult:
        if self._form(page) is not None:
            return OpenResult(True, title=self._title(page))
        body = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 20000)")
        if LEVER_CLOSED_RE.search(body):
            return OpenResult(False, "closed")
        if LEVER_NOT_FOUND_RE.search(body):
            return OpenResult(False, "not_found")
        return OpenResult(False, "no_form")

    def _cookies(self, page) -> bool:
        """Dismiss a cookie banner/wall if one is showing now (consent managers often inject it late)."""
        hit = False
        for js in (LEVER_COOKIE_JS, COOKIE_JS):
            try:
                hit = bool(page.evaluate(js)) or hit
            except Exception:  # noqa: BLE001
                pass
            if hit:
                break
        if hit:
            page.wait_for_timeout(150)
        return hit

    def open(self, page, row: dict) -> OpenResult:
        self._pressed = False
        url = self.apply_url(row)
        if not url:
            return OpenResult(False, "no_form")
        self._goto(page, url)
        self._cookies(page)
        return self._check(page)

    # ------------------------------------------------------------------ discovery
    def fields(self, page) -> list[Field]:
        self._cookies(page)
        out = super().fields(page)
        for f in out:
            try:
                meta = f.locator.first.evaluate(META_JS)
            except Exception:  # noqa: BLE001
                meta = None
            if meta:
                own = f.label.replace("✱", "").replace("*", "").strip()
                if meta["label"] and (f.kind != "checkbox" or not own):   # a lone consent box keeps its own sentence
                    f.label = meta["label"]
                f.required = f.required or bool(meta["required"])
                f.help = f.help or meta["help"]
                if meta["name"] == "location" and f.kind in ("text", "combobox"):   # city typeahead that also takes free text
                    f.kind, f.options, f.raw["lever_location"] = "combobox", [], True
                if meta["name"] == "phone" and f.kind == "text":   # Lever renders phone as type=text
                    f.kind = "tel"
            f.label = re.sub(r"\s*[✱*]+\s*", " ", f.label).strip() or f.id.replace("_", " ")
        return out

    def _menu_options(self, page, timeout_ms: int) -> list[str]:
        end = time.time() + timeout_ms / 1000
        while True:
            texts = page.locator(LEVER_OPT_SEL).evaluate_all(
                "els => els.filter(e => e.getClientRects().length && e.checkVisibility()).map(e => (e.innerText || e.textContent).trim())")
            texts = list(dict.fromkeys(t for t in texts if t))
            if texts or time.time() > end:
                return texts
            page.wait_for_timeout(100)

    def _click_option(self, page, text: str) -> None:
        loc = page.locator(LEVER_OPT_SEL)
        i = loc.evaluate_all("(els, t) => els.findIndex(e => e.getClientRects().length && (e.innerText || e.textContent).trim() === t)", text)
        if i < 0:
            raise RuntimeError("the option disappeared before it could be clicked")
        loc.nth(i).click()

    # ------------------------------------------------------------------ filling
    @staticmethod
    def _short(e: Exception) -> str:
        return f"{type(e).__name__}: {(str(e).strip().splitlines() or [''])[0][:140]}"

    def fill(self, page, f: Field, value) -> None:
        self._cookies(page)   # a banner injected after open() would swallow the clicks
        for attempt in (0, 1):
            try:
                if f.raw.get("lever_location"):
                    self._fill_location(page, f, value)
                else:
                    super().fill(page, f, value)
                return
            except RuntimeError:
                raise
            except Exception as e:  # noqa: BLE001  (Playwright timeout: something covers the control)
                if attempt == 0 and self._cookies(page):
                    continue
                raise RuntimeError(f"{f.label[:60]}: could not set the control ({self._short(e)})") from None

    def _fill_location(self, page, f: Field, value) -> None:
        """Type, pick the matching place from ul.dropdown-results; when the list offers nothing, keep the text."""
        loc, text = f.locator, str(value).strip()
        if not text:
            raise RuntimeError(f"{f.label[:60]}: nothing to type")
        loc.click(timeout=5000)
        pick = self._try_type(page, f, text, value)
        if not pick and " " in text:
            pick = self._try_type(page, f, text.split()[0].strip(","), value)
        if pick:
            if norm(pick) not in norm(loc.input_value()):
                raise RuntimeError(f"{f.label[:60]}: the chosen place is not shown in the control")
            return
        self._close_menu(page, loc)
        loc.fill("")
        loc.fill(text)
        self._close_menu(page, loc)
        if loc.input_value() != text:
            raise RuntimeError(f"{f.label[:60]}: the typed value did not stick")

    # ------------------------------------------------------------------ resume
    def upload_resume(self, page, path: str) -> None:
        root = self._form(page)
        scope = root if root is not None else page
        inp = scope.locator('#resume-upload-input, input[type="file"][name="resume"]')
        if not inp.count():   # a board without the classic input: the generic id/name/text search, never the cover letter
            super().upload_resume(page, path)
            return
        inp = inp.first
        inp.set_input_files(path)
        name, start = os.path.basename(path), time.time()
        while time.time() < start + 20:
            st = inp.evaluate(UPLOAD_STATE_JS, name)
            if not st["busy"] and (st["shown"] or (st["files"] and time.time() > start + 3)):
                break
            page.wait_for_timeout(250)
        else:
            if not inp.evaluate("el => el.files.length"):
                raise RuntimeError("the resume upload did not show the file name on the page")
        end = time.time() + 2   # give the resume parser a moment to autofill before the fills overwrite it
        while time.time() < end and not scope.locator('input[name="name"]').evaluate_all("els => els.some(e => e.value)"):
            page.wait_for_timeout(100)

    # ------------------------------------------------------------------ errors, submit
    def validation_errors(self, page) -> list[str]:
        try:
            return [str(e)[:200] for e in page.evaluate(LEVER_ERRORS_JS, bool(self._pressed))]
        except Exception:  # noqa: BLE001
            return []

    def _submit_button(self, page, root):
        scope = root if root is not None else page
        loc = scope.locator('#btn-submit, button.template-btn-submit, button[type="submit"], input[type="submit"]')
        for i in range(loc.count()):
            b = loc.nth(i)
            if b.is_visible() and not re.search(r"search|log ?in|sign ?in|subscribe|cancel", b.inner_text() or b.get_attribute("value") or "", re.I):
                return b
        return super()._submit_button(page, root)

    def _confirm_state(self, page) -> dict:
        try:
            d = page.evaluate(CONFIRM_JS)
        except Exception:  # noqa: BLE001  (navigating to the thanks page)
            return {}
        cnt = lambda rx: Counter(m.group(0).lower() for m in rx.finditer(d["body"]))  # noqa: E731
        return {"boxes": set(d["boxes"]), "strong": cnt(LEVER_CONFIRM_RE), "weak": cnt(LEVER_WEAK_CONFIRM_RE)}

    def _confirmation(self, page) -> str:
        """Confirmation text that appeared since the click. Text already on the page before (a posting intro that says
        'Thank you for your interest in X') never counts; the weak phrases count only once the form itself is gone."""
        now, was = self._confirm_state(page), getattr(self, "_snap", None) or {"boxes": set(), "strong": Counter(), "weak": Counter()}
        if not now:
            return ""
        gone = self._form(page) is None
        new = lambda k: [t for t, n in now[k].items() if n > was[k].get(t, 0)]  # noqa: E731
        for b in now["boxes"] - was["boxes"]:   # a new confirmation panel: its whole text is the most useful message
            if LEVER_CONFIRM_RE.search(b) or (gone and LEVER_WEAK_CONFIRM_RE.search(b)):
                return b
        if new("strong"):
            return new("strong")[0]
        if gone and new("weak"):
            return new("weak")[0]
        return ""

    def submit(self, page, dry_run: bool = False) -> SubmitResult:
        if dry_run:
            return SubmitResult(False, "dry run: submit not pressed")
        self._cookies(page)
        btn = self._submit_button(page, self._form(page))
        if btn is None:
            return SubmitResult(False, "no submit button found")
        url0, resubmit = page.url, self._pressed
        self._pressed = False                          # snapshot what the page shows before this click
        before = set(self.validation_errors(page))
        if not resubmit:
            self._static = before                      # alerts on the page before the first click are not submit failures
        static = getattr(self, "_static", set())
        cap0 = self.captcha_present(page)
        self._snap = self._confirm_state(page)
        for attempt in (0, 1):
            try:
                btn.scroll_into_view_if_needed(timeout=5000)
                btn.click(timeout=8000)
                break
            except Exception as e:  # noqa: BLE001  (an overlay intercepts the click)
                if attempt == 0 and self._cookies(page):
                    continue
                return SubmitResult(False, f"could not click the submit button ({self._short(e)})")
        self._pressed = True
        self._submit_clicked = True
        end, gone, stale = time.time() + 25, 0, 0
        while time.time() < end:
            page.wait_for_timeout(400)
            try:
                msg = self._confirmation(page)
                if msg:
                    return SubmitResult(True, msg)
                if page.url != url0 and re.search(r"/thanks|confirm|thank|success|submitted|applied", page.url, re.I):
                    return SubmitResult(True, f"moved to {page.url}")
                errs = self.validation_errors(page)
                new = [e for e in errs if e not in before]
                if new:
                    return SubmitResult(False, "; ".join(new)[:300])
                kept = [e for e in errs if e not in static]   # on a re-submit the same errors coming back are still failures
                stale = stale + 1 if kept else 0
                if stale >= 5:
                    return SubmitResult(False, "; ".join(kept)[:300])
                if not cap0 and self.captcha_present(page):
                    return SubmitResult(False, "a captcha challenge appeared at submit")
                gone = gone + 1 if self._form(page) is None and not errs else 0
                if gone >= 5:   # rule 5: the form vanished (no error, no new page) for 2 s; a server error page is not success
                    body = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 5000)")
                    if re.search(r"something went wrong|an error (has )?occurred|try again|\berror\b", body, re.I):
                        return SubmitResult(False, "the form is gone but the page shows an error")
                    return SubmitResult(True, "the application form is gone after submit")
            except Exception:  # noqa: BLE001  (execution context lost while the page navigates)
                continue
        errs = [e for e in self.validation_errors(page) if e not in static]
        return SubmitResult(False, "; ".join(errs)[:300] if errs else "no confirmation")
