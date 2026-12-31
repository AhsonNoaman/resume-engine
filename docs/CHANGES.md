# What changed from the package you uploaded (2026-12-09)

The aim: the highest volume of good applications with the least attention from you, hosted on
GitHub Actions for free (watcher) or inside the free private-repo minutes (resume engine), with
Claude on your subscription. The old design stopped at "resume built, PDF on your phone, apply by
hand from a playbook". The new one applies.

## New: the apply step (resume-engine/engine/apply/)

- Headless Chrome on GitHub Actions opens each strong match's form, reads every field, answers from
  `apply/answers.yaml`, asks Claude only about what the rules cannot settle (never work authorization,
  sponsorship, citizenship or an address), uploads the tailored PDF, screenshots, and submits when policy allows.
- Adapters for Greenhouse, Lever and Ashby (the systems most of the target companies use). `greenhouse.py` is the base:
  it finds every visible control on the form by its question text, fills and reads back each value, uploads the PDF to
  the resume input (never the cover-letter one), treats only a visible CAPTCHA as a CAPTCHA (the invisible badge is not
  one), collects the form's validation errors, and counts a submit as done only on a confirmation page, a thanks URL or
  the form disappearing. `lever.py` (resume-first autofill, location typeahead, `/thanks`, hCaptcha) and `ashby.py`
  (Yes/No button groups, custom dropdowns, the `/application` route) subclass it. `generic.py` handles any other form
  (largest form with a file or email input): filled and screenshotted for you, never submitted.
- Each adapter has two fixtures under `tests/fixtures/<name>/` (the form and a harder variant: late cookie banner, options
  that render only after typing, aria-required instead of asterisks, a visible CAPTCHA toggle, a second unrelated form)
  and a `tests/test_<name>.py`; a second round of reviewers tried to break each adapter against its variant, and the
  fixes went into the shared base (new confirmation elements only, errors before confirmations, group questions named
  from the group, not from an option, cookie banners dismissed before every action, honeypots skipped).
- Rehearsed live (fake identity, nothing submitted) on real postings: Greenhouse at Figure (every field filled, including
  the phone-country picker that displays "+1", the geocoded city typeahead and the resume, which the live form swaps
  for the file name once attached), Lever at Palantir, Ashby at Ramp (no form element at all, required marked only by a
  label class, SMS and WhatsApp consent rows sharing one list, checkbox groups with doubly wrapped options). Each of
  those live quirks is now covered by a test. Free-text and job-specific yes/no questions are left to Claude or to you.
- Rules learned from the live forms: a question that merely mentions a phone is not a phone field; marketing, SMS and
  WhatsApp consents are declined (skipped when optional); "where do you plan on working from" is a location question;
  a rule answer that fits none of a closed list's options is handed to Claude instead of failing the fill.
- Policy in `answers.yaml`: auto-submit mode, never-submit companies, per-company caps, daily limit, one company a day,
  cooldown per role, `notes_block_submit`, `freetext` auto or review, `unknown_forms` fill or skip.
- Every result goes to Telegram with the screenshot and the list of answers Claude chose. `apply/log.md` is the history.
- A CAPTCHA sends the row to your Mac: `apply/local.sh` (scheduled by `apply/install-local.sh`) runs it in your own
  Chrome and pauses for you to solve it.
- The old Claude-desktop playbook stays as the last line (`apply/PLAYBOOK.md`), for `needs_you` rows only.

## Watcher (job-watcher)

- One workflow lane every 10 minutes (`watch.py auto`) instead of three crons sharing one concurrency group,
  which cancelled each other's pending runs. Hourly and daily work is scheduled from state, with its own share of the budget.
- Slices come from the clock, not `GITHUB_RUN_NUMBER` (which jumped unpredictably and skipped slices).
- Dedupe fixes: a repost (new id, same title and city) is quiet for 30 days, not 150; the 14-day same-role window
  starts only from an alert that really went out; keys of postings still up are refreshed so the 150-day prune never
  re-alerts an open posting; per-board baselines so a board added to a list later never floods the phone with its backlog.
