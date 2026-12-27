# resume-engine (keep this repo private)

For every strong match the watcher finds: build a one-page Jake's Resume PDF from one file,
fill the application in a browser, submit it when the rules allow, and tell you what happened.

| File | What it is |
|---|---|
| `bank.yaml` | Everything about you: facts, bullets, rules. The only source of resume text. |
| `EXPERIENCE.md` | The same thing as a readable doc. Regenerate with `python engine/doc.py`. |
| `apply/answers.yaml` | What goes into application forms, and the policy (what may be submitted, caps). |
| `engine/template.tex.j2` | Jake's Resume preamble, unchanged apart from one dollar-sign fix. |
| `engine/build.py` | Picks bullets, compiles, fits one page, checks the PDF. |
| `engine/tailor.py` | Reads a posting, tailors, queues it, sends the PDF to your phone. |
| `engine/inbox.py` | Reads the watcher's `data/hits.jsonl`, so no match is lost between runs. |
| `engine/llm.py` | Talks to Claude (your subscription via `claude`, or an API key). |
| `engine/apply/` | The apply step: adapters per job board, the answer rules, policy, ledger, Telegram. |
| `prompts/tailor.md` | What Claude is told when it sharpens wording. |
| `apply/queue.json`, `apply/log.md` | One row per posting and its status; the history of every application. |
| `out/` | Finished PDFs with their `.tex` (paste into Overleaf to edit by hand) and the posting text. |
| `tests/` | `python3 tests/test_engine.py` (rules, policy, queue) and per-board form tests with local fixtures. |

## The pipeline (`.github/workflows/pipeline.yml`)

1. Inbox: the dispatch payload from the watcher plus anything in its `hits.jsonl` that has no resume yet.
2. Tailor: posting text, bullet choice, Claude's wording (checked fact by fact), pdflatex, one-page fit, ATS read-back.
3. Apply: open the form with headless Chrome, read every field, answer from `answers.yaml` (Claude for the rest),
   upload the PDF, screenshot, submit if policy allows, log, update the queue, Telegram.
4. Commit `out/` and `apply/`; screenshots go to the run's artifacts for 14 days.

It runs on each dispatch and every two hours (the sweep). Minutes: about 3 per application.

## Statuses in `apply/queue.json`

| Status | Meaning |
|---|---|
| `ready` | resume built, waiting for the apply step |
| `check` | resume built but failed a check (see `notes`); filled, never submitted |
| `submitted` | done, confirmation seen |
| `needs_you` | filled as far as possible; a `SET_ME` answer, an eligibility flag, a question nobody can answer for you, or a system with no adapter. The screenshot and the reason are in Telegram. Also a never-submit company: its form is never opened, and Telegram gives you the job and its link. |
| `needs_local` | a CAPTCHA appeared; the local runner on your Mac takes it (`apply/local.sh`) |
| `awaiting_tap` | filled on your Mac to the last step (Workday and other systems with no adapter); a Telegram card shows every answer and the terms. "Accept terms and submit" submits on the Mac's next run, only if the form still matches the card. See `engine/apply/tap.py`. |
| `closed`, `duplicate`, `capped`, `skipped` | posting gone; already applied; a company cap; policy skip |
| `error` | the run crashed on it (a page that did not load, an upload that failed). It is tried again on the next two runs by itself; after the third failure it stays `needs_you` with the error in `note`. To try again: `python -m engine.apply.ledger mark <key> ready`. |

A rehearsal (`APPLY_DRY_RUN=true`) never changes a status: the row keeps `ready` and gets a `rehearsed` timestamp so
the next rehearsal moves on, and a real run still applies to it. The Telegram message and the log also use `filled`
(rehearsal outcome) and `deferred` (daily limit reached, taken again next run); those never appear in the queue.

## Build one by hand

```
pip install -r requirements.txt        # also needs TeX Live (pdflatex) and poppler-utils
python engine/build.py --company Stripe --title "Strategy & Operations Intern" \
    --location "San Francisco, CA" --family strategy_ops --jd posting.txt
python engine/tailor.py --url <posting url> --company Ramp --title "Risk Strategy Intern" \
    --location "New York, NY" --family risk
python -m engine.apply.run --key <queue key> --dry-run        # fill and screenshot, never submit
```

## What every build guarantees

