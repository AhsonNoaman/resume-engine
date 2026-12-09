"""Generic adapter: the fallback for systems nobody wrote an adapter for (SmartRecruiters, Workable, iCIMS,
BambooHR, a company's own form). It is never picked by URL: the runner opts in via policy.unknown_forms and never
submits with it (it fills, screenshots and leaves the row for a person). submit() exists for completeness and tests.

Page strategy: the application form is the largest visible <form> holding a file or an email input, leaving out site
search, login, newsletter/subscribe and footer/header forms and forms with fewer than three controls (the whole body,
minus those forms and the page chrome, when no <form> qualifies or the file input sits outside the chosen form);
discovery is the label-driven scan of the Greenhouse template minus honeypots; the resume goes to the file input whose
own label/name says resume/cv (then its block text, with "do not attach your resume" sentences ignored); the submit
button is the one inside the form whose text says submit / apply / send application (never Sign in, Search, Save,
Next, nor "Apply with LinkedIn"-style import buttons), preferring a real submit button; success is thank-you /
submitted / received / successfully text that was not on the page before and is not inside an error or alert element,
a thank|success|submitted URL, or the form disappearing. Errors are checked before confirmations.
"""
from __future__ import annotations

import os
import re
import time

from .base import Field, OpenResult, SubmitResult
from .greenhouse import CLOSED_RE, COOKIE_JS, NOT_FOUND_RE, Greenhouse

CONFIRM_RE = re.compile(r"thank you|application (has been |was )?(submitted|received)|successfully", re.I)
SUBMIT_RE = re.compile(r"submit|apply|send( (my|your|the))? application|^send$|complete application|finish", re.I)
SKIP_RE = re.compile(r"sign ?in|log ?in|sign ?up|register|search|save|next|continue|proceed|back|cancel|subscribe|reset|"
                     r"previous|remove|delete|upload|attach|browse|choose file|add |edit|close|clear|share|print", re.I)
# "Apply with LinkedIn / Indeed / SEEK / Google", "Import from ...", "Autofill with resume": profile import, not submit
IMPORT_RE = re.compile(r"\bwith (linked ?in|indeed|seek|google|xing|facebook|github|apple)|\bimport\b|auto-?fill|quick ?apply|"
                       r"\blinked ?in\b|\bindeed\b", re.I)
NEXT_RE = re.compile(r"^(next|continue|proceed|next step|save (and|&) continue)\b", re.I)
APPLY_LINK_RE = re.compile(r"^(apply( now| online| for this (job|position|role))?|i'?m interested|start (your |my )?application)$", re.I)
THANKS_URL_RE = re.compile(r"thank|success|submitted|/confirmation\b|[?&/]confirm(ed)?\b", re.I)
NOT_THANKS_URL_RE = re.compile(r"verif|confirm[-_]?(your[-_]?)?e-?mail|email[-_]?confirm", re.I)
WAIT_SEL = "form:has(input[type='file']), form:has(input[type='email']), input[type='file'], input[type='email']"
BTN_SEL = 'button, input[type="submit"], input[type="button"], input[type="image"], [role="button"], a[class*="btn"], a[class*="button"]'
CHROME_SEL = ('nav, header, footer, aside, [role="search"], [role="banner"], [role="contentinfo"], [role="navigation"], '
              '[class*="newsletter" i], [class*="cookie" i], [data-apply-skip]')