- Sources: query-string ids no longer collapse an employer's postings into one key (UltiPro, Taleo, Avature...);
  Greenhouse embed URLs; Workday URLs on myworkdaysite and `/apply` tails; an Ashby GraphQL error is no longer a
  "dead board" (three of those used to delete the board from the list); SmartRecruiters reads everything changed in
  the last 3 days instead of only `q=intern`; retries no longer sleep after the last attempt; an error streak stops a
  pass; Workday tenants are treated as separate hosts for the block detector.
- Dead-board pruning: a good answer forgives strikes, strikes expire after 14 days, a day with a large share of 404s is
  treated as an outage, hot.txt is pruned too, comment lines survive.
- The current employer is no longer recoverable from the committed state (only the secret's length is hashed).
- State is saved right after the alerts go out, and the workflow's save step always runs and retries the push.
- One dispatch per run with every strong match (was batches of four, of which GitHub dropped some); a dispatch that
  fails is reported once a day; the resume repo reads `data/hits.jsonl` on every run as the real inbox.
- Strong matches first seen a little late still get a resume while the posting is under 14 days old.
- Workday tenant aliases in `tiers.yaml` (`ms` is Morgan Stanley, `fmr` is Fidelity...), so tiering and resumes get the name.
- A monthly `lists` workflow refreshes the board lists from the public datasets.
- "Chief of Staff" postings were dropped by the senior-level rule (the word "staff"); fixed.
- `tests/test_watch.py` covers title matching, canonical keys, baselining, reposts, late matches, dispatch
  picking, dry runs and dead-board pruning. Run it after any change to `filters.yaml`.

## Resume engine

- `pipeline.yml` replaces `tailor.yml`: inbox catch-up, cached TeX Live (no more apt-get of 1 GB per run),
  the runner's own Chrome, Claude CLI only when needed, screenshots as artifacts, one commit per run, a two-hourly sweep.
- `engine/llm.py`: one Claude backend for both the tailor and the apply step (subscription token or API key).
- Queue rows carry everything the apply step needs (apply URL, ATS, country, tier, posting excerpt); the posting text
  is saved next to the PDF; the queue is capped; a rebuild never reopens a finished row.
- `graduation()` matched substrings ("Meta" matched "Metabase", "Bain" matched "Bainbridge"); now whole words.
- Posting text for Workday (CXS endpoint) and SmartRecruiters (postings API), where the HTML fallback returned nothing useful.
- Month selects that show "Dec" or "12" match the graduation month.
- `tests/test_engine.py` covers the rules, policy, inbox and queue logic, and proves that a Claude rewrite with an
  invented number, a dash, a codename or first person is thrown away and the bank wording kept.
- Checked by hand: resumes for eight families (strategy, product, risk, GTM, markets, consulting, venture, 1Password)
  pass every rule (one page, no dashes, header city, one graduation date per company, no banned words), and a real
  Claude-tailored build against a strategy posting changed only wording the fact list supports.

## The last review round (36 findings, fixed)

Five reviewers read the finished package and a skeptic tried to knock down every finding; the 36 that held were
fixed. The ones that matter most:

- Work authorization, sponsorship, citizenship and address questions can no longer reach Claude: a rule answers
  them from `answers.yaml` or the row stops as `needs_you`, and a Claude answer for one of them is discarded even
  if the model ignores its instructions. Claude is not shown the work-authorization block any more.
- A `SET_ME` value pasted by any rule (a name, the LinkedIn URL, the phone) stops the application instead of
  being typed; rows that stopped on `SET_ME` go back to `ready` by themselves once the lines are filled.
- Claude's free-text answers are checked against `bank.yaml`'s banned words and dashes before anything is typed.
- Screenshots hide the street address and postal code before they go to Telegram.
- A crash on a page (a load that timed out) is retried on the next two runs instead of stranding the row.
- The Mac runner takes only the CAPTCHA leftovers unless told `all`, honours `APPLY_DRY_RUN` and `APPLY_ENABLED`
  from `.env`, and can no longer push a half-merged `queue.json` (a failed pull now stops it).
- `python -m engine.apply.ledger mark <key> submitted` records an application you did yourself where the caps,
  the one-company-a-day rule and the duplicate check look.
- Telegram carries every answer Claude chose (the screenshot first, then the full list); `apply/log.md` keeps them
  under each attempt; ntfy gets a headline per result.
- The resume checker compares numbers with their units ($165M is not $165B), only against the role the bullet
  belongs to, never retired figures; the 1Password entry cannot be rewritten; rewrites are capped at 225 characters
  and may not use "we" or "our"; a `--` can no longer turn into a dash; banks and asset managers are recognised by
  whole words ("RBC Capital Markets"), with more aliases; Workday-style locations ("US-CA-San Francisco",
  "Canada - Toronto", "Greater Toronto Area") give the right header city.
- Watcher: risk and markets internship titles ("Credit Risk Intern", "Global Markets Summer Analyst", "Trading
  Intern") now match; a board joins the every-run set only when it really alerted, with a cap per kind; the daily
  catch-all respects the run's budget and cannot make itself due every run; a Lever posting is never dropped for
  an old draft date; a capped Ashby lookup no longer marks a fresh posting seen; the monthly list refresh has its
  own workflow lane, only adds boards, and refuses to write a list that shrank by more than a fifth; a few boards
  that merely look like tier-1 companies (Aptos Inc., block-labs) are excluded from tiering.
- CI: the engine's test workflow uses the runner's Chrome for the adapter tests; the pipeline updates apt before
  installing poppler; the two-hourly prune of `out/` works on Actions.

## The first live run (Dec 9, evening): nothing stops on a question any more

The first run with `APPLY_DRY_RUN=false` submitted nothing: all twelve rows stopped. What was wrong and what changed:

- An assumed or drafted answer still counted as "a question I could not answer" (the list of open questions was
  made before the writer and the assumption passes ran). Lucid, Bevi and CFS stopped with their answers in hand.
  The list is now made last, after every pass. A test runs a whole application through a fixture with a question
  no rule knows, a required open box and a required "Please specify": it reaches the submit step.
- The assumption is now for every required question, not only a Yes/No one (`answers.assume_any`): No to anything
  disqualifying or about the past ("Have you ever..."), Yes to ability, willingness and acknowledgements ("Please
  confirm you've reviewed the salary information"), the option closest to the posting for other pickers (the
  posting's city or term, the least experience band, a bachelor's, no clearance, declined self-identification),
  a drafted paragraph for an open box, N/A for a short one, today's date, the name as a signature. Never for
  work status, citizenship or an address: those come from `answers.yaml` only.
- Options worded as sentences: "No" once picked "I am currently working or have worked at a SpaceX facility..."
  (a fuzzy match). Each option now has a polarity ("I have never worked for..." is a no although it starts with
  "I have"); a Yes/No value is never fuzzy-matched against sentences. The live SpaceX form is a test case:
  employment history, "I am authorized to work in the United States for any employer", "(a) U.S. citizen or
  national of the United States".
- A question that names a country gets that country's work-status row: Anduril's "U.K. WORK AUTHORIZATION" was
  answered Yes from the US row; it is No now (`work_authorization.other`).
- A question that merely mentions a phone ("...SMS to the phone number provided?") passes to the next rule
  instead of ending as unknown (the phone rule used to swallow it). Texts about the application (SMS, WhatsApp)
  are now Yes; marketing, newsletters and job alerts stay No.
- Ashby's live page keeps "Submit Application" outside the form container (Clera: "no submit button found"); the
  button is found page-wide now, by its text, skipping the Yes/No option buttons that are also type=submit.
- Greenhouse's city typeahead returns nothing for "Austin, TX" and "Austin, Texas, United States" for "Austin":
  the part before the comma is typed when the whole value gets nothing, and the suggestion is matched by city and
  state name (`forms.match_place`).
- A submit that was pressed and not confirmed within 60 s (Anduril) is marked `submit_pressed` and never pressed
  again by a machine; the note tells you to check your email before applying by hand. The button is pressed a
  second time only when, 15 s after the first press, the same enabled button is still showing (Greenhouse disables
  it while it submits).
- Systems with no adapter (Workday, Workable, Rippling, JazzHR...) are not opened in the cloud any more: Workday
  returns HTTP 429 to datacenter browsers, so each one cost a slot and a message for nothing. They are handed to
  you at once, without a browser, and do not count against the per-run limit. Rows found through Simplify are
  named by their real system (the link), not "simplify".
- Telegram: one message per submitted application (screenshot, every written and assumed answer); one digest per
  run for everything that did not go through, with the reason and the link.
- `APPLY_DRY_RUN` defaults to `false`: the variable (or a secret of that name) set to `true` rehearses.
- The second live run (21:15) pressed submit on eight Greenhouse forms and saw no confirmation within 60 s, and the
  Lever and Ashby forms showed a CAPTCHA to the cloud browser at submit (those rows go to your Mac, `needs_local`).
  What changed for the next run: the note of an unconfirmed submit now carries a diagnosis (the URL, the button's
  state, visible alerts, challenge frames, the page text), the after-submit screenshot of every row that stopped is
  kept in `apply/evidence/` for three days (the Actions artifact store is not reachable from every network), the
  run's digest carries the first of those screenshots, and whether the click sent anything is recorded (a click
  that sent a request is never repeated; one that sent nothing is pressed once more after 15 quiet seconds).
- From the review of this round: "Do not accept" was read as a yes (negation now wins in `forms.polarity`); a former
  intern picks "former", never "current"; a US citizen picks the citizen option of a sponsorship picker;
  "U.S. Citizen / Permanent Resident" counts as the citizen option; a graduation picker without 2027 takes the next
  year or "Other", never an earlier year; "Will you have graduated by June 2028?" compares the dates; a long label
  that still names the phone field gets the phone; the writer's general paragraph is only for a real open box (a
  required short box gets N/A); a submit that raised after the click is a pressed submit (never retried as an
  error); hand-over rows (no adapter) go through the policy check too (duplicates, caps, the daily limit).

