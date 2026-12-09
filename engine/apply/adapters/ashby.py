"""Ashby adapter: the hosted job board (jobs.ashbyhq.com/<org>/<uuid>/application, a React form whose class names start
with ashby-application-form-). Built on the Greenhouse adapter: its label-driven scan finds inputs, selects, textareas and
input comboboxes, so this file only adds what Ashby does differently: the application-tab URL, the form / title / error /
success selectors, the span.ashby-application-form-required-indicator marker, custom selects rendered as
<button type="button" role="combobox"> (the shared scan skips type=button controls), the "Autofill application" box, and
Yes/No questions rendered as a segmented control (button[aria-pressed] "Yes" / "No" [/ "Decline..."], no input at all),
which become radio Fields. Yes/No groups are tagged data-ab-yn=<field id> by their question label and re-tagged before every
fill, so a conditional question inserted above a group cannot shift which buttons get clicked.
Discovery stays label-driven; nothing here decides what to answer.
"""
from __future__ import annotations

import re
import time

from ..forms import match_option
from .base import Field, OpenResult, SubmitResult
from .greenhouse import BLOCK_JS, CTRL_SEL, UPLOAD_STATE_JS, Greenhouse

UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
FORM_SELS = ('.ashby-application-form-container form', 'form:has(.ashby-application-form-field-entry)',
             'form:has([id^="_systemfield_"])', 'form:has(.ashby-application-form-submit-button)',
             '[class*="ashby-application-form"] form')
TITLE_SELS = ('h1.ashby-job-posting-heading', '[class*="job-posting-heading"]', '[class*="posting-title"] h1', 'h1')
SUCCESS_SEL = '.ashby-application-form-success, [class*="application-form-success"]'
AUTOFILL_SEL = '[class*="autofill" i]'
CLOSED2_RE = re.compile(r"no longer (accepting|taking) applications|this (job|posting|position) (is|has been) (closed|filled|archived)|"
                        r"job (posting )?(is )?(closed|archived)|(job|posting|position) is no longer (open|available|active)|"
                        r"no longer available", re.I)
NOT_FOUND2_RE = re.compile(r"\bjob not found\b|(was|could) not (be )?found|couldn'?t be found|doesn'?t exist|does not exist|"
                           r"no longer exists|has been removed|we can'?t find|page not found|\b404\b", re.I)

