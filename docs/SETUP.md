# Setup: about 30 minutes, once

Two folders, each becomes a GitHub repo. After that it runs by itself.

| Folder | Repo | What it does |
|---|---|---|
| `job-watcher` | public (unlimited free Actions minutes, holds no personal data) | reads 25,000 company job boards every 10 minutes and alerts your phone |
| `resume-engine` | private | for each strong match: builds a tailored Jake's Resume PDF, fills the application in a browser, submits it when the rules allow, and tells you what happened |

## What is left (about 20 minutes, needs your accounts)

Everything in this package is built and tested; nothing is deployed until these four steps are done.

1. **GitHub.** Create two empty repositories at https://github.com/new (no README, no .gitignore):
   `job-watcher` set to Public, and `resume-engine` set to **Private** (it will hold your address and your
   resume facts). Then push this package; each folder is already a git repository with one commit:
   ```
   cd job-watcher   && git remote add origin https://github.com/AhsonNoaman/job-watcher.git   && git push -u origin main
   cd ../resume-engine && git remote add origin https://github.com/AhsonNoaman/resume-engine.git && git push -u origin main
   ```
   (Or tell Claude "the repos exist" in a session that has both attached, and it pushes them.)
2. **Telegram** (section 1 below): make the bot, press Start, get the chat id. `python3 job-watcher/tools/telegram_check.py`
   prints the chat id and sends a test message once `TELEGRAM_BOT_TOKEN` is set in your shell.