## The e-mailed verification code (found 22:01)

The diagnosis of the next unconfirmed submit (Smartsheet) and its after-submit screenshot showed what every Greenhouse
form had been doing: "A verification code was sent to resume@example.com. To submit your application, enter the
8-character code to confirm you're a human", eight boxes, the button disabled. None of those eight applications was
submitted; each press e-mailed him a code. New `engine/apply/verify.py`: the code is read from his inbox over IMAP
(GMAIL_USER + GMAIL_APP_PASSWORD, a Google app password), or asked for on Telegram and awaited ten minutes. The
Greenhouse adapter sees the prompt, gets the code, types it into the boxes and presses submit again; the
confirmation message says the code was read from the inbox. A code nobody could read leaves the row `needs_you`
with `code_pending`, and the row goes again by itself once the inbox can be read; nothing was submitted, so it is
never a duplicate. The first live Ashby submit (Mistral) went through; Lever and some Ashby boards show an hCaptcha
to the cloud browser at submit, and those rows go to his Mac (`needs_local`).

## Ask the bot (Dec 12)

- `/p1`, `/p2`, `/recent`, `/applied`, `/todo`, `/stats` in Telegram (SETUP.md, section 8). The watcher repo's
  `tools/bot.py` answers them: each watcher run starts it in the background and stops it at the end, and the runs
  follow one another, so it listens nearly all the time without any server. Matches come from the watcher's
  `data/hits.jsonl`; statuses from `applications.csv`, which the engine's new `engine/apply/board.py` pins in the
  chat after every run (the repositories share no token; the chat is the one place both can reach). Nothing
  private reaches the watcher's public Actions log: the bot logs to the runner's temp folder and the workflow
  prints one line of counts.
