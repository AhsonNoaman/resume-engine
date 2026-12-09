# apply/

| File | What it is |
|---|---|
| `answers.yaml` | the answers typed into forms, and the policy (auto-submit, caps, never-submit list) |
| `answers.test.yaml` | a fake identity for dry runs against real forms (never submits) |
| `queue.json` | one row per posting: status, resume, link, posting excerpt, what the resume step noted |
| `QUEUE.md` | the same, readable on GitHub |
| `log.jsonl`, `log.md` | every application the engine filled, with the answers it chose and a screenshot name |
| `state.json` | the watcher repo the sweep reads from |
| `shots/` | screenshots (not committed; the run's artifact and Telegram have them) |
| `local.sh`, `install-local.sh` | the runner on your Mac for CAPTCHA leftovers |
| `PLAYBOOK.md` | the manual fallback for Claude on your computer |

## Three lines of defence

1. **The cloud** (GitHub Actions, every dispatch and every six hours): Greenhouse, Lever and Ashby forms are
   filled and submitted when policy allows. Other systems are filled as far as possible and left for you.
2. **Your Mac** (`bash apply/local.sh`, scheduled by `install-local.sh`): takes `needs_local` rows (a CAPTCHA
   showed up) in your own Chrome, pausing for you to solve it.
3. **You, with Claude on your computer** (`PLAYBOOK.md`): the `needs_you` rows.

## Marking things by hand

From the repo (so the caps, the one-company-a-day rule and the duplicate check learn about it too):

```
python -m engine.apply.ledger mark <key> submitted --note "by hand"   # done by you
python -m engine.apply.ledger mark <key> skipped                      # not interested
python -m engine.apply.ledger mark <key> ready                        # try again
```

The key is the row's `key` in `queue.json` (`gh:123`, `lv:<uuid>`, `ab:<uuid>`). Commit and push `apply/`
afterwards; the next run respects it. Never edit `apply/log.md` by hand: it is regenerated from `apply/log.jsonl`.