- Exactly one page at natural spacing, filled to the bottom.
- The posting's city in the header; your home city when the posting names none.
- No em or en dashes, no banned words, plain hyphens in dates.
- Every number on the page exists in `bank.yaml`. Rewrites that add one are thrown out.
- The PDF is read back with two different parsers: name first, contact details readable,
  sections and bullets in order, no ligature or unreadable characters, no bitmap fonts.
- One graduation date per company (`rules.graduation` in `bank.yaml`, matched on whole words).

A build that fails a check is still saved, marked `check` in the queue, and says why.

## What every application guarantees

- Only values from `answers.yaml` for work authorization, sponsorship, citizenship and address. Never guessed.
- Facts about you come from what is saved: where you live (`location.current_city`, never the posting's city), past employers and
  titles (`experience`), certifications, skills in `bank.yaml`. A required question that nothing saved settles stops the
  application and is named in Telegram. Only preferences, consents and willingness are assumed.
- Employer and job-title boxes get a name and a title, never a paragraph. A GPA only where the form requires one. Salary stays
  blank when optional; required, it is the midpoint of the posted range, or "Negotiable" without one.
- A `SET_ME` answer stops the application with the key named in Telegram.
- Claude answers only from `EXPERIENCE.md` and `answers.yaml`; every answer it chose is in the Telegram message
  (after the screenshot) and under the attempt in `apply/log.md`. It is never asked about work authorization,
  sponsorship, citizenship or an address, and an answer of its own for one of those is thrown away.
- Free-text answers: at most 150 words, no dashes, no banned words (checked against `bank.yaml` before anything is
  typed), drafted from facts in the bank.
- One submission per posting, one company per day, caps per company. A company on the never-submit list is not even opened.
- Nothing is submitted in a dry run, for `check` rows, for flagged postings, or when a CAPTCHA is up.

## Secrets and variables (Settings, Secrets and variables, Actions)

| Secret | Needed | What |
|---|---|---|
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | yes | where PDFs, screenshots and results go |
| `CLAUDE_CODE_OAUTH_TOKEN` | one of these two | `claude setup-token`: Claude on your subscription |
| `ANTHROPIC_API_KEY` | one of these two | pay per use instead |
| `APPLICANT_EMAIL`, `APPLICANT_PHONE`, `APPLICANT_STREET_ADDRESS`, `APPLICANT_POSTAL_CODE`, `RESUME_EMAIL`, `APPLICANT_GPA`, `APPLICANT_GPA_4` | yes | your personal details: `apply/answers.yaml` and `bank.yaml` read them as `${NAME}`. A missing one stops the forms that need it (and the resume build) instead of typing a blank. The same names go in `.env` on your Mac. |
| `NTFY_TOPIC` | optional | ntfy gets the headline of every result (company, role, link) and the resume-built notice; screenshots and answers need Telegram |

| Variable | Default | What |
|---|---|---|
| `WATCHER_REPO` | learned from the first dispatch | `you/job-watcher`, for the sweep's catch-up |
| `APPLY_DRY_RUN` | `false` | `true`: fill and screenshot only, never submit, record nothing |
| `APPLY_ENABLED` | `true` | `false`: build resumes only |
| `APPLY_LIMIT` | `12` | applications per run |
| `APPLY_CHANNEL` | `chrome` | the runner's Chrome; `chromium` downloads Playwright's build instead |
| `TAILOR_MIN_PRIORITY` | `2` | `1`: only P1 matches get a resume (set the same on the watcher) |
| `TAILOR_MODEL`, `APPLY_MODEL` | Claude's default | model override for the two Claude steps |
| `NO_AI` | empty | `1`: rules only, no Claude |

## Changing things

- New accomplishment: add a fact and a bullet under the role in `bank.yaml`.
- Different default graduation date: `rules.graduation.default`.
- A company you apply to by hand (never opened, you get the link), or a cap: `policy` in `apply/answers.yaml`.
- A question that keeps stopping forms (21 or older, a driver's licence, languages, military service, ever dismissed, an average in
  percent): fill in its line in `apply/answers.yaml` once, and every form that asks is answered.
- Review every free-text answer before it goes: `policy.freetext: review`.
- Home city instead of the posting's city: `rules.location: home`.
- What leads for a kind of role: `presets` at the bottom of `bank.yaml`.
- Where the 1Password term prints: `upcoming: false` on a preset leaves it off that kind of role;
  `rules.upcoming_role: always` or `never` forces it.