- The bot and the engine read one Telegram update queue. The bot confirms each message before it answers it, so
  no run answers a message twice. The engine's code reader no longer confirms anything (it used to, which would
  have deleted your commands). While the engine waits for a code you may send on Telegram, it adds a line
  "🔐 Waiting for your code" to the pinned board, and the bot stops reading the chat until the line is gone (or
  seven minutes after it was written, if a run died); your commands from those minutes are answered right after.
  When there is no board to carry that line, the engine does not ask on Telegram at all, so the bot can never take
  your code. A reply such as "applied 3" or "recent 3d" is a command, never a code; codes are matched at the
  asked length in any case ("Qwertyu1" counts).
- A row waiting on an e-mailed code is retried at most once an hour from the inbox (it was every run, which
  would have pressed submit and sent you a code each time if the inbox login ever broke).
- `python -m engine.apply.ledger list` prints the same lists on a computer, from the queue.

## Resumes: 1Password only where it helps (Dec 13)

- The upcoming 1Password finance term used to print on every resume. Now it prints only where it reads as a step
  toward the job: on for a finance title (finance, accounting, payments, billing, treasury, credit and the like, so
  "Product Manager, Payments" keeps it), off for a product, design, sales, growth, marketing or partnerships title,
  where Gemini PM followed by finance reads as moving away, and otherwise by the kind of role (`upcoming: false` on
  the product, product marketing and partnerships presets in `bank.yaml`; strategy and operations, finance,
  risk, markets, consulting, GTM titles such as pricing, and the rest keep it). Applying to 1Password itself always keeps it,
  and markets titles keep it even with "Sales" in them (Sales & Trading). The Telegram message says when it was left off and why.
  `rules.upcoming_role: always` or `never` forces it; `build.py --upcoming yes|no` decides for one build.
