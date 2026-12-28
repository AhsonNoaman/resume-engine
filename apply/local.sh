#!/usr/bin/env bash
# The apply step on your own computer: your Chrome, your IP, CAPTCHAs you can solve.
# By default it takes only the rows the cloud handed over (needs_local). With --all it also
# takes the ready and check rows, i.e. it does the cloud's work too.
#
#   bash apply/local.sh                  # CAPTCHA leftovers (needs_local)
#   bash apply/local.sh --all            # plus everything waiting (ready, check)
#   bash apply/local.sh --dry-run --all  # fill and screenshot, never submit, record nothing
#   bash apply/local.sh --key gh:123     # one posting
#
# Reads .env in the repo root: TELEGRAM_*, ANTHROPIC_API_KEY (or nothing when `claude` is logged in),
# and the same two switches as the cloud: APPLY_DRY_RUN=true rehearses, APPLY_ENABLED=false stops.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

merge_or_abort() {   # finish a rebase that stopped on apply/ state, every replayed commit of it, or step back and say so
  local i
  for i in $(seq 1 20); do
    [ -d .git/rebase-merge ] || [ -d .git/rebase-apply ] || return 0
    python3 engine/merge_state.py || break
    if ! GIT_EDITOR=true git rebase --continue; then
      # it stopped again: on the next unpushed commit (the loop merges that one too), or on one the merge left empty
      if [ -z "$(git diff --name-only --diff-filter=U)" ] && git diff --cached --quiet; then git rebase --skip || true; fi
    fi
  done
  git rebase --abort || true
  return 1
}

if ! git pull -q --rebase --autostash; then
  merge_or_abort || { echo "[local] could not bring the repo up to date; stopping before anything is applied"; exit 1; }
fi
python3 - <<'PY' || { echo "[local] apply/queue.json is not valid JSON; fix it (or git checkout the file) before applying"; exit 1; }
import json; json.load(open("apply/queue.json"))
PY
if [ ! -d .venv ]; then python3 -m venv .venv; fi
# shellcheck disable=SC1091
. .venv/bin/activate
pip install -q -r requirements.txt
if [ -f .env ]; then set -a; . ./.env; set +a; fi
export APPLY_CHANNEL="${APPLY_CHANNEL:-chrome}"

status=0
python -m engine.apply.run --where local "$@" || status=$?

git add -A apply out
if ! git diff --cached --quiet; then
  git commit -q -m "apply (local): $(date -u +%FT%RZ)"
  for i in 1 2 3; do
    if git pull -q --rebase --autostash || merge_or_abort; then
      if git push -q; then break; fi
    fi
    sleep $((i * 10))
    [ "$i" = 3 ] && echo "[local] push failed three times; the commit stays here and goes out next run"
  done
fi
git pull -q --rebase --autostash || merge_or_abort || true   # the newest queue, also when nothing was committed here
python -m engine.apply.board || true             # the pinned applications.csv the Telegram bot reads
exit "$status"