# JS helpers shared by the scans below (string-prefixed into each function body)
_H = r"""
  const txt = e => ((e && (e.innerText ?? e.textContent)) || '').replace(/\s+/g, ' ').trim();
  const clean = s => s.replace(/\s*\*+\s*/g, ' ').replace(/\s*\((required|optional)\)\s*$/i, '').replace(/\s+/g, ' ').trim();
  const vis = e => !!e && e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true}) && !e.closest('[aria-hidden="true"]');
  const slug = s => s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60);
  const ENTRY = '.ashby-application-form-field-entry, [class*="field-entry"]';
  const TITLE = '.ashby-application-form-question-title, label, legend, [class*="question-title"]';
  // the question entry around a control: the Ashby field entry, else the nearest ancestor (<= 3 up) that holds a title
  // outside the control and no other question's control
  const entryOf = (g, others) => { const en = g.closest(ENTRY); if (en) return en;
    for (let n = g.parentElement, d = 0; n && d < 3 && n.tagName !== 'FORM'; n = n.parentElement, d++) {
      if (others.some(o => o !== g && n.contains(o))) return null;
      if ([...n.querySelectorAll(TITLE)].some(x => !g.contains(x))) return n; }
    return null; };
  const titleOf = (g, en) => { const ids = (g.getAttribute('aria-labelledby') || '').split(/\s+/).map(i => document.getElementById(i)).filter(Boolean);
    if (ids.length) return clean(ids.map(txt).join(' '));
    // a Yes/No control that shares its entry with another question (the live Phone field's texting consent) is
    // named by the text block right before it, never by the entry's title
    if (en && [...en.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"]), textarea, select')].some(c => !g.contains(c))) {
      let p = g.previousElementSibling; while (p && !txt(p)) p = p.previousElementSibling;
      if (p && !p.matches(TITLE) && txt(p).length > 15) return clean(txt(p)).slice(0, 220); }
    const l = (g.id && document.querySelector('label[for="' + CSS.escape(g.id) + '"]')) ||
      (en && [...en.querySelectorAll(TITLE)].find(x => !g.contains(x) && !x.contains(g) && !x.matches('[class*="error"]')));
    return clean(l ? txt(l) : (g.getAttribute('aria-label') || '')); };
  const reqOf = (g, en, label) => g.getAttribute('aria-required') === 'true' || /\*/.test(label) ||
    !!(en && (en.getAttribute('aria-required') === 'true' || en.querySelector('[class*="required-indicator"], .required, .asterisk'))) ||
    !!(en && [...en.querySelectorAll(TITLE)].some(x => !g.contains(x) && /(^|\s)_?required[_\s-]/i.test(x.getAttribute('class') || ''))) ||
    !!(g.closest('[role="group"][aria-required="true"], [role="radiogroup"][aria-required="true"]'));
  const sectionOf = g => { const sec = g.closest('[class*="section"], [class*="eeo"], [class*="self-identification"], [class*="demographic"]');
    const head = sec && sec.querySelector('h1, h2, h3, h4, legend, [class*="title"], [class*="heading"], [class*="header"]');
    return head && /self[- ]identification|equal employment|\beeo\b|demographic|voluntary/i.test(txt(head)) ? 'eeo' : 'main'; };
  const helpOf = en => { const d = en && [...en.querySelectorAll('[class*="description"], [class*="help"], [class*="hint"]')]
    .find(x => !x.matches('[class*="error"]') && vis(x)); return d ? txt(d).slice(0, 300) : ''; };
"""

# Yes/No segmented controls: a parent with >= 2 button[aria-pressed] children including "Yes" and "No". Each group is
# tagged data-ab-yn=<id> (id from the question label, de-duplicated), so fill() can re-find it after the DOM changed.
# pos = the CTRL_SEL index of the first regular control after the group, for merging in document order.
YESNO_JS = r"""(root, ctrlSel) => {""" + _H + r"""
  const ctrls = [...root.querySelectorAll(ctrlSel)], groups = [], out = [], used = new Map();
  root.querySelectorAll('[data-ab-yn]').forEach(g => g.removeAttribute('data-ab-yn'));
  for (const b of root.querySelectorAll('button[aria-pressed]')) {
    const g = b.parentElement;
    if (!g || groups.includes(g) || !vis(b)) continue;
    const kids = [...g.querySelectorAll(':scope > button[aria-pressed]')].filter(vis), names = kids.map(k => txt(k).toLowerCase());
    if (kids.length >= 2 && names.includes('yes') && names.includes('no')) groups.push(g);
  }
  for (const g of groups) {
    const kids = [...g.querySelectorAll(':scope > button[aria-pressed]')].filter(vis);
    const en = entryOf(g, groups), label = titleOf(g, en);
    let id = g.id || slug(label) || 'yes_no';
    const n = (used.get(id) || 0) + 1; used.set(id, n); if (n > 1) id += '_' + n;
    g.setAttribute('data-ab-yn', id);
    const pos = ctrls.findIndex(c => g.compareDocumentPosition(c) & 4);
    out.push({ id, label, required: reqOf(g, en, label), section: sectionOf(g), help: helpOf(en),
               options: kids.map(txt), pos: pos < 0 ? ctrls.length : pos });
  }
  return out;
}"""

