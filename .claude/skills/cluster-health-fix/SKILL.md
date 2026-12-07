---
name: cluster-health-fix
description: >-
  Work through findings from the cluster health report: open Forgejo issues,
  make the fixes (GitOps through Argo CD for cluster changes, SSH for node
  maintenance), re-measure each finding, and close the issue with before/after
  evidence. Use after a `cluster-health` report when Brian says "do group U",
  "fix the cyber ones", "take care of the cleanup", "do the ones you can", or
  names specific findings, and when asked to follow up on open health issues.
---

# Fixing what the health report found

A report finding is only closed when the same check that raised it passes.
Everything here serves that loop:

**issue → fix → re-measure → close with evidence**

Brian chooses the scope by group letter (S stability, U updates, C cyber,
D disk, B backups, W workloads, I inference) or by naming items. That choice
authorizes the fixes in that scope and nothing else. Findings come from
`findings.json` in the latest run under `~/git/cluster-health-reports/runs/`.

## 1. Plan the group

Load the group's findings and sort them into three piles before touching
anything:

- **Do now**: `who: claude`, reversible, no service interruption beyond a
  pod restart. Package cache cleanup, a manifest change, an sshd setting.
- **Do with a window**: needs a drain, a reboot, a control-plane restart, or
  briefly takes down something people use (DNS, Forgejo, Harbor). Say what
  will blip and for how long, and get a yes for that specific step.
- **Brian's**: `who: you`. Cables, BIOS, purchases, credentials only he has,
  and judgment calls about what a service is for. These get an issue with
  exact steps, not an attempt.

Tell Brian the plan in a few lines (what you will do now, what needs a
window, what is his) and then start on the first pile without waiting.

Some findings are not what they look like. Before acting, check the raw
evidence: a "stale" service may be something he uses daily; an unknown
listener may be an experiment he wants. When the fix would delete data or
remove access, and the finding alone does not prove it is unwanted, ask.

## 2. Open issues

One issue per fix that will be verified on its own; findings that share one
fix (the same sshd change on seven machines) share one issue.

```bash
T=.claude/skills/cluster-health/scripts/track.py
$T open a2.ssh.password-auth a3.ssh.password-auth … \
   --title "health: SSH key-only on all nodes" --body-file /tmp/body.md
```

`track.py` adds the `health` label, lists the finding IDs in the issue, and
records finding → issue in `tracking.json` in the reports repo, which is how
the next report shows `#123` beside the finding. Write the body so it stands
alone: what the report measured, why it matters, the fix, how it will be
verified. Brian's items get the same treatment with step-by-step
instructions; leave those open and assigned to him.

## 3. Make the fix

Use the path the thing is managed by. Getting this wrong means the fix is
silently reverted, or it lands outside git and is lost on the next sync.

| What | How |
|---|---|
| Anything under `clusters/`, `services/`, `observability/` that an Argo app owns | edit in git, commit, `git push origin main` (pushes Forgejo + the public GitHub mirror); Argo syncs in about three minutes |
| The few things Argo does not manage (`platform/**`, `clusters/home/gpu/**`, the Forgejo runner) | commit, then apply by hand as the directory's README says |
| Dependency PRs | the `renovate-deps` skill, not ad-hoc merges |
| Node configuration (sshd, sysctl, apt, unattended-upgrades, cleanup) | over SSH; if it should be true of every node, put it in a `scripts/node-*.sh` script and run that, so a rebuilt node gets it too |
| The VPS | over SSH (`inference-club` host); it is not in the cluster |
| GitHub repo settings (Dependabot) | `gh api` |

Things that matter on this cluster:

- **Merging is deploying.** There is no CI gate; a push to `main` reaches
  running workloads within minutes. Test before the push (`kubectl apply
  --dry-run=server`, `kustomize build`), and roll back with `git revert`,
  never `kubectl rollout undo` (selfHeal re-applies git).
- **The repo is public.** Scan every staged diff for secrets and the tailnet
  name before committing (the grep is in CLAUDE.md). Fix descriptions in
  commit messages should not read as a map of what is still vulnerable:
  say what was hardened, not what remains open.
- **One node at a time.** For anything that restarts k3s or reboots: cordon
  and drain, do the work, confirm the node is Ready and its GPU answers
  `nvidia-smi`, uncordon, then move to the next. Do a3 last: it is the only control
  plane, and the whole cluster pauses while it is down.
- **Before a reboot**, check that the NVIDIA module exists for the newest
  installed kernel (the report's `gpu.module-drift` check). A node that comes
  back without its GPU is worse than a node that is one kernel behind.
- **SSH hardening can lock you out.** Change sshd settings in a drop-in file,
  validate with `sshd -t`, reload (not restart), and prove a *new* connection
  works before closing the session you made the change from.
- **Cleanup deletes things.** `docker system prune` and removing idle
  virtualenvs are safe by construction (re-creatable). Model caches,
  Downloads and Docker volumes are not: list them with sizes and let Brian
  pick. Never prune under `/var/lib/rancher` or a k3s data-dir.
- **a2 hosts Argo CD, Forgejo, Harbor and Pi-hole.** Work that takes a2 down
  takes the deploy pipeline and LAN DNS with it; schedule it, do it last
  among the agents, and do not push fixes that depend on Argo while it is down.

Keep commits small and grouped by finding, with the issue number in the
message (`Refs #123`), so the history shows which change closed which finding.

## 4. Re-measure

```bash
.claude/skills/cluster-health/scripts/verify.py a2.ssh.password-auth a3.ssh.password-auth
```

`verify.py` re-probes just the machines involved, re-grades, and prints
`FIXED` or `STILL OPEN` per finding. This is the definition of done: the
probe that raised the finding no longer raises it. If it is still open, the
fix did not take (wrong file, Argo reverted it, service not reloaded) and
that is the next thing to work on, not something to explain away.

Also confirm you did not break the thing you touched: the service still
answers, the node is Ready, alerts are quiet. For GitOps changes, wait for
the Argo app to be Synced and Healthy before verifying.

## 5. Close with evidence

```bash
$T close 123 --body-file /tmp/result.md
```

The closing comment states what was changed (commit SHA or the command run
on which machines), the before and after values from the probe, and anything
left over. If only part of an issue is fixed, comment with `track.py note`
and leave it open.

For every change git won't show (SSH work on a node, a live `kubectl scale`,
a reboot, a hardware swap), append one line to `ops-log.md` in the reports
repo: `- YYYY-MM-DD HH:MM · machine · what and why` (UTC). Hermes reads it
when it writes a report, so it can tell a fresh fix from a live problem.

Commit `tracking.json` and `ops-log.md` in the reports repo when you are done
(`git -C ~/git/cluster-health-reports commit -am "tracking" && git -C … push`).

## 6. Report back

Tell Brian, per group: what is fixed and verified, what is waiting on a
maintenance window, what is his to do (with issue links), and anything that
turned out not to be a real problem (and that you adjusted the report rule so
it stops appearing). Offer to re-run the full report when a group is done, so
the next PDF shows the drop.

If services or architecture changed along the way, hand a change summary to
the `docs-scribe` agent as CLAUDE.md asks.

## Following up later

"Follow up on the health issues" means: `track.py list`, re-run `verify.py`
for every open tracked finding, close what now passes, and for what is still
open say why and what is needed. A finding that keeps reappearing after being
closed is a regression: reopen the issue rather than opening a new one, and
look for what is undoing the fix.