- `tailor.py --hold` builds a resume you asked for and queues it as `needs_you` ("resume made on request"): kept in
  `out/`, never applied until `python -m engine.apply.ledger mark <key> ready`.
- Built on request this way: Solcoa (Special Projects, Alameda; 1Password on) and Prosper AI (GTM Strategy &
  Operations Associate, New York; 1Password off), with Claude's tailoring checked by the engine line by line.

## Your own answers, and nothing guessed about you (Dec 26)

The bot used to fill gaps with whatever kept a form moving: it lived in every posting's city, had every licence and skill a
form asked for, and wrote a paragraph into an employer box. Now:

- A company on the never-submit list is not opened at all. Each of its jobs comes to Telegram once, with the link. A row
  without a company name is recognised by the posting's address.
- `answers.yaml` holds the answers from your sheet: where you live (Waterloo, Ontario, Canada), relocation and every work
  setting (yes), sanctioned countries (no), the four past employers with their titles and dates, the degree and its minor,
  the four certifications, "Company careers page", and the salary rule (blank, else the midpoint of the posted range, else
  "Negotiable").
- An assumption about you builds only on something saved. A required question about your history, skills, credentials or home
  that nothing settles stops that application and is named in Telegram. The lines `over_21`, `drivers_license`, `languages`,
  `military_service`, `ever_dismissed` and `gpa_percent` are there to fill in; blank means nothing is claimed.
- Never answered for you: a company's statement about using AI in the application, and whether a machine is applying.
- Employer and job-title boxes get a name and a title. A drafted paragraph goes only into a question that asks for sentences.
- "United States" is always the plain country, in every kind of picker, never "United States Minor Outlying Islands".
- "Decline to self-identify" no longer lands on "I prefer to self-describe".
- Claude gets the same rules, sees your saved answers first, and is no longer shown the GPA.
- `python3 tests/test_engine.py` now runs every test in the file (seven below its last line were skipped).

Work authorization, sponsorship and citizenship answers are unchanged: compared question by question on 157 real forms.

## One job on two boards is applied to once (Dec 31)

Some companies post each opening on two Greenhouse boards: Dalio Family Office and OceanX on their own boards and on DFO
Referrals, ATOMS on two boards, AEG Worldwide and its AXS. Each post has its own id and address, so the engine saw two jobs. Three
jobs got two applications each: ATOMS Operations Intern (Dec 11 and 12), and Dalio's Programs and Operations Intern
(Dec 30) and Global Strategic Planning Intern (Dec 31), two minutes apart. The one-company-a-day rule did not hold them
back: the two boards carry different company names. A third Dalio pair was due on Jan 1.

