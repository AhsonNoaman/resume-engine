# Apply playbook (the manual fallback)

For Claude running on your computer with a browser (the Claude desktop app, or Claude in
Chrome), for the rows the automated step could not finish. Say: "Run apply/PLAYBOOK.md".

## Each run

1. Read `apply/queue.json`, `apply/answers.yaml` and `apply/log.md`.
2. Take rows with status `needs_you` (then `needs_local` if the local runner is not set up),
   highest priority first, newest first. The row's `note` says why it stopped.
   Leave out every company in `policy.never_submit_companies` (Stripe and the others): do not open the posting or the
   form at all. Ahson applies there by hand, and Telegram already gave the link. List them at the end.
3. For each row, open `url`, then:
   - Check the posting is still open and is the role in the row. If not, set status `closed`.
   - Upload the PDF in `resume`. It is the only resume for this company.
   - Fill every field from `answers.yaml`. Graduation date is the one in the row.
   - Free-text questions ("why us", "tell us about a project"): draft from `EXPERIENCE.md` only,
     at most 150 words, plain and specific, and show it to Ahson before submitting.
   - Employer and job title boxes: the name and the title from `experience`, never a paragraph.
4. Stop before pressing submit and leave the tab open at the final review step. Ahson submits.
   After he confirms, record it where the caps and duplicate checks look:
   `python -m engine.apply.ledger mark <key> submitted --note "by hand"` (this updates the queue, the
   log and `apply/log.md`; never edit `apply/log.md` by hand, it is regenerated).
5. A posting that is closed or not worth it: `python -m engine.apply.ledger mark <key> closed` or `skipped`.
6. End with a short list: submitted, waiting for Ahson (with the reason), skipped.

## Always

- Any answer that is `SET_ME`: ask Ahson for it; never guess.
- A question about Ahson that `answers.yaml` and `bank.yaml` do not settle (a skill, a credential, a language, a driver's
  licence, being 21 or older, a statement about using AI): ask Ahson; never guess. An assumption may build only on what is saved.
- Where Ahson lives is `location.current_city` (Waterloo, Ontario, Canada), never the posting's city: "do you live in the Bay
  Area" is No, "are you willing to relocate" is Yes. A Country picker on a US posting is plain United States, never
  "United States Minor Outlying Islands".
- "Have you worked here before" is Yes only for the companies in `experience`.
- Salary: leave it blank when it is optional. Required: the midpoint of the posted range, or "Negotiable" without one.
- GPA only where the form requires it.
- Work authorization and sponsorship: only the values in `answers.yaml`. Never infer them from the posting.
- One account per site, on the one email. If an account already exists, sign in or use password
  reset. Never register a second email.
- Never type a made-up street address. City only, or the real address when a form requires one.
- CAPTCHA, phone verification, an assessment or a video question: stop there and tell Ahson.
- Never apply twice to the same posting. Never apply to a second role at a company the same day without asking.
- Do not send messages to recruiters or anyone else. Applications only.
