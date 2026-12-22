"""Greenhouse adapter: the hosted job board (job-boards.greenhouse.io, a React form with react-select
dropdowns) first, the legacy boards.greenhouse.io / embed form (plain selects, name-based ids) as a fallback.

Discovery is label-driven: every visible control inside the application form becomes a Field whose label is
the question text the applicant reads (label[for], wrapping label, aria-labelledby/aria-label, or the nearest
preceding label-like element in the question container). Nothing here decides what to answer.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import time
from urllib.parse import urlsplit

from .. import verify
from ..forms import is_no, is_yes, match_option, match_place, norm, parse_month_year
from .base import Adapter, Field, OpenResult, SubmitResult

# the same selector enumerates controls in JS (document order) and builds the nth() fallback locators in Python
CTRL_SEL = 'input, select, textarea, [role="combobox"]:not(input), button[aria-haspopup="listbox"]'
OPT_SEL = '[role="option"], .select__option'
FORM_SELS = ('form#application-form', 'form#application_form', '#application-form form', '#application_form form',
             '#application form', 'form[action*="job_app"]', 'form:has(input[type="file"])', 'form:has(#first_name)',
             'form:has(input[name*="first_name"])')
CLOSED_RE = re.compile(r"no longer (open|accepting|available|active)|job (you are looking for|you're looking for|posting) "
                       r"(is|has|was)|position has been (filled|closed)|this (job|posting|position) (is|has been) closed|"
                       r"applications? (are|is) (now )?closed", re.I)
NOT_FOUND_RE = re.compile(r"couldn'?t find|could not be found|page not found|not found|\b404\b|does not exist", re.I)
CONFIRM_RE = re.compile(r"thank you for applying|thanks for applying|your application (has been|was) (submitted|received)|"
                        r"application (has been )?(submitted|received) successfully|we have received your application|"
                        r"application submitted", re.I)

SCAN_JS = r"""(root, sel) => {
  const txt = e => (e ? (e.innerText ?? e.textContent) || '' : '').replace(/\s+/g, ' ').trim();
  const clean = s => s.replace(/\s*\*+\s*/g, ' ').replace(/\s*\((required|optional)\)\s*$/i, '').replace(/\s+/g, ' ').trim();
  const vis = e => !!e && e.type !== 'hidden' && !e.closest('[aria-hidden="true"]') && e.getClientRects().length > 0 &&
    e.checkVisibility({visibilityProperty: true}) && (r => (r.width > 0 || r.height > 0) && r.right + scrollX >= 0 && r.bottom + scrollY >= 0)(e.getBoundingClientRect());
  const visUp = (e, n) => { for (let i = 0; i <= n && e; i++, e = e.parentElement) if (vis(e)) return true; return false; };
  const labelFor = e => e.id ? root.querySelector('label[for="' + CSS.escape(e.id) + '"]') : null;
  const refs = (e, a) => (e.getAttribute(a) || '').split(/\s+/).map(i => document.getElementById(i)).filter(Boolean).map(txt).join(' ');
  const BAD = '[class*="error"], [role="alert"], [class*="help"], [class*="hint"], [class*="description"]';
  const LABELISH = 'label, legend, h1, h2, h3, h4, h5, h6, [class*="label" i], [class*="question-title" i], [class*="field-title" i], [class*="heading" i]';
  const before = (e, from) => {   // nearest preceding label-like element, searching outward from the control
    if (from !== e) {   // a group box: a plain text block right before it is its question (Ashby's "SMS" / "WhatsApp" consent rows)
      for (let p = e.previousElementSibling; p; p = p.previousElementSibling) {
        if (!vis(p)) continue; const t = txt(p); if (!t) continue;
        if (!p.matches(BAD) && !p.querySelector('input, select, textarea, button') && t.length <= 200) return t; break; } }
    for (let node = from.parentElement, d = 0; node && node !== root.parentElement && d < 6; node = node.parentElement, d++) {
      const c = [...node.querySelectorAll(LABELISH)].filter(x => !x.contains(e) && (x.compareDocumentPosition(e) & 4) &&
        !x.matches(BAD) && !x.querySelector('input, select, textarea, button') && !(x.parentElement && x.parentElement.closest('label')) && vis(x));
      if (c.length) return txt(c[c.length - 1]);
    }
    return '';
  };
  const CONT = '.input-wrapper, .textarea-wrapper, .select-wrapper, .file-upload, .checkbox-wrapper, .location-input, .date-wrapper, ' +
    '.field, .form-group, .form-field, fieldset, li, [class*="question"], [class*="field"], [class*="wrapper"], [class*="form-row"]';
  const heads = [...root.querySelectorAll('h1, h2, h3, h4, legend, [class*="section-header"], [class*="section-title"]')];
  const section = e => {
    const blk = e.closest('#eeoc, .eeoc, [id*="eeoc"], [class*="eeoc"], [class*="self-identification"], [id*="self_identification"], ' +
      '[id*="self-identification"], [class*="demographic"], [id*="demographic"]');
    const tag = s => /demographic/i.test(s) && !/eeo/i.test(s) ? 'demographic' : 'eeo';
    if (blk) return tag(blk.id + ' ' + blk.className);
    if (/(^|[_\[\s-])(gender|hispanic|race|ethnicity|veteran|disability)/i.test(e.id + ' ' + (e.name || ''))) return 'eeo';
    if (/^demographic/i.test(e.id)) return 'demographic';
    // preceding headings whose block encloses the control, nearest first; a legend (often the field's own question, or a
    // closed fieldset's) does not end the search, a real heading that is not an EEO one does
    const enc = heads.filter(x => (x.compareDocumentPosition(e) & 4) && x.parentElement && x.parentElement.contains(e)).reverse();
    for (const h of enc) { if (/self[- ]identification|equal employment|\beeo\b|demographic/i.test(txt(h))) return tag(txt(h)); if (h.tagName !== 'LEGEND') break; }
    return 'main';
  };
  const help = (e, cont) => {
    let t = refs(e, 'aria-describedby');
    if (!t && cont) { const h = [...cont.querySelectorAll('.helper-text, .help-text, .hint, small, [class*="help"], [class*="hint"], [class*="description"]')]
      .find(x => !x.matches('[class*="error"], [role="alert"]') && vis(x) && !x.contains(e)); t = h ? txt(h) : ''; }
    return t.slice(0, 300);
  };
  const optLabel = e => { const l = labelFor(e) || e.closest('label'); return clean(l ? txt(l) : (e.getAttribute('aria-label') || e.value || '')); };
  const name = e => { let lab = refs(e, 'aria-labelledby') || e.getAttribute('aria-label') || ''; let src = 'aria';
    if (!lab) { const l = labelFor(e) || e.closest('label'); if (l) { lab = txt(l); src = 'label'; } }
    if (!lab) { lab = before(e, e); src = 'before'; }
    if (!lab) { lab = e.getAttribute('placeholder') || ''; src = 'placeholder'; }
    return [clean(lab), src]; };
  // a group's own question heading: legend / label-like element that is not an option's label and holds no control
  const qhead = box => [...box.querySelectorAll('legend, [class*="label" i], [class*="question" i], [class*="title" i]')].find(x =>
    !x.querySelector('input, select, textarea') && !(x.parentElement && x.parentElement.closest('label')) && !(x.matches('label[for]') && box.querySelector('[id="' + CSS.escape(x.htmlFor) + '"]')) &&
    !x.matches('[class*="radio__label"], [class*="checkbox__label"], [class*="option"]')) || null;
  const isPlaceholder = o => o.value === '' || /^(-+|select(\.{3}|…)?|select (one|an option)|please (select|choose)|choose(\.{3}|…)?|choose one|pick one)$/i.test(txt(o));
  const slug = s => s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60);
  const all = [...root.querySelectorAll(sel)], out = [], groups = new Map();
  all.forEach((e, idx) => {
    const tag = e.tagName.toLowerCase(), type = (e.getAttribute('type') || (tag === 'input' ? 'text' : '')).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search', 'password'].includes(type) || e.disabled) return;
    if (e.closest('[role="search"], [role="listbox"], .select__menu, .grecaptcha-badge')) return;
    if (tag !== 'input' && tag !== 'select' && tag !== 'textarea' && e.querySelector('input, select, textarea')) return;
    const hiddenSelect = tag === 'select' && !vis(e) && vis(e.parentElement) &&
      (/select2|chosen|choices/i.test(e.className) || !!(e.nextElementSibling && /select2|chosen|choices/i.test(e.nextElementSibling.className)));
    if (!(type === 'file' ? visUp(e, 3) : hiddenSelect || vis(e))) return;
    const cont = e.closest(CONT) || e.parentElement;
    if (type === 'radio' || type === 'checkbox') {
      const GRP = 'fieldset, [role="group"], [role="radiogroup"], [class*="checkbox-group"], [class*="radio-group"], [class*="options"], ul, ol';
      let grp = e.closest(GRP);
      // a wrapper whose class says "...-group-option" (Ashby's live checkbox groups) is one option, not the group
      for (let k = 0; k < 4 && grp && /option(?!s)/i.test(String(grp.getAttribute('class') || '')); k++) {
        const up = grp.parentElement && grp.parentElement.closest(GRP); if (!up) break; grp = up; }
      let peers = grp ? [...grp.querySelectorAll('input[type="' + type + '"]')].filter(vis) : [];
      if (e.name && peers.some(x => x.name !== e.name) && peers.filter(x => x.name === e.name).length > 1) {
        // two radio groups in one list (Ashby's SMS and WhatsApp consent rows): a group is the controls that share a name
        peers = peers.filter(x => x.name === e.name);
        let bx = e.parentElement; while (bx && bx !== grp && !peers.every(q => bx.contains(q))) bx = bx.parentElement;
        grp = bx || grp; }
      const shared = e.name ? all.filter(x => x !== e && x.type === type && x.name === e.name && vis(x)) : [];
      const key = type + ':' + (peers.length > 1 ? 'g' + all.indexOf(peers[0]) : shared.length ? 'n' + e.name : 'i' + idx);
      let g = groups.get(key);
      if (!g) {
        const box = peers.length > 1 ? grp : (shared.length ? (cont && cont.contains(shared[0]) ? cont : e.parentElement) : cont);
        const [lab, src] = name(e);
        const single = peers.length <= 1 && !shared.length;
        let qlab = single ? lab : (box ? before(box, box.firstElementChild || box) : '');
        const named = !single && box ? clean(refs(box, 'aria-labelledby') || box.getAttribute('aria-label') || '') : '';
        if (named) qlab = named;   // role=radiogroup/group named by aria-labelledby or aria-label
        else if (!single && box) { const lg = qhead(box); if (lg) qlab = clean(txt(lg)); }
        if (!single && !qlab) qlab = lab;
        g = { idx, id_attr: e.id || '', name: e.name || '', tag, type, kind: single ? 'checkbox' : (type === 'radio' ? 'radio' : 'multiselect'),
              id: (e.name || '').replace(/\[\]$/, '') || e.id || slug(qlab), label: qlab, label_src: src,
              required: e.required || e.getAttribute('aria-required') === 'true' || /\*/.test(single ? (labelFor(e) || e.closest('label') || {innerText: ''}).innerText || '' : (box ? (refs(box, 'aria-labelledby') || txt(qhead(box))) : '')) ||
                        !!(box && (/(^|\s)required(\s|$)/.test(box.className) || box.getAttribute('aria-required') === 'true')),
              options: [], idxs: [], opt_ids: [], section: section(e), help: help(e, box || cont), multi: false };
        if (!single) g.id = g.name.replace(/\[\]$/, '') || (box && box.id) || slug(qlab);
        groups.set(key, g); out.push(g);
      }
      if (g.kind !== 'checkbox') g.options.push(optLabel(e)); g.idxs.push(idx); g.opt_ids.push(e.id || '');
      if (e.required || e.getAttribute('aria-required') === 'true') g.required = true;
      return;
    }
    const [lab, src] = name(e);
    const labelEl = labelFor(e) || e.closest('label');
    let kind = 'text', options = [], multi = false;
    if (tag === 'select') { kind = 'select'; options = [...e.options].filter(o => !isPlaceholder(o)).map(txt).filter(Boolean); multi = e.multiple; }
    else if (tag === 'textarea') kind = 'textarea';
    else if (tag !== 'input' || e.getAttribute('role') === 'combobox' || e.hasAttribute('aria-haspopup') || e.getAttribute('aria-autocomplete') === 'list' ||
             e.closest('.select__control, [class*="__control"]')) {
      kind = 'combobox';
      multi = !!e.closest('[class*="is-multi"], [aria-multiselectable="true"]');
    }
    else if (type === 'file') kind = 'file';
    else if (['email', 'tel', 'number', 'date'].includes(type)) kind = type;
    else if (type === 'month' || type === 'week' || type === 'datetime-local') kind = 'date';
    // honeypots: a text control a person cannot see (sr-only clip / 1px box) or one that says to leave it blank
    const tiny = x => { const r = x.getBoundingClientRect(); return r.width <= 1 && r.height <= 1; };
    const clipped = x => { for (let i = 0; x && x !== root && i < 5; x = x.parentElement, i++) { const s = getComputedStyle(x);
      if (tiny(x) || /^rect\(0(px)?,? 0(px)?,? 0(px)?,? 0(px)?\)$/.test(s.clip) || /inset\(50%\)/.test(s.clipPath)) return true; } return false; };
    if (['text', 'email', 'tel', 'number', 'textarea'].includes(kind) &&
        (clipped(e) || /^(please )?(leave|keep) (this )?(field |input )?(blank|empty)|do not (fill|enter|complete) (this|in)/i.test(lab))) return;
    let label = lab;
    const m = /^(start|end)[-_]?(month|year)/i.exec(e.id || e.name || '');
    if (m && (!label || src === 'placeholder' || /^(mm|yyyy|start date|end date)$/i.test(label))) label = m[1][0].toUpperCase() + m[1].slice(1).toLowerCase() + ' Date ' + m[2][0].toUpperCase() + m[2].slice(1).toLowerCase();
    if (!label) label = (e.name || e.id || '').replace(/[_\[\]-]+/g, ' ').trim();
    const required = e.required || e.getAttribute('aria-required') === 'true' || /\*/.test(labelEl ? txt(labelEl) : '') ||
      (src === 'aria' && /\*/.test(refs(e, 'aria-labelledby'))) ||
      !!(cont && cont !== root && (/(^|\s)required(\s|$)/.test(cont.className) || (src === 'before' && cont.querySelector('.required, .asterisk, .required-label, [class*="required"]'))));
    out.push({ idx, id_attr: e.id || '', name: e.name || '', tag, type, kind, id: e.id || e.name || slug(label), label, label_src: src, required,
               options, section: section(e), help: help(e, cont), multi, hidden_select: hiddenSelect, is_input: tag === 'input',
               placeholder: e.getAttribute('placeholder') || '' });
  });
  return out;
}"""

CAPTCHA_JS = r"""() => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true}) && !e.closest('.grecaptcha-badge, [aria-hidden="true"]');
  const big = e => { const r = e.getBoundingClientRect(); return r.width >= 40 && r.height >= 40 && r.right + scrollX > 0 && r.bottom + scrollY > 0; };
  for (const f of document.querySelectorAll('iframe')) {
    const s = ((f.getAttribute('src') || '') + ' ' + (f.title || '')).toLowerCase();
    if (/recaptcha|hcaptcha|turnstile|challenges\.cloudflare/.test(s) && vis(f) && big(f)) return 'challenge frame';
  }
  for (const w of document.querySelectorAll('.g-recaptcha, .h-captcha, .cf-turnstile, [data-sitekey]'))
    if ((w.getAttribute('data-size') || '') !== 'invisible' && vis(w) && big(w)) return 'captcha widget';
  const t = (document.body.innerText || '').toLowerCase();
  if (/verify (that )?you are (a )?human|i'?m not a robot|are you a robot/.test(t)) return 'challenge text';
  const c = [...document.querySelectorAll('[class*="captcha"], [id*="captcha"], [class*="challenge"]')].find(e => vis(e) && big(e));
  if (c && /security check|verify/i.test(c.innerText || '')) return 'security check';
  return '';
}"""

# Greenhouse, Dec 2026: the first press of "Submit application" shows "A verification code was sent to <email>. To
# submit your application, enter the 8-character code to confirm you're a human" and eight boxes; the boxes are
# marked data-gh-code-box so the Python side can type into them in order.
VERIFY_JS = r"""() => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const body = (document.body.innerText || '').replace(/\s+/g, ' ');
  const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
  const m = body.match(/verification code (was|has been) (sent|e-?mailed) to/i) || body.match(/enter the (\d+)[- ]?(character|digit) code/i);
  if (!m) return null;
  const len = (body.match(/(\d+)[- ]?(character|digit) code/i) || [])[1];
  const ins = [...document.querySelectorAll('input')].filter(i => vis(i) && !['hidden', 'file', 'checkbox', 'radio', 'submit', 'button'].includes(i.type));
  const boxes = ins.filter(i => i.maxLength === 1 || (i.getAttribute('autocomplete') || '') === 'one-time-code' ||
                               /code|otp|verif|security/i.test((i.id || '') + ' ' + (i.name || '') + ' ' + (i.getAttribute('aria-label') || '') + ' ' + (i.placeholder || '')));
  document.querySelectorAll('[data-gh-code-box]').forEach(e => e.removeAttribute('data-gh-code-box'));
  boxes.forEach((b, i) => b.setAttribute('data-gh-code-box', String(i)));
  const at = body.search(/verification code (was|has been) (sent|e-?mailed) to/i);
  const after = at >= 0 ? body.slice(at, at + 160) : '';
  const em = after.match(EMAIL);   // the applicant's address in that sentence, never an address from the job description
  return {email: em ? em[0] : '', boxes: boxes.length, length: len ? parseInt(len, 10) : 8};
}"""

ERRORS_JS = r"""(arg) => {   // arg [formRoot, onlyNew]; no arg (subclasses): the whole document, as before
  const [root, onlyNew] = arg || [null, false];
  // visible error messages inside the application form (or outside every form), each with its question's label
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const txt = e => ((e.innerText ?? e.textContent) || '').replace(/\s+/g, ' ').trim();
  const clean = s => s.replace(/\s*\*+\s*/g, ' ').replace(/\s+/g, ' ').trim();
  const CTL = 'input:not([type="hidden"]):not([type="submit"]):not([type="button"]), select, textarea, [role="combobox"]';
  const refs = (e, a) => (e.getAttribute(a) || '').split(/\s+/).map(i => document.getElementById(i)).filter(Boolean).map(txt).join(' ');
  const mine = e => !arg || (root ? root.contains(e) : !e.closest('form, [role="search"]'));
  const labelOf = c => {
    const g = (c.type === 'radio' || c.type === 'checkbox') && c.closest('[role="radiogroup"], [role="group"], fieldset');
    if (g) { const t = refs(g, 'aria-labelledby') || g.getAttribute('aria-label') || txt(g.querySelector('legend')); if (t) return clean(t); }
    const l = (c.id && document.querySelector('label[for="' + CSS.escape(c.id) + '"]')) || c.closest('label');
    const t = refs(c, 'aria-labelledby') || (l && txt(l)) || c.getAttribute('aria-label') || '';
    if (t) return clean(t);
    const w = c.parentElement && c.parentElement.closest('.field, .input-wrapper, .select-shell, .date-wrapper, fieldset, li');
    const h = w && w.querySelector('label, legend, [class*="label"], [class*="title"]');
    return clean(h ? txt(h) : (c.name || c.id || ''));
  };
  const ctlFor = e => {   // aria-describedby / aria-errormessage link first, then the nearest ancestor holding one question
    if (e.id) { const c = document.querySelector('[aria-describedby~="' + CSS.escape(e.id) + '"], [aria-errormessage="' + CSS.escape(e.id) + '"]'); if (c) return c; }
    for (let n = e.parentElement, d = 0; n && d < 5 && n !== root && n.tagName !== 'FORM'; n = n.parentElement, d++) {
      const cs = [...n.querySelectorAll(CTL)];
      if (!cs.length) continue;
      const names = new Set(cs.map(c => c.name || c.id));
      return names.size <= 2 ? cs[0] : null;
    }
    return null;
  };
  const out = [];
  const SEL = '[role="alert"], .field-error, .field-error-msg, .error, .error-message, .errors, .validation-error, .invalid-feedback, ' +
    '[class*="error-text"], [class*="errorMessage"], [class*="helper-text--error"], [class*="error-msg"], [aria-live="assertive"]';
  for (const e of document.querySelectorAll(SEL)) {
    if (!vis(e) || e.querySelector(SEL) || !mine(e) || (onlyNew && e.dataset.ghSeen)) continue;
    const t = txt(e); if (!t || t.length > 300) continue;
    const ctl = ctlFor(e), lab = ctl ? labelOf(ctl) : '';
    out.push(lab && !t.toLowerCase().includes(lab.toLowerCase()) ? lab + ': ' + t : t);
  }
  for (const c of document.querySelectorAll('[aria-invalid="true"]')) {
    if ((c.type !== 'file' && !vis(c)) || !mine(c) || (onlyNew && c.dataset.ghSeen)) continue;
    const lab = labelOf(c);
    if (lab && !out.some(o => o.toLowerCase().startsWith(lab.toLowerCase()))) out.push(lab + ': invalid');
  }
  return [...new Set(out)];
}"""

# marks what is on the page before the submit click, so only new errors / new confirmation text count afterwards
OPTS_JS = """els => els.filter(e => e.getClientRects().length && e.checkVisibility() && !e.closest('#onetrust-consent-sdk, [id*="cookie"]'))
  .map(e => (e.innerText || e.textContent).replace(/\\s+/g, ' ').trim())"""

UPLOAD_STATE_JS = r"""(el, name) => {
  let blk = el.parentElement;   // the smallest block around the input that shows a file name / status, at most 4 levels up
  for (let n = el.parentElement, d = 0; n && d < 4 && n.tagName !== 'FORM'; n = n.parentElement, d++) {
    if (n.querySelectorAll('input[type="file"]').length > 1) break;
    blk = n; if ((n.innerText || '').includes(name)) break;
  }
  const t = blk.innerText || '';
  return { files: el.files ? el.files.length : 0, shown: t.includes(name) || t.includes(name.slice(0, 24)),
           busy: !!blk.querySelector('[aria-busy="true"], [class*="uploading"], [class*="is-loading"]') || /\buploading\b|\bprocessing\b/i.test(t) };
}"""

BLOCK_JS = r"""el => {   // the block around a file input (same walk as UPLOAD_STATE_JS); it outlives the input on the live form
  let blk = el.parentElement;
  for (let n = el.parentElement, d = 0; n && d < 4 && n.tagName !== 'FORM'; n = n.parentElement, d++) {
    if (n.querySelectorAll('input[type="file"]').length > 1) break;
    blk = n; }
  return blk;
}"""

BLOCK_STATE_JS = r"""(blk, name) => {
  const t = blk.innerText || '', inp = blk.querySelector('input[type="file"]');
  return { files: inp && inp.files ? inp.files.length : 0, shown: t.includes(name) || t.includes(name.slice(0, 24)),
           busy: !!blk.querySelector('[aria-busy="true"], [class*="uploading"], [class*="is-loading"]') || /\buploading\b|\bprocessing\b/i.test(t) };
}"""

MARK_JS = r"""(re) => {
  const sel = '[role="alert"], .field-error, .field-error-msg, .error, .error-message, .errors, .validation-error, .invalid-feedback, ' +
    '[class*="error-text"], [class*="errorMessage"], [class*="helper-text--error"], [class*="error-msg"], [aria-live="assertive"], [aria-invalid="true"], ' +
    '#application_confirmation, .application-confirmation, [id*="confirmation"], [class*="confirmation"], [class*="thank"], [id*="thank"]';
  for (const e of document.querySelectorAll(sel))   // only what is visible now: hidden error slots shown later are new
    if (e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true}) && (e.matches('[aria-invalid="true"]') || (e.innerText || '').trim())) e.dataset.ghSeen = '1';
    else delete e.dataset.ghSeen;
  return ((document.body.innerText || '').match(new RegExp(re, 'gi')) || []).length;
}"""


COOKIE_JS = r"""() => {
  const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
  const boxes = [...document.querySelectorAll('[id*="onetrust-banner"], [id*="cookie"], [class*="cookie"], [id*="consent"], [class*="consent"], [id*="CybotCookiebot"], [role="dialog"]')]
    .filter(b => vis(b) && /cookie|consent/i.test(b.innerText || ''));
  for (const b of boxes) {
    const btn = [...b.querySelectorAll('button, [role="button"], a.btn')].find(x => vis(x) && /^((accept|allow)( all)?( cookies)?|ok(ay)?|got it|i agree|agree|i accept|(accept|allow)( all)?( cookies)? ?(and|&) ?(close|continue))$/i.test((x.innerText || '').trim()));
    if (btn) { btn.click(); return true; }
  }
  return false;
}"""


def _iso_date(value: str, month_only: bool = False) -> str:
    v = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%Y/%m/%d"):
        try:
            d = dt.datetime.strptime(v, fmt).date()
            return d.strftime("%Y-%m") if month_only else d.isoformat()
        except ValueError:
            continue
    my = parse_month_year(v)
    if my:
        return f"{my[1]:04d}-{my[0]:02d}" if month_only else f"{my[1]:04d}-{my[0]:02d}-01"
    return v


def log_note(msg: str) -> None:
    print(msg, flush=True)


class Greenhouse(Adapter):
    name = "greenhouse"
    upload_first = False   # the new form has "Enter manually", it does not autofill from the resume: fill, then upload

    @staticmethod
    def matches(url: str, ats: str) -> bool:
        return ats == "greenhouse" or "greenhouse.io" in url or "gh_jid=" in url

    # ------------------------------------------------------------------ urls
    @staticmethod
    def _ids(row: dict) -> tuple[str, str, bool]:
        board, jid, eu = "", "", False
        m = re.match(r"^gh:(\d+)$", str(row.get("key") or "").strip())
        if m:
            jid = m.group(1)
        for u in (row.get("apply_url") or "", row.get("url") or ""):
            if not u:
                continue
            eu = eu or ".eu.greenhouse.io" in u
            m = re.search(r"greenhouse\.io/([^/?#]+)/jobs/(\d+)", u)
            if m:
                board, jid = board or m.group(1), jid or m.group(2)
            m = re.search(r"embed/job_(?:app|board)\?(?:[^#]*&)?for=([^&#]+)", u)
            if m:
                board = board or m.group(1)
            m = re.search(r"[?&](?:token|gh_jid)=(\d+)", u)
            if m:
                jid = jid or m.group(1)
        return board or str(row.get("board") or "").strip(), jid, eu

    def apply_url(self, row: dict) -> str:
        board, jid, eu = self._ids(row)
        if not (board and jid):
            return row.get("apply_url") or row.get("url") or ""
        return f"https://job-boards{'.eu' if eu else ''}.greenhouse.io/{board}/jobs/{jid}"

    def _embed_url(self, row: dict) -> str:
        board, jid, eu = self._ids(row)
        return f"https://boards{'.eu' if eu else ''}.greenhouse.io/embed/job_app?for={board}&token={jid}" if board and jid else ""

    # ------------------------------------------------------------------ open
    def _form(self, page):
        for sel in FORM_SELS:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 3)):
                if loc.nth(i).is_visible():
                    return loc.nth(i)
        return None

    def _goto(self, page, url: str) -> None:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        for state, t in (("networkidle", 8000),):
            try:
                page.wait_for_load_state(state, timeout=t)
            except Exception:  # noqa: BLE001
                pass
        try:
            page.wait_for_selector(", ".join(FORM_SELS[:6]) + ", input[type='file']", state="attached", timeout=6000)
        except Exception:  # noqa: BLE001
            pass
        self._dismiss(page)

    @staticmethod
    def _dismiss(page) -> bool:
        """Accept a cookie banner if one is showing (it can appear late, after open())."""
        try:
            return bool(page.evaluate(COOKIE_JS))
        except Exception:  # noqa: BLE001
            return False

    def _click(self, page, loc, timeout: int = 5000) -> None:
        """Click; when something (a late cookie banner) covers the target, dismiss it and try once more."""
        try:
            loc.click(timeout=timeout)
        except Exception:  # noqa: BLE001
            if not self._dismiss(page):
                raise
            page.wait_for_timeout(300)
            loc.click(timeout=timeout)

    def _title(self, page) -> str:
        m = re.match(r"^job application for\s+(.+?)\s+at\s+", page.title() or "", re.I)
        for sel in ("h1.section-header", ".job__header h1", ".job__title h1", "#header h1", "h1.app-title", ".app-title", "h1"):
            if sel == "h1" and m:   # company career sites: the first h1 is often the brand, the page title names the job
                return m.group(1).strip()
            loc = page.locator(sel)
            if loc.count() and loc.first.is_visible():
                t = " ".join(loc.first.inner_text().split())
                if t:
                    return t
        return re.sub(r"^job application for\s+(.+?)(\s+at\s+.+)?$", r"\1", page.title() or "", flags=re.I).strip()

    def _check(self, page) -> OpenResult:
        form = self._form(page)
        body = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 20000)")
        # a closed posting can keep another form with a file input (talent community): only a real application form wins
        if form is not None and (not CLOSED_RE.search(body) or form.evaluate(
                "f => !!f.querySelector('#first_name, input[name*=\"first_name\"], #last_name, input[name*=\"last_name\"]')")):
            return OpenResult(True, title=self._title(page))
        if CLOSED_RE.search(body):
            return OpenResult(False, "closed")
        if NOT_FOUND_RE.search(body):
            return OpenResult(False, "not_found")
        return OpenResult(False, "no_form")

    def open(self, page, row: dict) -> OpenResult:
        self._row = row
        url = self.apply_url(row)
        if not url:
            return OpenResult(False, "no_form")
        self._goto(page, url)
        res = self._check(page)
        alt = self._embed_url(row)
        if not res.ok and res.reason == "no_form" and alt and alt != url:   # older boards: only the embed form exists
            self._goto(page, alt)
            res2 = self._check(page)
            return res2 if res2.ok or res2.reason != "no_form" else res
        return res

    # ------------------------------------------------------------------ discovery
    def fields(self, page) -> list[Field]:
        root = self._form(page)
        if root is None:
            return []
        self._dismiss(page)
        out = []
        for d in root.evaluate(SCAN_JS, CTRL_SEL):
            d["_root"] = root
            loc = root.locator(f'[id="{d["id_attr"]}"]').first if d.get("id_attr") else root.locator(CTRL_SEL).nth(d["idx"])
            if d.get("idxs") and d["name"]:
                loc = root.locator(f'input[type="{d["type"]}"][name="{d["name"]}"]')
            f = Field(id=d["id"], label=d["label"], kind=d["kind"], required=bool(d["required"]), options=list(d["options"]),
                      section=d["section"], locator=loc, help=d.get("help") or "", raw=d)
            if f.kind == "combobox":
                f.options = self._combo_options(page, loc)
                if d.get("multi"):
                    f.kind, d["combo"] = "multiselect", True
            elif f.kind == "select" and d.get("multi"):
                f.kind = "multiselect"
            out.append(f)
        return out

    def _menu_options(self, page, timeout_ms: int) -> list[str]:
        end = time.time() + timeout_ms / 1000
        while True:
            texts = page.locator(OPT_SEL).evaluate_all(OPTS_JS)
            texts = list(dict.fromkeys(t for t in texts if t))
            if texts or time.time() > end:
                return texts
            page.wait_for_timeout(100)

    def _stable_options(self, page, timeout_ms: int) -> list[str]:
        """Options once the list stops changing (a typeahead re-renders after each keystroke)."""
        end = time.time() + timeout_ms / 1000
        last = self._menu_options(page, timeout_ms)
        while time.time() < end:
            page.wait_for_timeout(350)
            cur = self._menu_options(page, 0)
            if cur == last:
                return cur
            last = cur
        return last

    def _close_menu(self, page, loc) -> None:
        try:
            page.keyboard.press("Escape")
            if self._menu_options(page, 0):
                loc.blur()
        except Exception:  # noqa: BLE001
            pass

    def _combo_options(self, page, loc) -> list[str]:
        try:
            loc.click(timeout=4000)
            return self._menu_options(page, 1500)
        except Exception:  # noqa: BLE001
            return []
        finally:
            self._close_menu(page, loc)

    # ------------------------------------------------------------------ filling
    def fill(self, page, f: Field, value) -> None:
        kind, loc = f.kind, f.locator
        self._dismiss(page)   # a cookie banner that showed up after open() would swallow every click
        if kind in ("text", "email", "tel", "textarea", "number"):
            self._fill_text(f, str(value))
        elif kind == "date":
            t = f.raw.get("type", "")
            self._fill_text(f, _iso_date(value, t == "month") if t in ("date", "month") else str(value))
        elif kind == "select":
            self._fill_select(f, value)
        elif kind == "combobox":
            self._fill_combo(page, f, value)
        elif kind == "multiselect":
            vals = list(value) if isinstance(value, (list, tuple, set)) else [value]
            if f.raw.get("combo"):
                for v in vals:
                    self._fill_combo(page, f, v, multi=True)
            elif f.raw.get("tag") == "select":
                self._fill_select(f, vals)
            else:
                self._fill_checks(page, f, vals)
        elif kind == "radio":
            opt = match_option(value, f.options)
            if not opt:
                raise RuntimeError(f"{f.label[:60]}: no radio option matches the answer")
            box = self._group_box(f, f.options.index(opt))
            self._set_checked(page, box, True)
        elif kind == "checkbox":
            want = value if isinstance(value, bool) else (True if is_yes(value) else False if is_no(value) else bool(value))
            self._set_checked(page, loc, want)
        elif kind == "file":
            raise RuntimeError("file fields are filled by upload_resume")
        else:
            raise RuntimeError(f"unknown field kind {kind}")

    @staticmethod
    def _fill_text(f: Field, text: str) -> None:
        loc = f.locator

        def same(got: str, want: str) -> bool:
            if got == want:
                return True
            if f.kind == "tel" and re.sub(r"\D", "", got) == re.sub(r"\D", "", want):
                return True
            # a form that tidies spaces or line endings as you type still holds the same answer
            return re.sub(r"\s+", " ", got).strip() == re.sub(r"\s+", " ", want).strip()

        # A box with a character limit: cut the answer at the last whole word that fits, so the form keeps a
        # readable answer instead of rejecting it (only free-text answers are ever that long).
        try:
            limit = int(loc.get_attribute("maxlength") or 0)
        except (TypeError, ValueError):
            limit = 0
        if limit > 0 and len(text) > limit and (f.kind == "textarea" or len(text.split()) >= 8):
            cut = text[:limit]
            text = cut.rsplit(" ", 1)[0].rstrip(" ,;:") if " " in cut else cut
        loc.fill("")
        loc.fill(text)
        if same(loc.input_value(), text):
            return
        # Some forms only keep what arrives as key presses (a controlled input that resets a pasted value):
        # type it character by character once, then check again.
        try:
            loc.fill("")
            loc.press_sequentially(text, delay=12)
            loc.page.wait_for_timeout(200)
        except Exception:  # noqa: BLE001
            pass
        if not same(loc.input_value(), text):
            raise RuntimeError(f"{f.label[:60]}: the typed value did not stick")

    @staticmethod
    def _fill_select(f: Field, value) -> None:
        vals = value if isinstance(value, list) else [value]
        picks = [match_option(v, f.options) for v in vals]
        if not all(picks):
            raise RuntimeError(f"{f.label[:60]}: no option matches the answer")
        f.locator.select_option(label=picks, force=bool(f.raw.get("hidden_select")))
        if f.raw.get("hidden_select"):
            f.locator.dispatch_event("change")
        got = f.locator.evaluate("el => [...el.selectedOptions].map(o => o.text.trim())")
        if sorted(got) != sorted(picks):
            raise RuntimeError(f"{f.label[:60]}: the option was not selected")

    def _click_option(self, page, text: str) -> bool:
        """Click the visible option whose text is `text`; retried while the list re-renders. False when it is gone."""
        loc = page.locator(OPT_SEL)
        for _ in range(6):
            i = loc.evaluate_all("(els, t) => { const n = s => s.replace(/\\s+/g, ' ').trim(); "
                                 "return els.findIndex(e => e.getClientRects().length && !e.closest('#onetrust-consent-sdk, [id*=\"cookie\"]') && "
                                 "n(e.innerText || e.textContent) === n(t)); }", text)
            if i >= 0:
                try:
                    loc.nth(i).click(timeout=2000)
                    return True
                except Exception:  # noqa: BLE001  (detached by a re-render between the lookup and the click)
                    pass
            page.wait_for_timeout(250)
        return False

    def _try_type(self, page, f: Field, typed: str, value) -> str | None:
        """Type into an open combobox, pick the best option. None when the list offers nothing usable."""
        if f.raw.get("is_input"):
            f.locator.fill("")
            f.locator.press_sequentially(typed, delay=20)
        for _ in range(3):
            opts = self._stable_options(page, 8000)   # the live location field fetches its suggestions from a geocoder; GitHub's runners are slow
            if not opts and f.raw.get('is_input'):
                page.wait_for_timeout(1500)
                f.locator.press('End'); f.locator.press('Backspace'); f.locator.press_sequentially(typed[-1], delay=50)   # nudge the typeahead once more
                opts = self._stable_options(page, 8000)
            pick = (match_option(value, opts) or match_option(typed, opts) or match_place(str(value), opts)) if opts else None
            if not pick:
                return None
            if self._click_option(page, pick) is not False:   # subclasses' versions return None and raise on failure
                return pick
        return None

    def _fill_combo(self, page, f: Field, value, multi: bool = False) -> None:
        loc = f.locator
        want = match_option(value, f.options) if f.options else None
        typed = want or str(value).strip()
        self._click(page, loc)
        pick = self._try_type(page, f, typed, value)
        if not pick and ("," in typed or " " in typed):
            # the typeahead offered nothing for the whole value ("Austin, TX" gets nothing from the geocoder, "Austin"
            # gets "Austin, Texas, United States"): the part before the comma, else the first word
            shorter = typed.split(",")[0].strip() if "," in typed else typed.split()[0]
            if shorter and shorter != typed:
                pick = self._try_type(page, f, shorter, value)
            # a school or employer list that names it differently ("Wilfrid Laurier" for "Wilfrid Laurier University"):
            # the name without the generic words, then its first two words. The pick must still match the answer.
            if not pick and "," not in typed:
                core = re.sub(r"\b(the|university|college|of|inc\.?|llc|ltd\.?|corp\.?|corporation|company)\b", " ", typed, flags=re.I)
                core = re.sub(r"\s+", " ", core).strip()
                for attempt in (core, " ".join(typed.split()[:2])):
                    if not pick and attempt and attempt not in (typed, shorter) and len(attempt) >= 3:
                        pick = self._try_type(page, f, attempt, value)
        if not pick:
            self._close_menu(page, loc)
            raise RuntimeError(f"{f.label[:60]}: the dropdown offered no option for the answer")
        if multi:
            self._close_menu(page, loc)
        shown = loc.evaluate("""el => { const c = el.closest('.select__control, [class*="__control"], [class*="control"]') || el.parentElement;
            const p = [...(c || el).querySelectorAll('[class*="single-value"], [class*="multi-value__label"], [class*="selected-value"], [aria-selected="true"]')]
              .map(x => x.textContent.trim()).filter(Boolean);
            return p.length ? p : [(el.value || el.textContent || '').trim()]; }""")
        def short(x):   # the live phone-country picker shows "+1" for the option "Canada +1"
            nx, npk = norm(x), norm(pick)
            return bool(nx) and (npk in nx or nx in npk or any(len(w) >= 2 and w in npk for w in nx.split()))
        ok = any(norm(pick) == norm(x) for x in shown) if multi else any(short(x) for x in shown)
        for _ in range(4):   # a control that shows the choice a moment after the click (a slow re-render)
            if ok:
                break
            page.wait_for_timeout(400)
            shown = self._shown_values(loc)
            ok = any(norm(pick) == norm(x) for x in shown) if multi else any(short(x) for x in shown)
        if not ok:
            raise RuntimeError(f"{f.label[:60]}: the chosen option is not shown in the control")

    @staticmethod
    def _shown_values(loc) -> list[str]:
        """What the control shows as chosen: the rendered value, the input's own value, and a hidden input that
        carries the choice for the form (some typeaheads render the place only there)."""
        try:
            return loc.evaluate("""el => { const c = el.closest('.select__control, [class*="__control"], [class*="control"]') || el.parentElement;
                const box = el.closest('.field, .select, [class*="field"], [class*="question"]') || c || el.parentElement;
                const p = [...(c || el).querySelectorAll('[class*="single-value"], [class*="multi-value__label"], [class*="selected-value"], [aria-selected="true"]')]
                  .map(x => x.textContent.trim());
                p.push((el.value || '').trim(), (el.getAttribute('data-selected') || '').trim());
                if (box) [...box.querySelectorAll('input[type=hidden]')].forEach(h => p.push((h.value || '').trim()));
                return p.filter(Boolean); }""") or []
        except Exception:  # noqa: BLE001
            return []

    def _group_box(self, f: Field, i: int):
        d = f.raw
        return d["_root"].locator(f'[id="{d["opt_ids"][i]}"]').first if d["opt_ids"][i] else d["_root"].locator(CTRL_SEL).nth(d["idxs"][i])

    def _fill_checks(self, page, f: Field, vals: list) -> None:
        want = {match_option(v, f.options) for v in vals} - {None}
        if not want:
            raise RuntimeError(f"{f.label[:60]}: no checkbox option matches the answer")
        for i, label in enumerate(f.options):
            self._set_checked(page, self._group_box(f, i), label in want)

    @staticmethod
    def _set_checked(page, box, state: bool) -> None:
        if box.is_checked() != state:
            try:
                box.set_checked(state, timeout=3000)
            except Exception:  # noqa: BLE001  (custom-styled box: click its label instead)
                bid = box.get_attribute("id")
                lab = page.locator(f'label[for="{bid}"]') if bid else box.locator("xpath=ancestor::label[1]")
                self._click(page, lab.first)
        if box.is_checked() != state:
            raise RuntimeError("the checkbox did not take the wanted state")

    # ------------------------------------------------------------------ resume
    def upload_resume(self, page, path: str) -> None:
        root = self._form(page)
        scope = root if root is not None else page
        inputs = scope.locator('input[type="file"]')
        chosen = None
        descs = [inputs.nth(i).evaluate("""el => [el.id, el.name, el.getAttribute('aria-label') || '',
                 (el.getAttribute('aria-labelledby') || '').split(/\\s+/).map(i => document.getElementById(i)).filter(Boolean).map(x => x.textContent).join(' '), '|',
                 ((el.parentElement.closest('[class*="upload"], [class*="file"], [class*="resume"], [class*="attach"], fieldset, li, .field') || el.parentElement).innerText || '').slice(0, 300)]
                 .join(' ').toLowerCase()""") for i in range(inputs.count())]
        for i, d in enumerate(descs):   # id/name first, then the block's text; never the cover letter
            own, block = d.split("|", 1)
            if re.search(r"resume|\bcv\b|curriculum", own) and "cover" not in own:
                chosen = i
                break
        if chosen is None:
            cands = [i for i, d in enumerate(descs) if "cover" not in d.split("|", 1)[0] and re.search(r"resume|\bcv\b|curriculum", d) and "cover" not in d.split("|", 1)[1]]
            cands = cands or [i for i, d in enumerate(descs) if "cover" not in d]
            if len(cands) >= 1:
                chosen = cands[0]
        blk = handle = None
        if chosen is not None:
            try:   # the live Greenhouse form swaps the input for the file name once attached: keep its block to judge by
                blk = inputs.nth(chosen).evaluate_handle(BLOCK_JS)
                # and the element itself: once it is gone, "the nth file input" would be the cover-letter input
                handle = inputs.nth(chosen).element_handle(timeout=5000)
            except Exception:  # noqa: BLE001
                blk = handle = None
            inputs.nth(chosen).set_input_files(path)
        else:   # the input is created on demand: go through the file chooser of the Attach / Upload button
            btn = scope.get_by_role("button", name=re.compile(r"attach|upload|choose file|browse", re.I)).first
            with page.expect_file_chooser(timeout=10000) as fc:
                btn.click()
            fc.value.set_files(path)
        name = os.path.basename(path)
        t0 = time.time()
        while time.time() < t0 + 20:   # busy / file name: judged in the resume block only, not the whole page (consent text says "processing")
            st = None
            if handle is not None:
                try:
                    st = handle.evaluate(UPLOAD_STATE_JS, name)
                except Exception:  # noqa: BLE001  (the input was replaced by the file name: judge the block instead)
                    st = None
            if st is None:
                st = self._upload_state(page, blk, name)
            if not st["busy"] and (st["shown"] or (st["files"] and time.time() > t0 + 2)):
                return
            page.wait_for_timeout(300)
        raise RuntimeError("the resume upload did not show the file name on the page")

    def upload_cover(self, page, path: str, only_required: bool = True) -> bool:
        """The cover-letter upload, when the form has one (and, with only_required, when it is marked required: an
        asterisk on its label, or required on the input). False when there is none to fill; raises when it would not take."""
        root = self._form(page)
        scope = root if root is not None else page
        inputs = scope.locator('input[type="file"]')
        found = None
        for i in range(inputs.count()):
            d = inputs.nth(i).evaluate("""el => {
                const blk = el.closest('[class*="upload"], [class*="file"], [class*="attach"], fieldset, li, .field') || el.parentElement;
                const own = [el.id, el.name, el.getAttribute('aria-label') || ''].join(' ');
                const head = ((blk.querySelector('label, [class*="label"], legend') || blk).innerText || '').slice(0, 80);
                return {own, head, req: el.required || el.getAttribute('aria-required') === 'true' || /[*]/.test(head)}; }""")
            if re.search(r"cover|motivation", d["own"], re.I) or re.match(r"\s*(cover|motivation)", d["head"], re.I):
                found = (i, d)
                break
        if found is None or (only_required and not found[1]["req"]):
            return False
        i = found[0]
        handle = inputs.nth(i).element_handle(timeout=5000)
        inputs.nth(i).set_input_files(path)
        name = os.path.basename(path)
        t0 = time.time()
        while time.time() < t0 + 20:
            try:
                st = handle.evaluate(UPLOAD_STATE_JS, name)
            except Exception:  # noqa: BLE001  (the input was swapped for the file name)
                st = {"busy": False, "shown": bool(page.get_by_text(name[:24], exact=False).count()), "files": 0}
            if not st["busy"] and (st["shown"] or (st["files"] and time.time() > t0 + 2)):
                return True
            page.wait_for_timeout(300)
        raise RuntimeError("the cover letter upload did not show the file name on the page")

    @staticmethod
    def _upload_state(page, blk, name: str) -> dict:
        """The upload's state when the file input itself is gone: the block it sat in, else any upload-like block."""
        if blk is not None:
            try:
                return blk.evaluate(BLOCK_STATE_JS, name)
            except Exception:  # noqa: BLE001
                pass
        shown = page.evaluate("""n => [...document.querySelectorAll('[class*="upload"], [class*="resume"], [class*="attach"], [class*="file"]')]
            .some(b => b.getClientRects().length && ((b.innerText || '').includes(n) || (b.innerText || '').includes(n.slice(0, 24))))""", name)
        return {"files": 0, "shown": bool(shown), "busy": False}

    # ------------------------------------------------------------------ captcha, submit, errors
    def captcha_present(self, page) -> bool:
        try:
            return bool(page.evaluate(CAPTCHA_JS))
        except Exception:  # noqa: BLE001
            return False

    def validation_errors(self, page) -> list[str]:
        try:
            return self._errors(page, False)
        except Exception:  # noqa: BLE001
            return []

    def _errors(self, page, only_new: bool) -> list[str]:
        root = self._form(page)
        h = root.element_handle() if root is not None else None
        return [str(e)[:200] for e in page.evaluate(ERRORS_JS, [h, only_new])]

    def _submit_button(self, page, root):
        scope = root if root is not None else page
        loc = scope.locator('button[type="submit"], input[type="submit"], #submit_app, button:has-text("Submit application")')
        fallback = None
        for i in range(loc.count()):
            b = loc.nth(i)
            if not b.is_visible():
                continue
            text = (b.inner_text() if b.evaluate("el => el.tagName !== 'INPUT'") else (b.get_attribute("value") or "")).strip()
            if re.search(r"search|log ?in|sign ?in|subscribe|cancel", text, re.I):
                continue
            if re.search(r"submit|apply", text, re.I):
                return b
            fallback = fallback or b
        return fallback

    def _confirmation(self, page) -> str:
        """Confirmation that appeared after the click: a new confirmation element, or more confirmation phrases than before
        (job descriptions on the same page often say 'Thank you for applying'). Before any submit (_n0 None) any confirmation counts."""
        n0 = getattr(self, "_n0", None)
        return page.evaluate("""([re, n0]) => {
            const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
            const rx = new RegExp(re, 'i');
            for (const e of document.querySelectorAll('#application_confirmation, .application-confirmation, [id*="confirmation"], [class*="confirmation"], [class*="thank"], [id*="thank"]')) {
              if ((n0 !== null && e.dataset.ghSeen) || !vis(e)) continue;
              const t = (e.innerText || '').replace(/\\s+/g, ' ').trim();
              if (t && (rx.test(t) || e.matches('#application_confirmation, .application-confirmation'))) return t.slice(0, 200);
            }
            const all = (document.body.innerText || '').match(new RegExp(re, 'gi')) || [];
            return all.length > (n0 ?? 0) ? all[all.length - 1] : ''; }""", [CONFIRM_RE.pattern, n0])

    def submit(self, page, dry_run: bool = False) -> SubmitResult:
        if dry_run:
            return SubmitResult(False, "dry run: submit not pressed")
        self._dismiss(page)
        root = self._form(page)
        btn = self._submit_button(page, root)
        if btn is None:
            return SubmitResult(False, "no submit button found")
        url0 = page.url
        own = type(self).validation_errors is not Greenhouse.validation_errors   # a subclass's own error scan
        before = set(self.validation_errors(page)) if own else set()
        self._n0 = page.evaluate(MARK_JS, CONFIRM_RE.pattern)   # errors / confirmation text already on the page do not count
        posted: list[str] = []   # every POST the page sends after the click: a pressed submit is never pressed twice
        def on_request(req):
            try:
                if req.method in ("POST", "PUT", "PATCH") and not re.search(r"analytics|segment\.|google|hcaptcha|sentry|datadog|telemetry|collect|beacon|intercom", req.url, re.I):
                    posted.append(req.url)
            except Exception:  # noqa: BLE001
                pass
        page.on("request", on_request)
        self._posted = posted
        try:
            btn.scroll_into_view_if_needed(timeout=5000)
            self._click(page, btn, 10000)
        except Exception as e:  # noqa: BLE001
            page.remove_listener("request", on_request)
            return SubmitResult(False, f"could not click the submit button ({type(e).__name__})")
        self._submit_clicked = True   # run.py: an exception from here on means the submit may have gone through
        self._code_pending = False
        self._code_entered = ""
        try:
            return self._after_click(page, root, url0, btn, own, before, posted)
        finally:
            page.remove_listener("request", on_request)

    def _verify_prompt(self, page) -> dict | None:
        try:
            return page.evaluate(VERIFY_JS)
        except Exception:  # noqa: BLE001
            return None

    def _enter_code(self, page, info: dict, pressed_at: float, exclude=(), timeout: int | None = None) -> SubmitResult | None:
        """The e-mailed code: read it (inbox, then Telegram), type it into the boxes, press submit again.
        None when it went in (the caller keeps waiting for the confirmation), a SubmitResult when it could not."""
        row = getattr(self, "_row", {}) or {}
        length = int(info.get("length") or 8)
        email_addr = info.get("email") or row.get("email") or os.environ.get("GMAIL_USER") or ""
        kw = {"timeout": timeout} if timeout else {}
        code, how = verify.fetch(row.get("company") or "", pressed_at - 30, email_addr, length, exclude=exclude, **kw)
        if not code:
            self._code_pending = True
            return SubmitResult(False, f"verification code: the board e-mailed a {length}-character code to "
                                       f"{email_addr or 'him'} and it could not be read ({how})")
        boxes = page.locator("[data-gh-code-box]")
        n = boxes.count()
        try:
            if n >= length:
                if not self._type_code(page, boxes, code, length):
                    return SubmitResult(False, f"verification code: typed it, but the boxes did not all keep their character")
            elif n >= 1:
                boxes.first.fill(code)
            else:
                return SubmitResult(False, f"verification code: the page asked for a code but showed no box to type it in")
        except Exception as e:  # noqa: BLE001
            return SubmitResult(False, f"verification code: could not type it ({type(e).__name__})")
        self._codes_tried = list(getattr(self, "_codes_tried", [])) + [code]
        # Some boards send the form by themselves once the last box is filled. A press on top of that sends the
        # same code twice, and the second is refused (the boxes empty out, no message: Hearst, Dec 21). So watch for
        # a moment: a request sent, a confirmation, or the boxes taken away means the board is already on it.
        posted = getattr(self, "_posted", None)
        own = lambda: sum(1 for u in (posted or []) if "greenhouse" in u and "recaptcha" not in u)   # the board's own requests
        n0 = own()
        t_end = time.time() + 2.5
        while time.time() < t_end:
            page.wait_for_timeout(250)
            if self._confirmation(page) or own() > n0 or not self._code_complete(boxes, code, length):
                self._submit_clicked = True
                self._code_entered = f"the e-mailed code was read from the {how} and typed in; the page sent it by itself"
                log_note(f"[verify] code typed ({length}/{length}); the page sent it by itself")
                return None
        btn = self._submit_button(page, self._form(page))
        if btn is None:
            return SubmitResult(False, "verification code typed, but no submit button to press again")
        try:
            end = time.time() + 10
            while time.time() < end:
                if self._confirmation(page):   # the board finished on its own while we waited
                    self._submit_clicked = True
                    self._code_entered = f"the e-mailed code was read from the {how} and typed in; the page sent it by itself"
                    return None
                if btn.is_enabled():
                    break
                page.wait_for_timeout(300)
            if not btn.is_enabled():
                # the page took the code and is already sending the form (the button greys out while it does), or the
                # code is still incomplete: either way the wait for the confirmation decides, never a blind click
                if self._confirmation(page) or self._code_complete(boxes, code, length):
                    self._submit_clicked = True
                    self._code_entered = f"the e-mailed code was read from the {how} and typed in; the page sent the form itself"
                    return None
                return SubmitResult(False, "verification code typed, but the submit button stayed disabled")
            self._dismiss(page)
            self._click(page, btn, 10000)
        except Exception as e:  # noqa: BLE001
            return SubmitResult(False, f"verification code typed, could not press submit again ({type(e).__name__})")
        self._submit_clicked = True
        self._code_entered = f"the e-mailed code was read from the {how} and typed in"
        log_note(f"[verify] code typed ({length}/{length}) and submit pressed")
        return None

    @staticmethod
    def _code_refused(page) -> bool:
        """The code step went back to the start: the boxes are still there and every one is empty."""
        try:
            boxes = page.locator("[data-gh-code-box]")
            n = boxes.count()
            return n >= 4 and all(not (boxes.nth(i).input_value() or "") for i in range(n)) and \
                all(boxes.nth(i).is_visible() for i in range(min(n, 2)))
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _code_complete(boxes, code: str, length: int) -> bool:
        try:
            return "".join((boxes.nth(i).input_value() or "") for i in range(length)).upper() == code.upper()
        except Exception:  # noqa: BLE001
            return False

    def _type_code(self, page, boxes, code: str, length: int) -> bool:
        """Type the code into one-character boxes and check every box kept its character. The board moves the focus
        box to box as you type, and a fast keystroke can land before the focus does (Hearst showed 7 of 8 filled):
        so after the first pass, each empty or wrong box is clicked and typed into on its own, up to three rounds."""
        boxes.first.click()
        boxes.first.press_sequentially(code, delay=90)
        page.wait_for_timeout(300)
        for _ in range(3):
            if self._code_complete(boxes, code, length):
                return True
            for i, ch in enumerate(code[:length]):
                box = boxes.nth(i)
                if (box.input_value() or "").upper() != ch.upper():
                    box.click()
                    box.press("Control+A")
                    box.press("Backspace")
                    box.press(ch)
                    page.wait_for_timeout(120)
        return self._code_complete(boxes, code, length)

    def _after_click(self, page, root, url0: str, btn, own: bool, before: set, posted: list) -> SubmitResult:
        end, gone, t0, pressed_again, code_done, press_at = time.time() + 60, 0, time.time(), False, False, time.time()
        cleared = 0
        self._codes_tried = []
        while time.time() < end:
            page.wait_for_timeout(500)
            if not code_done:
                info = self._verify_prompt(page)
                if info and info.get("boxes"):
                    code_done = True
                    self._submit_clicked = False   # nothing was submitted yet: the board wants the code first
                    res = self._enter_code(page, info, press_at)
                    if res is not None:
                        return res
                    end, t0, pressed_again, before = time.time() + 60, time.time(), True, set(before) | set(self.validation_errors(page) if own else self._errors(page, True))
                    continue
            if not pressed_again and time.time() - t0 > 15 and not posted:
                # fifteen quiet seconds, nothing was sent, the same enabled button still showing: the first click did
                # not take (a late banner, a focus steal); a click that sent anything is never repeated
                pressed_again = True
                try:
                    if btn.is_visible() and btn.is_enabled() and not self._confirmation(page):
                        self._dismiss(page)
                        self._click(page, btn, 5000)
                except Exception:  # noqa: BLE001
                    pass
            try:
                errs = [e for e in (self.validation_errors(page) if own else self._errors(page, True)) if e not in before and not CONFIRM_RE.search(e)]
                if errs and code_done and len(self._codes_tried) < 3 and any(re.search(r"(security|verification) code|code.*(incorrect|invalid|wrong|expired)|(incorrect|invalid|wrong|expired).*code", e, re.I) for e in errs):
                    info = self._verify_prompt(page)
                    if info and info.get("boxes"):
                        self._submit_clicked = False
                        res = self._enter_code(page, info, press_at, exclude=tuple(self._codes_tried))
                        if res is not None:
                            return res
                        end, pressed_again = time.time() + 60, True
                        continue
                if not errs and code_done and len(self._codes_tried) < 3 and not self._confirmation(page) and self._code_refused(page):
                    cleared = cleared + 1
                    if cleared >= 4:   # two seconds of empty boxes: not a page on its way to the thank-you screen
                        cleared = 0
                        log_note(f"[verify] the page emptied the code boxes without a message (code {len(self._codes_tried)} refused)")
                        info = self._verify_prompt(page)
                        if info and info.get("boxes"):
                            self._submit_clicked = False
                            res = self._enter_code(page, info, time.time() - 5, exclude=tuple(self._codes_tried), timeout=180)
                            if res is not None:
                                res.message = "the board refused the e-mailed code and emptied the boxes; " + res.message
                                return res
                            end, pressed_again = time.time() + 60, True
                            continue
                else:
                    cleared = 0
                if errs:
                    return SubmitResult(False, "; ".join(errs)[:300])
                msg = self._confirmation(page)
                if msg:
                    return SubmitResult(True, msg + (f" ({self._code_entered})" if code_done and getattr(self, "_code_entered", "") else ""))
                if self.captcha_present(page):
                    return SubmitResult(False, "a captcha challenge appeared at submit")
            except Exception:  # noqa: BLE001  (the page navigated under the browser: look again after it settles)
                page.wait_for_timeout(1000)
                continue
            u0, u1 = urlsplit(url0), urlsplit(page.url)
            moved = (u1.path + "#" + u1.fragment) if (u1.path, u1.fragment) != (u0.path, u0.fragment) else ""
            if moved and re.search(r"confirm|thank|success|submitted|applied", moved, re.I) and not re.search(r"log ?in|sign ?in|error", moved, re.I):
                return SubmitResult(True, f"moved to {page.url}")
            # the form removed from the page (not just hidden) with no password wall / error page in its place
            gone = gone + 1 if (root is not None and root.count() == 0 and not page.locator('input[type="password"]:visible').count()
                                and not NOT_FOUND_RE.search(page.evaluate("() => (document.body.innerText || '').slice(0, 5000)"))) else 0
            if gone >= 3:
                return SubmitResult(True, "the application form is gone after submit")
        try:
            errs = self.validation_errors(page)
        except Exception:  # noqa: BLE001
            errs = []
        if errs:
            return SubmitResult(False, "; ".join(errs)[:300])
        state = ""
        if code_done:
            state = f" (e-mailed codes typed: {len(self._codes_tried)}" + ("; the boxes are empty again" if self._code_refused(page) else "") + ")"
        return SubmitResult(False, "no confirmation" + (" (the form was sent)" if posted else " (nothing was sent)") + state + self._diagnosis(page, btn))

    def _diagnosis(self, page, btn) -> str:
        """What the page shows when a submit confirmed nothing: the URL, the button's state, visible alerts, challenge
        frames; printed into the note so a run's log explains itself."""
        try:
            d = page.evaluate("""() => {
              const vis = e => e.getClientRects().length > 0 && e.checkVisibility({visibilityProperty: true});
              const txt = e => ((e.innerText ?? e.textContent) || '').replace(/\\s+/g, ' ').trim();
              const alerts = [...document.querySelectorAll('[role="alert"], [aria-live], .error, .alert, [class*="error"], [class*="toast"]')]
                .filter(vis).map(txt).filter(Boolean).slice(0, 5);
              const frames = [...document.querySelectorAll('iframe')].filter(vis).map(f => (f.getAttribute('src') || f.title || '').slice(0, 80)).slice(0, 5);
              const forms = [...document.querySelectorAll('form')].filter(vis).length;
              return {alerts, frames, forms, text: (document.body.innerText || '').replace(/\\s+/g, ' ').slice(0, 400)}; }""")
            try:
                b = f"button visible={btn.is_visible()} enabled={btn.is_enabled()} text={btn.inner_text().strip()[:40]!r}"
            except Exception:  # noqa: BLE001
                b = "button gone"
            return (f" [url={page.url[:120]} {b} forms={d['forms']} alerts={d['alerts']} frames={d['frames']} "
                    f"text={d['text'][:300]!r}]")
        except Exception as e:  # noqa: BLE001
            return f" [diagnosis failed: {type(e).__name__}]"