# marks the chosen form with data-apply-root (so the same form stays chosen and its disappearance is detectable) and
# every rejected form with data-apply-skip (so a body-wide scan leaves them out)
FORM_JS = r"""() => {
  const vis = e => !!e && e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const area = e => { const r = e.getBoundingClientRect(); return Math.max(r.width, 1) * Math.max(r.height, 1); };
  const STRONG = 'input[type="file"], input[type="email"], input[name*="email" i], input[id*="email" i]';
  const CTL = 'input:not([type="hidden"]):not([type="search"]):not([type="submit"]):not([type="button"]), select, textarea';
  const forms = [...document.querySelectorAll('form')];
  forms.forEach(f => { f.removeAttribute('data-apply-root'); f.removeAttribute('data-apply-skip'); });
  const junk = f => f.matches('[role="search"]') || !!f.closest('footer, header, nav, [role="contentinfo"], [role="banner"], [role="navigation"]') ||
    /newsletter|subscri|sign-?up|log-?in|sign-?in|search|job-?alert/i.test(f.id + ' ' + f.className + ' ' + (f.getAttribute('action') || '')) ||
    !!f.querySelector('input[type="password"], input[type="search"]');
  const usable = forms.filter(f => vis(f) && !junk(f));
  forms.filter(f => !usable.includes(f)).forEach(f => f.setAttribute('data-apply-skip', '1'));
  const big = usable.filter(f => f.querySelectorAll(CTL).length >= 3);
  let c = big.filter(f => f.querySelector(STRONG));
  if (!c.length) c = big.filter(f => f.querySelectorAll(CTL).length >= 5);
  const loose = [...document.querySelectorAll(STRONG)].filter(e => !e.closest('form') && vis(e.type === 'file' ? e.parentElement : e));
  const looseFile = loose.some(e => e.type === 'file');
  if (!c.length && !loose.length) c = usable.filter(f => f.querySelector(STRONG));   // a small form is still better than none
  if (c.length) {
    const best = c.sort((a, b) => area(b) - area(a))[0];
    if (!(looseFile && !best.querySelector('input[type="file"]'))) {
      usable.filter(f => f !== best).forEach(f => f.setAttribute('data-apply-skip', '1'));
      best.setAttribute('data-apply-root', '1'); return 'form'; }
  }
  if (!loose.length) return '';
  usable.filter(f => !f.querySelector('input[type="file"]')).forEach(f => f.setAttribute('data-apply-skip', '1'));
  return 'body';
}"""

# [index, text, effective type]; a <button> without a type attribute is a submit button. Each candidate is tagged
# with data-apply-btn so the Python side finds exactly that element (no index drift through shadow roots).
BUTTONS_JS = r"""(root, sel) => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true}) && !e.disabled;
  const text = e => (e.tagName === 'INPUT' ? (e.value || e.getAttribute('aria-label') || e.title || '')
    : (e.innerText || e.getAttribute('aria-label') || e.title || '')).replace(/\s+/g, ' ').trim();
  document.querySelectorAll('[data-apply-btn]').forEach(e => e.removeAttribute('data-apply-btn'));
  const out = [];
  [...root.querySelectorAll(sel)].forEach((e, i) => {
    if (!vis(e) || e.closest('[data-apply-skip], [id*="onetrust"], [class*="cookie" i], [id*="cookie" i]')) return;
    e.setAttribute('data-apply-btn', String(i));
    const typ = e.tagName === 'BUTTON' ? (e.form || e.closest('form') ? e.type : (e.getAttribute('type') || '').toLowerCase())
      : (e.getAttribute('type') || '').toLowerCase();
    out.push([i, text(e), typ]);
  });
  return out;
}"""

# confirmation lines that are not inside an error / alert element (a failed-submit banner may open with "Thank you")
CONFIRM_JS = r"""re => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const txt = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
  const BAD = '[role="alert"], [aria-live="assertive"], [class*="error" i], [class*="invalid" i], [class*="warning" i], [class*="danger" i], ' +
    '[aria-invalid="true"], label, [id*="cookie" i], [class*="cookie" i], [id*="onetrust"]';
  const rx = new RegExp(re, 'i'), out = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(), k = 0; n && k < 40; n = walk.nextNode()) {
    const p = n.parentElement;
    if (!p || !rx.test(n.nodeValue) || p.closest('script, style, noscript') || p.closest(BAD) || !vis(p)) continue;
    const blk = p.closest('p, h1, h2, h3, h4, h5, li, [role="status"], div, section') || p;
    const t = txt(blk); if (t && t.length < 400 && rx.test(t)) { out.push(t.slice(0, 200)); k++; }
  }
  return [...new Set(out)];
}"""
# controls the browser itself flagged after a submit attempt (native `required` validation shows no text in the DOM)
NATIVE_JS = r"""() => {
  const root = document.querySelector('form[data-apply-root]') || document.body;
  const txt = e => ((e.innerText ?? e.textContent) || '').replace(/\s+/g, ' ').trim();
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  let els = [];
  try { els = [...root.querySelectorAll(':user-invalid')]; } catch (e) { return []; }
  const out = [], seen = new Set();
  for (const c of els) {
    if (!c.matches('input, select, textarea') || c.type === 'hidden' || (c.type !== 'file' && !vis(c))) continue;
    let l = null;
    if (c.type === 'radio' || c.type === 'checkbox') {
      const g = c.closest('fieldset, [role="radiogroup"], [role="group"], [class*="form-field"], [class*="form-group"]');
      l = g && [...g.querySelectorAll('legend, [class*="label"]')].find(x => !x.contains(c) && !x.querySelector('input'));
    }
    l = l || (c.id && root.querySelector('label[for="' + CSS.escape(c.id) + '"]')) || c.closest('label') ||
      (c.closest('fieldset, [class*="field"], [class*="form-group"], [class*="wrapper"], li') || c.parentElement).querySelector('legend, label, [class*="label"]');
    const lab = (l ? txt(l) : (c.getAttribute('aria-label') || c.name || c.id || '')).replace(/\s*\*+\s*/g, ' ').trim();
    const key = lab || c.name || c.id;
    if (seen.has(key)) continue;
    seen.add(key); out.push([lab, c.validationMessage || 'invalid']);
  }
  return out;
}"""