# custom selects rendered as <button type="button" role="combobox" | aria-haspopup="listbox">: the shared scan drops every
# type=button control, so they are found here. idx = the button's own CTRL_SEL index (the base scan's numbering).
BTN_COMBO_JS = r"""(root, ctrlSel) => {""" + _H + r"""
  const ctrls = [...root.querySelectorAll(ctrlSel)];
  const btns = [...root.querySelectorAll('button[role="combobox"], button[aria-haspopup="listbox"]')]
    .filter(b => vis(b) && !b.disabled && !b.closest('[role="listbox"], [role="search"]'));
  return btns.map(b => { const en = entryOf(b, btns), label = titleOf(b, en);
    return { idx: ctrls.indexOf(b), id_attr: b.id || '', id: b.id || slug(label), label, required: reqOf(b, en, label),
             section: sectionOf(b), help: helpOf(en) }; });
}"""

# the required marker sits inside the question title; the base scan only sees it for label[for] controls, so groups
# (radio / checkbox lists, whose labels are the option labels) are checked against their field entry here
ENTRY_REQUIRED_JS = r"""el => { const en = el.closest('.ashby-application-form-field-entry, [class*="field-entry"]');
  if (el.closest('[role="group"][aria-required="true"], [role="radiogroup"][aria-required="true"], fieldset[aria-required="true"]')) return true;
  if (!en) return false;
  if (en.getAttribute('aria-required') === 'true') return true;
  const lab = en.querySelector('.ashby-application-form-question-title, label, legend');
  if (en.querySelector('[class*="required-indicator"], .ashby-application-form-question-title .required')) return true;
  // the live form marks a required question only by a hashed class on its label (label._required_f7cvd_91)
  return !!(lab && /(^|\s)_?required[_\s-]/i.test(lab.getAttribute('class') || '')); }"""

# visible error messages inside the application form, each with its question's title. arg [root, onlyNew]
ERR_SEL = '.ashby-application-form-field-error, [class*="field-error"], [class*="form-error"], [class*="error-message"]'
ASHBY_ERRORS_JS = r"""([root, onlyNew]) => {""" + _H + r"""
  const out = [];
  for (const e of document.querySelectorAll('""" + ERR_SEL + r"""')) {
    if (!vis(e) || e.querySelector('[class*="error"]') || (root && !root.contains(e)) || (onlyNew && e.dataset.abSeen)) continue;
    const t = txt(e); if (!t || t.length > 300) continue;
    const en = e.closest(ENTRY) || (e.parentElement && e.parentElement.closest('[class*="question"], [class*="field"]'));
    const l = en && [...en.querySelectorAll(TITLE)].find(x => !x.contains(e) && !x.matches('[class*="error"]'));
    const lab = l ? clean(txt(l)) : '';
    out.push(lab && !t.toLowerCase().includes(lab.toLowerCase()) ? lab + ': ' + t : t);
  }
  return [...new Set(out)];
}"""

# before the submit click: errors / success panels already showing do not count as the outcome
MARK_JS = r"""() => {""" + _H + r"""
  for (const e of document.querySelectorAll('""" + ERR_SEL + ', ' + SUCCESS_SEL + r"""'))
    if (vis(e) && txt(e)) e.dataset.abSeen = '1'; else delete e.dataset.abSeen;
}"""

# Ashby's own success panel only (not any class containing "success": the autofill box shows one after parsing)
SUCCESS_JS = r"""() => {""" + _H + r"""
  for (const e of document.querySelectorAll('""" + SUCCESS_SEL + r"""'))
    if (vis(e) && !e.dataset.abSeen && txt(e)) return txt(e).slice(0, 200);
  return '';
}"""

AUTOFILL_STATE_JS = r"""(el, name) => { const box = el.parentElement.closest('""" + AUTOFILL_SEL + r"""') || el.parentElement;
  const t = box.innerText || '';
  return { files: el.files ? el.files.length : 0, done: t.includes(name) || /autofilled|parsed|review your/i.test(t),
           busy: !!box.querySelector('[aria-busy="true"], [class*="spinner"], [class*="loading"]') || /\b(parsing|uploading|processing)\b/i.test(t) }; }"""


