#!/usr/bin/env bash
# node-claude-worker.sh — turn a node into a Claude Code worker.
#
# A worker is a node Brian delegates coding tasks to (headless `claude -p`
# over ssh, or a Remote Control session). It works on a branch and hands the
# result back as a Forgejo pull request; it never pushes main and never
# deploys. Workers today: x1 (primary), a1 (secondary).
#
# What this does on each node (idempotent):
#   1. /etc/hosts entry for forgejo.lan            (scripts/node-hosts.sh)
#   2. a Forgejo token for the non-admin `claude-worker` account, one per
#      node (token name worker-<node>), stored 0600 in ~/.git-credentials-forgejo
#      and wired in as the git credential helper for forgejo.lan only
#   3. clones of the working repos under ~/git, with a worker commit identity
#   4. ~/.claude/CLAUDE.md: the worker ground rules below
#
# It does NOT touch Claude Code's permission settings: what a worker may do
# without asking is Brian's call (see docs / the template printed at the end).
#
# One-time, by hand, before the first run (done 2026-12-20):
#   - the account:  forgejo admin user create --username claude-worker \
#                     --email claude-worker@forgejo.lan --random-password
#   - write collaborator on each repo in REPOS (repo Settings → Collaborators)
#
# Usage (from the Mac, in this repo):
#   scripts/node-claude-worker.sh x1 a1            # full setup
#   REPOS="home-lab stow" scripts/node-claude-worker.sh x1
# Revoke a worker: delete token worker-<node> in Forgejo (claude-worker →
# Settings → Applications) — the other workers keep working.
set -euo pipefail
cd "$(dirname "$0")/.."

REPOS="${REPOS:-home-lab stow supreme-opinions}"
[ $# -ge 1 ] || { echo "usage: $0 <node> [node...]"; exit 1; }

forgejo_cli() {  # run a forgejo admin command inside the pod, as the git user
  ssh -o ConnectTimeout=8 a3 "sudo -n k3s kubectl -n forgejo exec deploy/forgejo -- su git -c '$1'" 2>/dev/null
}

read -r -d '' RULES <<'EOS' || true
# Worker node rules

This machine is a Claude Code **worker** in Brian's home lab. Tasks arrive
from Brian's Mac (headless over ssh, or through Remote Control) and results go
back as Forgejo pull requests.

- Work only inside `~/git/<repo>`. Start every task from an up-to-date default
  branch: `git fetch origin && git switch -c worker/<short-slug> origin/main`
  (or `git worktree add` when another task is already using the checkout).
- **Never push to `main`** and never force-push. Push your branch, then open a
  pull request against `main` on Forgejo and report its URL as the last line
  of your answer.
- Open the PR with the Forgejo API (there is no `gh`/`tea` here):
  `TOKEN=$(printf 'protocol=https\nhost=forgejo.lan\n\n' | git credential fill | sed -n 's/^password=//p')`
  then `POST https://forgejo.lan/api/v1/repos/brian/<repo>/pulls` with
  `title`, `head`, `base: main`, `body`. Never print the token.
- You commit as `claude-worker`. Keep commits small and logically grouped,
  and say in the PR body what you verified and what you could not.
- **Do not deploy or change the cluster.** No `kubectl apply/delete`, no
  `helm`, no `sudo`, no package installs, no changes outside the repo. If the
  task needs any of that, stop and say so in the PR or your answer.
- The repos are public or mirrored: never commit secrets, tailnet names or
  100.x addresses. Each repo's own CLAUDE.md still applies and wins on detail.
- If the task is unclear or blocked, do not guess: push what you have (if
  anything), explain the blocker, and stop.
EOS

for n in "$@"; do
  echo "== $n"
  ssh -o ConnectTimeout=8 "$n" 'sudo -n bash -s' < scripts/node-hosts.sh

  if ssh "$n" 'test -s ~/.git-credentials-forgejo'; then
    echo "   token: already present (delete ~/.git-credentials-forgejo to re-issue)"
  else
    TOK=$(forgejo_cli "forgejo admin user generate-access-token --username claude-worker --token-name worker-$n --scopes write:repository,write:issue,read:user --raw" | tail -1)
    [ ${#TOK} -ge 30 ] || { echo "   token: could not create (does worker-$n already exist in Forgejo?)"; exit 1; }
    printf '%s\n' "$TOK" | ssh "$n" 'read -r T; umask 077; printf "https://claude-worker:%s@forgejo.lan\n" "$T" > ~/.git-credentials-forgejo'
    unset TOK
    echo "   token: issued as worker-$n"
  fi

  ssh "$n" "
    set -e
    git config --global credential.https://forgejo.lan.helper \"store --file=\$HOME/.git-credentials-forgejo\"
    git config --global credential.https://forgejo.lan.username claude-worker
    mkdir -p ~/git ~/.claude && cd ~/git
    for r in $REPOS; do
      [ -d \$r/.git ] || git clone -q https://forgejo.lan/brian/\$r.git
      git -C \$r config user.name 'Claude Worker ($n)'
      git -C \$r config user.email claude-worker@forgejo.lan
      echo \"   repo: \$r @ \$(git -C \$r log -1 --format=%h)\"
    done
    printf '%s\n' $(printf '%q' "$RULES") > ~/.claude/CLAUDE.md
    echo \"   rules: ~/.claude/CLAUDE.md (\$(wc -l < ~/.claude/CLAUDE.md) lines)\"
  "
done