GROUP_REQ_JS = r"""el => !!(el.closest('[aria-required="true"], [role="radiogroup"][aria-required="true"]') ||
  (el.matches('fieldset, [role="radiogroup"], [role="group"], div') && el.querySelector('[role="radiogroup"][aria-required="true"], [required]')))"""

# a text-like control no person can see or reach: clipped to nothing, 1px or less, opacity 0, or pushed off-screen,
# on itself or a near ancestor (custom-styled radios/checkboxes and comboboxes are left alone; they are often hidden)
HONEYPOT_JS = r"""el => {
  if (el.matches('input[type="radio"], input[type="checkbox"], input[type="file"], select, [role="combobox"], [aria-autocomplete]')) return false;
  for (let e = el, d = 0; e && d < 4 && e !== document.body; e = e.parentElement, d++) {
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    if (parseFloat(s.opacity) === 0) return true;
    if (/rect\(\s*0(px)?[\s,]+0(px)?[\s,]+0(px)?[\s,]+0(px)?\s*\)/.test(s.clip) || /inset\(\s*50%|inset\(\s*100%/.test(s.clipPath)) return true;
    if (r.width <= 1 && r.height <= 1 && s.overflow === 'hidden') return true;
    if (r.right < 0 || r.bottom + scrollY < 0) return true;
  }
  return el.tabIndex < 0 && /^(website|url|homepage|fax|honeypot|hp|address2|nickname|company_?url)$/i.test(el.name || el.id || '');
}"""

# what an <input type=file> is for: [own text (id, name, aria, label, the field's own title), block text]. The block text
# drops sentences that say not to put the resume here ("Please do not attach your resume again here").
FILE_DESC_JS = r"""el => {
  const txt = e => (e ? (e.innerText ?? e.textContent) || '' : '').replace(/\s+/g, ' ').trim();
  const lab = (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]')) || el.closest('label');
  const blk = el.closest('[class*="upload"], [class*="file"], [class*="resume"], [class*="attach"], [class*="drop"], fieldset, li, [class*="field"]') || el.parentElement;
  const outer = (blk && blk.parentElement && blk.parentElement.closest('fieldset, li, [class*="field"], [class*="question"]')) || blk;
  const title = outer ? [...outer.querySelectorAll('legend, label, h3, h4, h5, [class*="title"], [class*="label"], [class*="heading"]')]
    .find(x => !x.contains(el) && !x.querySelector('input, button') && (x.compareDocumentPosition(el) & 4) && txt(x).length < 80) : null;
  const own = [el.id, el.name, el.getAttribute('aria-label') || '', el.dataset.ui || el.dataset.field || el.dataset.test || '',
               txt(lab), txt(title)].join(' ');
  const block = txt(outer).slice(0, 400).split(/(?<=[.!?])\s+/)
    .filter(s => !/\b(do not|don'?t|never|no need to|not)\b[^.]*\b(resume|cv)\b/i.test(s)).join(' ');
  return [own.toLowerCase().replace(/\s+/g, ' '), block.toLowerCase(), txt(title)];
}"""