3. **Secrets and variables**, on github.com: repo → Settings → Secrets and variables → Actions.
   - Both repos: secrets `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
   - `resume-engine`: secret `CLAUDE_CODE_OAUTH_TOKEN` (run `claude setup-token` on your laptop and paste what it prints)
     or `ANTHROPIC_API_KEY`; variable `WATCHER_REPO` = `AhsonNoaman/job-watcher`. The engine is live by default;
     a variable `APPLY_DRY_RUN` = `true` makes it rehearse (fill, screenshot, never submit) until you delete it.
   - `job-watcher`: secrets `RESUME_REPO` = `AhsonNoaman/resume-engine` and `DISPATCH_TOKEN` (section 4). Without
     them the applications still happen, through the resume repo's two-hourly sweep, just not within minutes.
4. **Start it**: on the `job-watcher` repo, Actions → "watch" → Run workflow. The first Telegram message says the
   watcher is live; from then on it runs every 10 minutes by itself, and the resume repo wakes up per match.

What no rule, Claude or the writer can answer gets an assumption when it follows from something you saved (Yes to
willingness and acknowledgements, the option closest to the posting for a preference, a drafted paragraph for an open
question, N/A for "please specify"), listed under "Assumed" in the Telegram message of that application. A required
question about you that nothing saved settles is not guessed: that application stops, and Telegram names the question.
Work status, citizenship and your address come from `answers.yaml` only.

Fastest way through the rest: open this folder in Claude Code and say "follow SETUP.md". By hand, you need a
GitHub account and the `gh` command (`brew install gh`, then `gh auth login`).

## 1. Telegram (5 minutes)

1. In Telegram, message **@BotFather**, send `/newbot`, pick a name. Copy the token.
2. Open the chat with your new bot and press **Start**.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy the number after `"chat":{"id":`.

Telegram carries the alerts, every PDF, and a screenshot of every filled application.

## 2. Before anything runs: the answers file

`resume-engine/apply/answers.yaml` already holds your answers. The ones worth knowing:

| Key | Value | Meaning |
|---|---|---|
| `location.current_city` | `Waterloo, Ontario, Canada` | every "where are you located" and "where do you live" question, whatever city the posting is in; relocating is a Yes everywhere |
| `location.country` | `POSTING` | a Country picker gets the posting's country: plain United States for a US posting, Canada for a Canadian one |
| `experience` | your four past employers | employer and job-title boxes, and "have you worked here before" |
| `standard.over_21`, `drivers_license`, `languages`, `military_service`, `ever_dismissed`, `education.gpa_percent` | blank | nothing is claimed: a form that insists on one stops and asks you. Fill a line in once and it is answered from then on |
| `location.street_address`, `address_city`, `postal_code` | your New York address | typed only when a form will not submit without a street address; the City/State/Zip of an address block use it too |
| `work_authorization.us.authorized` | `Yes` | |
| `work_authorization.us.needs_sponsorship` | `SET_ME` | yours to set: `Yes` or `No` |
| `education.gpa_4` | `SET_ME` | may stay; the rare form that wants a 4.0-scale GPA stops for you |

The engine never guesses work authorization or sponsorship, and it never types an address that is not yours,
whatever city the posting is in. Check the rest of the file once (school, graduation, availability, how you
heard about the company).

## 3. The resume engine (private repo)

```
cd resume-engine
git init -b main && git add -A && git commit -m "resume engine"
gh repo create resume-engine --private --source . --push
gh secret set TELEGRAM_BOT_TOKEN
gh secret set TELEGRAM_CHAT_ID
```

Claude writes the resume wording and answers the form questions the rules cannot. Give it one of:

```
claude setup-token                      # uses your Claude subscription; run in a terminal with Claude Code
gh secret set CLAUDE_CODE_OAUTH_TOKEN   # paste what it printed
```
or an API key (pay per use, roughly 2 to 5 cents per application): `gh secret set ANTHROPIC_API_KEY`.

Start in rehearsal mode so the first applications are filled and screenshotted but never submitted:

```
gh variable set APPLY_DRY_RUN -b true
gh variable set WATCHER_REPO -b "<your-github-username>/job-watcher"
```

Try it on one posting (a Greenhouse, Lever or Ashby link works best):

```
gh workflow run pipeline.yml -f url="https://job-boards.greenhouse.io/<board>/jobs/<id>" \
  -f company="Ramp" -f title="Risk Strategy Intern" -f location="New York, NY" -f family=risk
```

In about 4 minutes Telegram shows the PDF, then a screenshot of the filled form marked REHEARSAL with every
answer Claude chose listed under it. The PDF is also saved in `out/`; the row in `apply/queue.json` stays `ready`
and gets a `rehearsed` timestamp. Pick a posting you would really apply to: when you go live, this row is
submitted like any other.

## 4. The watcher (public repo)

```
cd ../job-watcher
git init -b main && git add -A && git commit -m "job watcher"
gh repo create job-watcher --public --source . --push
gh secret set TELEGRAM_BOT_TOKEN
gh secret set TELEGRAM_CHAT_ID
gh secret set EXCLUDE_COMPANY -b '^gemini'   # optional: never alert your current employer
```

Connect it to the resume engine so every P1 and P2 match gets a resume and an application:

1. GitHub, Settings, Developer settings, Fine-grained tokens, Generate new token.
   Repository access: only `resume-engine`. Permissions: Contents, Read and write.
2. Then:

```
gh secret set DISPATCH_TOKEN            # paste the token
gh secret set RESUME_REPO -b "<your-github-username>/resume-engine"
gh workflow run watch.yml
```

The first run records what is already posted and only alerts postings from the last two days.
From then on it runs every 10 minutes by itself. GitHub starts scheduled runs late when it is busy,
so expect a new posting on your phone within about 10 to 40 minutes, and the application a few
minutes after that.

## 5. Go live

When the rehearsal screenshots look right (give it a day). Every rehearsed row still marked `ready` in
`apply/queue.json` is submitted on the next run, including the one from step 3: set any you do not want to
`skipped` first (`python -m engine.apply.ledger mark <key> skipped`). Then:

```
cd ../resume-engine
gh variable set APPLY_DRY_RUN -b false
```

From now on, for each strong match the engine submits when all of these hold, and otherwise leaves the row
to you (`needs_you`):

- the resume passed every check (one page, every number in `bank.yaml`, no banned words);
- no `SET_ME` answer was needed (there are none left in `answers.yaml` today);
- the company is not in `policy.never_submit_companies` (those are never opened: Telegram gives you the job and its link)
  and its cap in `policy.caps` is not used up;
- every required question about you is settled by something saved;
- the form could be filled and the submit confirmed (a CAPTCHA goes to your computer, see 6; a form that
  the cloud browser cannot attach the resume to goes there too).

Questions are answered by a rule, by Claude, by the writer (open questions, 150 words or fewer) or, as the last
resort, by an assumption that follows from something you saved. Each submitted application gets its own
Telegram message: the screenshot, then every written and assumed answer, so you can correct `answers.yaml`
when one was wrong. Everything that did not go through in a run comes in one digest message with the reason
and the link. `apply/log.md` is the full history; `apply/log.jsonl` the same for programs. Work authorization,
sponsorship, citizenship and your address are never Claude's or an assumption's: they come from `answers.yaml`
only. A row whose submit button was pressed but never confirmed is never pressed again by a machine: check your
email for the confirmation before applying to it by hand.

## 6. Your computer, for the leftovers (optional, 5 minutes)

Forms that show a CAPTCHA to a server are marked `needs_local`. A small runner on your Mac takes
those rows, and only those, in your own Chrome, four times a day while the Mac is awake:

```
cd resume-engine
cp .env.example .env            # Telegram token and chat id; no key needed if `claude` is logged in
bash apply/local.sh --dry-run   # rehearse once; a CAPTCHA pauses for you to solve it
bash apply/install-local.sh     # schedule it (launchd, 08:10 12:40 18:10 22:10)
```

The Mac reads the same two switches from `.env`: `APPLY_DRY_RUN=true` rehearses, `APPLY_ENABLED=false` stops it,
so set them there as you set the repository variables. If the cloud cannot submit at all (every form shows it a
CAPTCHA), let the Mac do the cloud's work too: `bash apply/install-local.sh all` (it then takes the `ready` and
`check` rows as well).

Anything marked `needs_you` (a Workday, Workable, Rippling, SmartRecruiters or custom site with no adapter: the
cloud never opens those, Workday blocks datacenter browsers; an assessment; a submit the site did not confirm)
is yours: the PDF is already built, the digest message has the link. When you have done it:
`python -m engine.apply.ledger mark <key> submitted`.

## 7. The e-mailed verification code (2 minutes, makes Greenhouse applications go through by themselves)

Greenhouse (Lucid, SpaceX, Anduril, Navan, Anthropic, MongoDB, Smartsheet, Bevi...) now answers the first press of
"Submit application" with "A verification code was sent to <the e-mail on the form>", eight boxes, and only accepts
the application once the code is typed in. The engine reads that code from your inbox and types it:

1. Google Account → Security → 2-Step Verification (turn it on if it is off) → App passwords → create one named
   `resume-engine`. Google shows a 16-character password once.
2. On `resume-engine`: Settings → Secrets and variables → Actions → New repository secret:
   `GMAIL_USER` = the address the forms use (`identity.email` in `apply/answers.yaml`, today `applicant@example.com`)
   and `GMAIL_APP_PASSWORD` = that 16-character password (spaces or not).
   On your Mac, the same two lines in `resume-engine/.env`.

Done on Dec 9. If the inbox ever fails to give a code within eight minutes, the engine asks you on Telegram
("🔐 Smartsheet: ... reply with the code") and waits six minutes; a row whose code nobody could read waits as
`needs_you` and goes again by itself an hour later. Nothing is submitted until the code is in, so such a row is never a duplicate.

## 8. Ask the bot (nothing to set up)

Type to your Telegram bot. The slash is optional, and a number after a command sets how many days back:

| You type | You get |
|---|---|
| `/p1` | P1 matches from the last 7 days, newest first, each with what happened to it |
| `/p2` | P2 matches from the last 3 days (`p2 7` for a week) |
| `/recent` | P1 and P2 together, last 2 days |
| `/applied` | applications submitted, last 7 days |
| `/todo` | what is waiting for you: no adapter (Workday...), a CAPTCHA, a code nobody could read |
| `/stats` | counts for today and the week |

Each line starts with what happened: ✅ applied, ✋ needs you, 💻 for your computer (a CAPTCHA), ⏳ waiting for
the next run, 🆕 just found. The company and role are a link to the posting. The commands are also in the bot's
`/` menu.

How it works: the watcher's runs follow one another all day, and each one answers your messages while it scans,
usually within seconds. The statuses come from `applications.csv`, which the resume engine pins at the top of
the chat and refreshes after every run; its caption is a one-line summary, and tapping it opens the whole table.
Do not pin other messages in this chat: the bot reads the most recently pinned one. When the engine asks you for
an e-mailed code ("🔐 ... reply with the code"), the board shows "🔐 Waiting for your code" and the bot pauses for
up to six minutes, so your reply goes to the engine; anything you asked meanwhile is answered right after.

## Costs

- Watcher: free (public repo).
- Resume engine: about 3 minutes of Actions per application plus 1 minute per two-hourly sweep, so
  roughly 300 applications a month fit in the 2,000 free private-repo minutes. Claude on your
  subscription costs nothing extra; on an API key, a few cents per application.

## Day to day

- Too many or too few alerts: `job-watcher/filters.yaml`. A company should ring louder: `job-watcher/tiers.yaml`.
- Only P1 matches should get resumes: set the variable `TAILOR_MIN_PRIORITY` to `1` on both repos.
- Stop applying but keep building resumes: `gh variable set APPLY_ENABLED -b false` on resume-engine, and
  `APPLY_ENABLED=false` in the Mac's `.env` if you installed the local runner.
- A posting you applied to yourself: `python -m engine.apply.ledger mark <key> submitted`, so the caps, the
  one-company-a-day rule and the duplicate check know about it.
- New accomplishment or a fact changed: `resume-engine/bank.yaml`, then `python engine/doc.py`.
- Everything found so far: `job-watcher/data/latest.md`; everything applied: `resume-engine/apply/log.md`.