def _clean(label: str) -> str:
    s = re.sub(r"\s*\*+\s*", " ", label or "")
    s = re.sub(r"\s*\((required|optional)\)\s*$", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


class Ashby(Greenhouse):
    name = "ashby"
    upload_first = True   # the "Autofill application" box parses the resume and prefills name / email / links; fills then overwrite

    @staticmethod
    def matches(url: str, ats: str) -> bool:
        return ats == "ashby" or "ashbyhq.com" in url

    # ------------------------------------------------------------------ urls
    @staticmethod
    def _ids(row: dict) -> tuple[str, str]:
        org, jid = "", ""
        m = re.match(r"^ab:(" + UUID + r")$", str(row.get("key") or "").strip())
        if m:
            jid = m.group(1)
        for u in (row.get("apply_url") or "", row.get("url") or ""):
            if not u:
                continue
            m = re.search(r"ashbyhq\.com/(?:embed/)?([^/?#]+)/(" + UUID + r")", u)
            if m:
                org, jid = org or m.group(1), jid or m.group(2)
            m = re.search(r"[?&]ashby_jid=(" + UUID + r")", u)   # Ashby embedded on the company's own site
            if m:
                jid = jid or m.group(1)
        return org or str(row.get("board") or "").strip(), jid.lower()

    def apply_url(self, row: dict) -> str:
        org, jid = self._ids(row)
        if not (org and jid):
            return row.get("apply_url") or row.get("url") or ""
        return f"https://jobs.ashbyhq.com/{org}/{jid}/application"   # the Application tab; the hosted URL also exists for embeds

    def _embed_url(self, row: dict) -> str:
        return ""   # no second form to fall back to

    # ------------------------------------------------------------------ open
    def _form(self, page):
        # The live application has no <form> element: the fields sit in div.ashby-application-form-container
        # (seen on jobs.ashbyhq.com in Dec 2026), so the container itself is the root when no form exists.
        for sel in FORM_SELS + ('.ashby-application-form-container', '[class*="ashby-application-form-container"]',
                                'div:has(> .ashby-application-form-section-container)'):
            loc = page.locator(sel)
            for i in range(min(loc.count(), 3)):
                if loc.nth(i).is_visible():
                    return loc.nth(i)
        return None

    def _goto(self, page, url: str) -> None:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        try:
            page.wait_for_selector(", ".join(FORM_SELS) + ", " + SUCCESS_SEL, state="attached", timeout=3000)
        except Exception:  # noqa: BLE001
            pass
        self._dismiss(page)

    def _title(self, page) -> str:
        for sel in TITLE_SELS:
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                t = " ".join(loc.first.inner_text().split())
                if t and not re.fullmatch(r"application|apply", t, re.I):
                    return t
        return re.sub(r"\s+[@|-]\s+.*$|^job application for\s+", "", page.title() or "", flags=re.I).strip()

    def _check(self, page) -> OpenResult:
        form = self._form(page)
        # an Ashby form (system fields / field entries) wins even when the job text says "applications are closed on ..."
        if form is not None and form.evaluate("f => !!f.querySelector('[id^=\"_systemfield_\"], .ashby-application-form-field-entry')"):
            return OpenResult(True, title=self._title(page))
        res = super()._check(page)
        if res.ok:
            return res
        body = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 20000)")
        if CLOSED2_RE.search(body):   # "no longer available" before "not found": the more specific closed wording
            return OpenResult(False, "closed")
        if NOT_FOUND2_RE.search(body):   # "The job you are looking for was not found" also matches the shared closed regex
            return OpenResult(False, "not_found")
        return res

    # ------------------------------------------------------------------ discovery
    def fields(self, page) -> list[Field]:
        root = self._form(page)
        if root is None:
            return []
        out = super().fields(page)
        for f in out:
            f.label = _clean(f.label)
            if not f.required:
                try:
                    f.required = bool(f.locator.first.evaluate(ENTRY_REQUIRED_JS))
                except Exception:  # noqa: BLE001
                    pass
        # the autofill box's own file input is not a question when the form has a separate Resume field
        files = [(f, f.locator.first.evaluate("(el, s) => !!el.closest(s)", AUTOFILL_SEL)) for f in out if f.kind == "file"]
        if any(not auto and re.search(r"resume|\bcv\b", f.id + " " + f.label, re.I) for f, auto in files):
            drop = {id(f) for f, auto in files if auto}
            out = [f for f in out if id(f) not in drop]
        seen = {f.raw.get("idx") for f in out}
        extra = []
        for d in root.evaluate(BTN_COMBO_JS, CTRL_SEL):
            if d["idx"] < 0 or d["idx"] in seen:
                continue
            loc = root.locator(f'[id="{d["id_attr"]}"]').first if d["id_attr"] else root.locator(CTRL_SEL).nth(d["idx"])
            d.update(_root=root, tag="button", type="button", kind="combobox", is_input=False, pos=d["idx"] + 1)
            f = Field(id=d["id"], label=d["label"], kind="combobox", required=bool(d["required"]), options=[],
                      section=d["section"], locator=loc, help=d["help"], raw=d)
            f.options = self._combo_options(page, loc)
            extra.append(f)
        for d in root.evaluate(YESNO_JS, CTRL_SEL):
            d.update(yesno=True, _root=root, tag="button", type="button")
            extra.append(Field(id=d["id"], label=d["label"], kind="radio", required=bool(d["required"]), options=list(d["options"]),
                               section=d["section"], locator=root.locator(f'[data-ab-yn="{d["id"]}"]'), help=d["help"], raw=d))
        extra.sort(key=lambda f: f.raw["pos"])
        merged = []
        for f in out:   # document order: an extra control goes before the first regular control that follows it
            while extra and extra[0].raw["pos"] <= f.raw.get("idx", -1):
                merged.append(extra.pop(0))
            merged.append(f)
        return merged + extra

    # ------------------------------------------------------------------ filling
    def _yesno_group(self, f: Field):
        root = f.raw["_root"]
        root.evaluate(YESNO_JS, CTRL_SEL)   # re-tag by question label: groups inserted / removed since fields() do not shift this one
        g = root.locator(f'[data-ab-yn="{f.id}"]')
        if g.count() != 1:
            raise RuntimeError(f"{f.label[:60]}: the Yes/No question is no longer on the page")
        return g

    def fill(self, page, f: Field, value) -> None:
        if not f.raw.get("yesno"):
            return super().fill(page, f, value)
        self._dismiss(page)
        btns = self._yesno_group(f).locator(":scope > button[aria-pressed]")
        texts = btns.evaluate_all("els => els.map(e => (e.innerText || e.textContent).replace(/\\s+/g, ' ').trim())")
        opt = match_option(value, texts)
        if not opt:
            raise RuntimeError(f"{f.label[:60]}: no Yes/No option matches the answer")
        target = btns.nth(texts.index(opt))
        if target.get_attribute("aria-pressed") != "true":
            self._click(page, target)
        # read back from a freshly located group: exactly the chosen button pressed
        state = self._yesno_group(f).locator(":scope > button[aria-pressed]").evaluate_all(
            "els => els.map(e => [(e.innerText || e.textContent).replace(/\\s+/g, ' ').trim(), e.getAttribute('aria-pressed') === 'true'])")
        if [t for t, p in state if p] != [opt]:
            raise RuntimeError(f"{f.label[:60]}: the Yes/No button did not take the pressed state")

    # ------------------------------------------------------------------ resume
    def upload_resume(self, page, path: str) -> None:
        """With both an "Autofill application" box and a separate Resume field: the autofill input first (it prefills the
        form, hence upload_first), then the Resume field itself. Otherwise the shared logic (resume input, never the cover letter)."""
        root = self._form(page)
        scope = root if root is not None else page
        inputs = scope.locator('input[type="file"]')
        idx = inputs.evaluate_all(r"""(els, s) => {
          const own = e => [e.id, e.name, e.getAttribute('aria-label') || ''].join(' ');
          const title = e => { const en = e.closest('.ashby-application-form-field-entry, [class*="field-entry"]');
            const l = (e.id && document.querySelector('label[for="' + CSS.escape(e.id) + '"]')) ||
                      (en && en.querySelector('.ashby-application-form-question-title, label, legend'));
            return l ? l.textContent : ''; };
          const rx = /resume|\bcv\b|curriculum/i, cover = /cover/i;
          const auto = els.findIndex(e => e.closest(s) && !cover.test(own(e)));
          const res = els.findIndex(e => !e.closest(s) && !cover.test(own(e) + ' ' + title(e)) && rx.test(own(e) + ' ' + title(e)));
          return [auto, res]; }""", AUTOFILL_SEL)
        auto, res = idx
        if auto < 0 or res < 0:
            return super().upload_resume(page, path)
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        box = inputs.nth(auto)
        box.set_input_files(path)
        end = time.time() + 8   # the parse is best effort: the Resume field below is what the form requires
        while time.time() < end:
            st = box.evaluate(AUTOFILL_STATE_JS, name)
            if not st["busy"] and (st["done"] or time.time() > end - 6):
                break
            page.wait_for_timeout(250)
        target = inputs.nth(res)
        blk = target.evaluate_handle(BLOCK_JS)
        handle = target.element_handle(timeout=5000)   # the element itself, in case the form replaces the input
        target.set_input_files(path)
        end = time.time() + 20
        while time.time() < end:
            try:
                st = handle.evaluate(UPLOAD_STATE_JS, name)
            except Exception:  # noqa: BLE001
                st = self._upload_state(page, blk, name)
            if not st["busy"] and (st["shown"] or (st["files"] and time.time() > end - 18)):
                return
            page.wait_for_timeout(250)
        raise RuntimeError("the resume upload did not show the file name on the page")

    # ------------------------------------------------------------------ errors, confirmation, submit
    def _errors(self, page, only_new: bool) -> list[str]:
        root = self._form(page)
        h = root.element_handle(timeout=3000) if root is not None else None
        out = list(page.evaluate(ASHBY_ERRORS_JS, [h, only_new]))   # per field entry, with the question title
        return [str(e)[:200] for e in out] or super()._errors(page, only_new)   # aria-invalid, alerts

    def validation_errors(self, page) -> list[str]:
        try:
            return self._errors(page, False)
        except Exception:  # noqa: BLE001
            return []

    def _confirmation(self, page) -> str:
        try:
            msg = page.evaluate(SUCCESS_JS)
        except Exception:  # noqa: BLE001
            msg = ""
        return msg or super()._confirmation(page)   # new "Thank you for applying" text / confirmation element

    def submit(self, page, dry_run: bool = False) -> SubmitResult:
        if not dry_run:
            try:
                page.evaluate(MARK_JS)   # errors / a success panel already showing are not this click's outcome
            except Exception:  # noqa: BLE001
                pass
        return super().submit(page, dry_run)

    def _submit_button(self, page, root):
        # The live page (Dec 2026) keeps "Submit Application" outside the form container, as a sibling; the Yes / No
        # answer options and "Upload file" are also <button type="submit">, so the text decides, page-wide.
        loc = page.locator('button.ashby-application-form-submit-button, button[class*="submitButton"], '
                           'button[class*="submit-button"], button[type="submit"]')
        fallback = None
        for i in range(loc.count()):
            b = loc.nth(i)
            try:
                if not b.is_visible():
                    continue
                text, cls = (b.inner_text() or "").strip(), (b.get_attribute("class") or "")
            except Exception:  # noqa: BLE001
                continue
            if re.search(r"yesno-option|upload|_option_", cls, re.I) or re.search(r"^(yes|no|upload)\b|cancel|log ?in|sign ?in", text, re.I):
                continue
            if re.search(r"submit", text, re.I) or re.search(r"submit-?button", cls, re.I):
                return b
            fallback = fallback or (b if re.search(r"apply", text, re.I) else None)
        return fallback or super()._submit_button(page, root)