class Generic(Greenhouse):
    name = "generic"
    upload_first = False   # unknown systems rarely autofill from the resume; fill first, then attach

    @staticmethod
    def matches(url: str, ats: str) -> bool:
        return False   # never picked automatically: engine/apply/run.py opts in via policy.unknown_forms

    def apply_url(self, row: dict) -> str:
        return row.get("apply_url") or row.get("url") or ""

    # ------------------------------------------------------------------ open
    def _form(self, page):
        try:
            kind = page.evaluate(FORM_JS)
        except Exception:  # noqa: BLE001
            return None
        if kind == "form":
            return page.locator("form[data-apply-root]").first
        return page.locator("body") if kind == "body" else None

    @staticmethod
    def _dismiss(page) -> bool:
        """Accept a cookie banner (and its overlay) that may have appeared since the last look; True when one was."""
        try:
            hit = bool(page.evaluate(COOKIE_JS))
        except Exception:  # noqa: BLE001
            return False
        if hit:
            page.wait_for_timeout(300)
        return hit

    def _goto(self, page, url: str) -> None:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        for waiter in (lambda: page.wait_for_load_state("networkidle", timeout=8000),
                       lambda: page.wait_for_selector(WAIT_SEL, state="attached", timeout=5000),
                       lambda: page.evaluate(COOKIE_JS)):
            try:
                waiter()
            except Exception:  # noqa: BLE001
                pass

    def _title(self, page) -> str:
        for sel in ("h1", '[class*="job-title" i]', '[data-ui="job-title"]', "h2"):
            loc = page.locator(sel)
            for i in range(min(loc.count(), 3)):
                if loc.nth(i).is_visible():
                    t = " ".join(loc.nth(i).inner_text().split())
                    if t and not re.search(r"cookie|sign in|log in", t, re.I):
                        return t[:120]
        return re.split(r"\s+[|\-–—]\s+", page.title() or "")[0].strip()

    def _check(self, page) -> OpenResult:
        root = self._form(page)
        # a real form (file input, or an email input inside a qualifying <form>) is open whatever the page text says,
        # so a job description mentioning "not found" or "404" cannot turn a live form into not_found
        strong = root is not None and (root.locator('input[type="file"]').count() > 0 or (
            root.evaluate("el => el.tagName") == "FORM" and root.locator('input[type="email"]').count() > 0))
        if strong:
            return OpenResult(True, title=self._title(page))
        body = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 20000)")
        if CLOSED_RE.search(body):
            return OpenResult(False, "closed")
        if NOT_FOUND_RE.search(body):
            return OpenResult(False, "not_found")
        return OpenResult(True, title=self._title(page)) if root is not None else OpenResult(False, "no_form")

    def _click_apply_link(self, page) -> bool:
        """A job page with an Apply / I'm interested button in front of the form: press it once, wait for the form."""
        loc = page.locator("a, button, [role='button']").filter(has_text=APPLY_LINK_RE)
        for i in range(min(loc.count(), 5)):
            b = loc.nth(i)
            if not b.is_visible() or (b.get_attribute("target") or "") == "_blank":
                continue
            try:
                b.click(timeout=5000)
                page.wait_for_selector(WAIT_SEL, state="attached", timeout=10000)
                page.evaluate(COOKIE_JS)
            except Exception:  # noqa: BLE001
                return False
            return True
        return False

    def open(self, page, row: dict) -> OpenResult:
        url = self.apply_url(row)
        if not url:
            return OpenResult(False, "no_form")
        self._goto(page, url)
        res = self._check(page)
        if not res.ok and res.reason == "no_form" and self._click_apply_link(page):
            res2 = self._check(page)
            return res2 if res2.ok or res2.reason != "no_form" else res
        return res

    # ------------------------------------------------------------------ discovery
    def fields(self, page) -> list[Field]:
        self._dismiss(page)
        out = super().fields(page)
        root = self._form(page)
        body = root is not None and root.evaluate("el => el.tagName") == "BODY"
        keep = []
        for f in out:
            el = f.locator.first
            try:
                if body and el.evaluate("(el, sel) => !!el.closest(sel)", CHROME_SEL):   # no <form>: leave the page chrome out
                    continue
                if el.evaluate(HONEYPOT_JS):   # a field no person can see: filling it flags the application as a bot
                    continue
            except Exception:  # noqa: BLE001
                pass
            keep.append(f)
        for f in keep:   # labels from aria-labelledby keep the "*" and "(Optional)" markers; groups carry aria-required
            lab = re.sub(r"\s*\((optional)\)\s*$", "", f.label, flags=re.I).strip()
            if lab.endswith("*"):
                lab, f.required = lab.rstrip("* ").strip(), True
            lab = re.sub(r"^(first|last|sur|given|family)name\b", lambda m: m.group(1).capitalize() + " name", lab, flags=re.I)  # Workable
            f.label = lab or f.label
            if f.kind == "file" and f.raw.get("label_src") != "label":   # a file input behind a button: its block title
                try:
                    title = f.locator.first.evaluate(FILE_DESC_JS)[2]
                except Exception:  # noqa: BLE001
                    title = ""
                if title:
                    f.label = re.sub(r"\s*\*+\s*$", "", title).strip()
            if not f.required and f.kind in ("radio", "multiselect"):
                try:
                    f.required = bool(f.locator.first.evaluate(GROUP_REQ_JS))
                except Exception:  # noqa: BLE001
                    pass
        return keep

    # ------------------------------------------------------------------ fill
    def fill(self, page, f: Field, value) -> None:
        """The template's fill, after a late cookie banner is accepted; a click blocked by an overlay that turns up
        mid-fill is retried once after dismissing it, and Playwright errors become a RuntimeError naming the field."""
        self._dismiss(page)
        try:
            super().fill(page, f, value)
            return
        except RuntimeError:
            if not self._dismiss(page):
                raise
        except Exception as e:  # noqa: BLE001  (TimeoutError: something covered the control)
            if not self._dismiss(page):
                raise RuntimeError(f"{f.label[:60]}: the control could not be used ({type(e).__name__})") from e
        try:
            super().fill(page, f, value)
        except RuntimeError:
            raise
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"{f.label[:60]}: the control could not be used ({type(e).__name__})") from e

    # ------------------------------------------------------------------ resume
    @staticmethod
    def _pick_upload(descs: list) -> int | None:
        """descs: [own text, block text, title] per file input. None when no input is for the resume."""
        rx = re.compile(r"resume|r[ée]sum[ée]|\bcv\b|curriculum")
        cover = re.compile(r"cover|motivation")
        for i, (own, _block, _t) in enumerate(descs):   # the input's own id/name/label/title first
            if rx.search(own) and not cover.search(own):
                return i
        for i, (own, block, _t) in enumerate(descs):   # then the text of its block, never a cover-letter one
            if rx.search(block) and not cover.search(own) and not cover.search(block):
                return i
        if len(descs) == 1 and not cover.search(descs[0][0] + " " + descs[0][1]):
            return 0   # the only upload on the form, and not a cover-letter one
        return None

    def upload_resume(self, page, path: str) -> None:
        self._dismiss(page)
        root = self._form(page)
        scope = root if root is not None else page
        inputs = scope.locator('input[type="file"]')
        descs = [inputs.nth(i).evaluate(FILE_DESC_JS) for i in range(inputs.count())]
        chosen = self._pick_upload(descs)
        name = os.path.basename(path)
        if chosen is not None:
            inp = inputs.nth(chosen)
            inp.set_input_files(path)
            got = inp.evaluate("el => [...(el.files || [])].map(f => f.name)")
            if name not in got:
                raise RuntimeError("the resume file input did not take the file")
            return
        if inputs.count():
            raise RuntimeError("no file input on the form is labelled for a resume/CV")
        btn = scope.get_by_role("button", name=re.compile(r"resume|\bcv\b", re.I)).first   # input created on demand
        try:
            with page.expect_file_chooser(timeout=10000) as fc:
                btn.click(timeout=5000)
            fc.value.set_files(path)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError("no resume upload control found on the page") from e
        end = time.time() + 8
        while time.time() < end:   # chooser path: the file name has to show up next to that button's block
            shown = scope.get_by_text(name, exact=False)
            if shown.count() and shown.first.is_visible():
                return
            page.wait_for_timeout(250)
        raise RuntimeError("the resume upload did not show the file name on the page")

    # ------------------------------------------------------------------ errors, submit
    def validation_errors(self, page) -> list[str]:
        errs = super().validation_errors(page)   # the template's scan: group questions, field-level messages, aria-invalid
        try:
            native = page.evaluate(NATIVE_JS)
        except Exception:  # noqa: BLE001
            native = []
        for lab, msg in native:
            if not (lab and any(e.lower().startswith(lab.lower()) for e in errs)):
                errs.append((f"{lab}: {msg}" if lab else str(msg))[:200])
        return errs

    def _buttons(self, page, root):
        """(submit button, next/continue button) inside the form; either may be None. Among the buttons that say
        submit/apply/send, a real submit button wins, else the last one (import buttons sit at the top of forms)."""
        scope = root if root is not None else page.locator("body")
        cands, nxt, fallback = [], None, None
        for i, text, typ in scope.evaluate(BUTTONS_JS, BTN_SEL):
            if IMPORT_RE.search(text):
                continue
            if SKIP_RE.search(text):
                if nxt is None and NEXT_RE.search(text):
                    nxt = i
                continue
            if SUBMIT_RE.search(text):
                cands.append((i, typ))
            elif typ == "submit" and fallback is None and text:
                fallback = i
        btn = next((i for i, typ in cands if typ == "submit"), cands[-1][0] if cands else None)
        if btn is None and nxt is None:
            btn = fallback
        pick = lambda i: page.locator(f'[data-apply-btn="{i}"]').first if i is not None else None  # noqa: E731
        return pick(btn), pick(nxt)

    def _submit_button(self, page, root):
        return self._buttons(page, root)[0]

    def _confirmations(self, page) -> list[str]:
        try:
            return list(page.evaluate(CONFIRM_JS, CONFIRM_RE.pattern))
        except Exception:  # noqa: BLE001
            return []

    def _confirmation(self, page) -> str:
        c = self._confirmations(page)
        return c[0] if c else ""

    def submit(self, page, dry_run: bool = False) -> SubmitResult:
        if dry_run:
            return SubmitResult(False, "dry run: submit not pressed")
        self._dismiss(page)
        root = self._form(page)
        btn, nxt = self._buttons(page, root)
        if btn is None:
            return SubmitResult(False, "multi-step form: needs a person" if nxt is not None else "no submit button found")
        url0 = page.url
        before_err, before_ok = set(self.validation_errors(page)), set(self._confirmations(page))
        for attempt in (1, 2):
            try:
                btn.scroll_into_view_if_needed(timeout=5000)
                btn.click(timeout=8000)
                break
            except Exception as e:  # noqa: BLE001  (an overlay took the click, or the button went away)
                if attempt == 2 or not self._dismiss(page):
                    return SubmitResult(False, f"the submit button could not be clicked ({type(e).__name__})")
        t0 = time.time()
        end, gone = t0 + 25, 0
        while time.time() < end:
            page.wait_for_timeout(500)
            errs = self.validation_errors(page)
            new_errs = [e for e in errs if e not in before_err]
            if new_errs:   # errors first: a failed-submit banner may itself say "Thank you for your interest"
                return SubmitResult(False, "; ".join(new_errs + [e for e in errs if e not in new_errs])[:300])
            new = [m for m in self._confirmations(page) if m not in before_ok]
            if new:
                return SubmitResult(True, new[0])
            if self.captcha_present(page):
                return SubmitResult(False, "a captcha challenge appeared at submit")
            if page.url != url0 and THANKS_URL_RE.search(page.url) and not NOT_THANKS_URL_RE.search(page.url):
                return SubmitResult(True, f"moved to {page.url}")
            if errs and time.time() - t0 > 4:   # the same errors as before the click are still there: they stand
                return SubmitResult(False, "; ".join(errs)[:300])
            gone = gone + 1 if (root is not None and root.count() == 0 and page.locator('input[type="file"]').count() == 0
                                and not errs) else 0
            if gone >= 3:
                return SubmitResult(True, "the application form is gone after submit")
        return SubmitResult(False, "no confirmation")