- Before it decides on anything, the engine asks Greenhouse's public API for the `internal_job_id` of every Greenhouse
  posting in the run. It is the same on every post of one opening (`engine/apply/jobid.py`). The ledger keeps it as
  `opening` (with the board), and a second post of a job already applied to (or whose submit was pressed) is a `duplicate`.
  One opening's posts for several cities count as one job too.
- Boards that share an opening count as one company for the one-company-a-day rule.
- Where both posts are waiting, the company's own board goes first and a referrals board second, so the application lands
  on the company's own posting.
- Every run first takes off the to-do list the postings whose job was already applied to through another post: by the
  engine, or by you and recorded with `python -m engine.apply.ledger mark <key> submitted` (which now keeps the opening
  too). So nobody applies to one job twice by hand either.
- Applications from before this change are looked up when their title is close to the new posting's, so the old pairs
  count too. One made through a company's careers page (an address with `gh_jid=`), or whose post has closed since, cannot
  be looked up again.
- When Greenhouse does not answer about a posting (or about an earlier application with a close title) and the two could
  be one job, the row waits for the next run instead of going out unchecked: a duplicate cannot be taken back, an hour
  can. With nothing close, it goes as before. Three unanswered lookups in a row pause the lookups for a minute.
- A rehearsal (`--dry-run`) still changes nothing, and does not count a row it held back as rehearsed.
- Not covered: a cloud run and a Mac run at the very same time can each take one post of a job, as they could always take
  the same post twice. The first cloud run of the day normally takes the ready posts first.

## A statement with only "I acknowledge" to choose is acknowledged (Dec 31)

AXS and AEG Worldwide stopped on their equal-opportunity statement, a required field whose only option is "Yes, I
acknowledge.": the statement mentions "Company-sponsored educational programs", so the engine read it as a sponsorship
question that only you may answer. A required statement whose every option only acknowledges it ("I agree",
"Acknowledged", "I understand") is now acknowledged, as the form requires.

It still stops, as before, when the statement is about AI (in the application or the interviews), asks for a private
number, or would have you say, in the first person, something about your status that answers.yaml does not hold: that you
need sponsorship or a visa, that you are not authorized or cannot work, a green card, or another citizenship.

Checked on 208,308 corpus questions (no answer known to be right changed; 176 stops become the acknowledgment), on 14,509
live board questions (12 changes, all such statements) and on every question of the application history (no change).

## Still yours

- Done at 22:38: `GMAIL_USER` / `GMAIL_APP_PASSWORD` for the alternate inbox (applicant@example.com), which the
  forms now use as the application e-mail. The 22:48 run then submitted Navan, Bevi, SpaceX, Anthropic, MongoDB and
  Smartsheet by itself: nine confirmed applications on the first evening (with Mistral, Lucid and Anduril).
- The resume header still prints resume@example.com (`bank.yaml`); say the word and it prints the alternate
  address too (every PDF is rebuilt on its next run).
- The five rows a CAPTCHA stopped (CFS, Clera x3, Spruce Street) wait for the Mac runner (SETUP.md, section 6).

- Creating the two GitHub repositories, the Telegram bot and the secrets (SETUP.md, "What is left"): done except
  `DISPATCH_TOKEN` on the watcher (the hourly Claude task bridges it) and `CLAUDE_CODE_OAUTH_TOKEN` on the engine
  (without it the writer's bank drafts answer the open questions; with it Claude does).
- Workday, SmartRecruiters and custom career sites: no adapter, and the cloud cannot reach Workday at all. Those rows
  come to you in the digest with the link and the PDF already built; your Mac (`apply/local.sh`) can fill what the
  generic adapter finds.
- Look over the "Assumed" lines of each submitted application in Telegram and correct `answers.yaml` where one was
  wrong: the next application uses the corrected answer.
