---
name: cluster-health
description: >-
  Produce Brian's computer + cluster health report: probe every machine
  (a1, a2, a3, spark, blade, x1, t430, the inference.club VPS, the Mac) and
  the k3s cluster for crashes, hardware trouble, pending updates, security
  posture, disk/cleanup, backups, workloads and Inference Club services, then
  publish a 3-page PDF with grouped, actionable findings. Use when asked to
  "run my (computer / cluster) health report", "how are my computers doing",
  "check the health / security posture of the cluster", "daily report", or
  for a health check of one machine. Fixing what the report finds is the
  companion skill `cluster-health-fix`.
---

# Cluster health report

The goal is a report Brian can read in five minutes and act on by saying a
letter: what is wrong with each computer, what to do about it, and which of
those things Claude can go and fix. It is meant to be run often (eventually
daily), so it has to be fast, repeatable, and comparable run to run.

The scripts do the measuring and the grading. Your job is the part a script
cannot do: decide what matters most today, say it plainly, and catch anything
the thresholds missed or got wrong.

## How it fits together

| Step | Script | Output |
|---|---|---|
| 1. Collect | `scripts/collect.sh` | `<run>/raw/<machine>.json`, `cluster.json` (about 90 s, all in parallel) |
| 2. Grade | `scripts/evaluate.py` | `<run>/findings.json`: findings with stable IDs, severity, group, who can fix |
| 3. Narrate | you | `<run>/narrative.json` |
| 4. Render | `scripts/render.py` | `<run>/report.html` + `report.pdf` (exactly 3 pages) |
| 5. Publish | `scripts/publish.sh` | Paperless + private Forgejo repo |

Runs live in `~/git/cluster-health-reports/runs/<YYYY-MM-DD-HHMM>/`, a clone
of the **private, Forgejo-only** repo `brian/cluster-health-reports`. Reports
contain open ports, missing patches and crash details, so they never go in
the public home-lab repo and never to GitHub. If the clone is missing:
`git clone https://forgejo.lan/brian/cluster-health-reports.git ~/git/cluster-health-reports`.

Machines and their type are listed in `inventory.tsv`; what "healthy" means
for each type is in `checklists/<profile>.md` (read the relevant one when a
finding looks odd, or when Brian asks why something was flagged).

All probes are read-only. They run over SSH with sudo on the Linux boxes and
locally on the Mac, and they never collect secret values or tailnet names.

## Running it

```bash
S=.claude/skills/cluster-health/scripts
$S/collect.sh                 # prints the run dir; also remembered for the next steps
$S/evaluate.py                # prints the finding counts per group
# ... write narrative.json (below) ...
$S/render.py                  # report.html + report.pdf
$S/publish.sh                 # Paperless + Forgejo, prints the links
```

Each later script defaults to the run `collect.sh` just made. For one machine
only ("how is a3 doing?"), still collect everything (it is 90 seconds) and
answer from that machine's findings and raw file; skip render/publish unless
asked for the report.

### Before you trust the numbers

- **Unreachable machines.** `collect.sh` prints `UNREACHABLE` for a box it
  could not probe. a2 dual-boots into Windows, so for a2 that is normal;
  for anything else it is itself the top finding. Do not present a report
  that silently omits a machine: say which ones did not answer.
- **Probe errors.** A section that failed carries `probe_error` in the raw
  JSON. Fix the probe (they are plain Python) rather than reporting around it.
- **kubectl from the Mac.** The cluster probe falls back to running kubectl
  on a3 over SSH when local kubectl fails ("no route to host" from macOS
  Local Network privacy). That is expected, and it shows up as a finding on
  the Mac, not as a cluster problem.

### Read the findings before writing anything

Open `findings.json` and look at the critical and high items against the raw
data. The evaluator is deterministic and literal; you are the check on it.

- **False positives.** If a finding is wrong (a pattern matched a harmless
  log line, an expected service is flagged as unexpected), fix the rule in
  `evaluate.py` or the pattern in `node_probe.py`, re-run, and tell Brian
  what you changed. Do not just leave it out of the prose: it would come
  back tomorrow.
- **Things the rules missed.** Skim each machine's raw file for anything
  alarming that produced no finding (a new kernel message, a container that
  should not be there, a disk filling fast). Add a rule if it will recur.
- **Causes, not symptoms.** Where several findings share a cause (one flaky
  WiFi link behind link flaps, NotReady and unclean shutdowns), say so in the
  narrative so Brian fixes one thing instead of three.

A few minutes of follow-up probing over SSH is fine when it turns a vague
finding into a specific one ("which pod is the chrome-headless being
OOM-killed in?"). Keep it read-only.

## The narrative

Write `<run>/narrative.json`. This is the only prose in the report, so it
carries the judgment:

```json
{
  "headline": "One node keeps crashing; two machines are overdue for patches",
  "lead": "Two or three sentences: the state of the fleet, the one or two things that matter, what changed since last time.",
  "do_first": [
    {"title": "…", "why": "one sentence: the consequence and the fix", "group": "S"}
  ],
  "group_notes": {"C": "one line of context for the group, only where it helps"},
  "inference_note": "optional replacement for the legend under the service map",
  "verdict": "optional replacement for the closing how-to box"
}
```

- `headline` is the gradient line under the date: under 70 characters, the
  actual situation, not a count.
- `do_first` is at most five items, ranked by what would hurt most if left,
  not by severity label alone. A medium that takes one command can outrank a
  high that needs a hardware purchase. Name the machine.
- Write for someone reading on a phone the next morning: full sentences, the
  machine's name, the consequence, the fix. No finding IDs in prose.
- When a previous run exists, the lead should say what got fixed and what is
  new (`resolved_since_previous`, and findings with `state: new`).

## Checking the render

`render.py` must produce exactly three pages with nothing cut off. Rasterize
and look at every page before publishing:

```bash
pdftoppm -r 70 -png <run>/report.pdf <run>/pg     # then Read pg-1.png, pg-2.png, pg-3.png
rm <run>/pg-*.png                                 # do not publish the previews
```

Pages are fixed-height with overflow hidden, so too much content disappears
off the bottom instead of flowing to a fourth page. If a page is clipped,
shorten the narrative first, then lower the per-group row caps in
`page_groups()`.

Before judging, skim `ops-log.md` in the reports repo (hands-on changes
outside git) and recent `git log`: a finding whose cause was just fixed
ranks as "watch", not "do first". Hermes runs the same report with
`scripts/hermes-report.sh`, which prints that context for it.

## Publishing and reporting back

`publish.sh` refuses to run if anything credential-shaped or a tailnet name is
in the run directory, then:

- drops the PDF into Paperless (title `Cluster health report <run>`),
- commits the run to `brian/cluster-health-reports`, refreshes `latest/`, and
  rebuilds the README index.

Give Brian the links it prints (LAN and tailnet forms of the same Forgejo
URL; the tailnet name is in Vaultwarden, never write it into a file) plus a
short summary in chat: the headline, the do-first list, and the group letters
with how many items in each Claude can take. Then stop: fixing is a separate,
explicit step, and each group is a decision for Brian.

When he picks a group ("do group U", "fix the SSH ones"), switch to the
`cluster-health-fix` skill.

## Improving the report

This skill is meant to get better with use. When Brian gives feedback, change
the thing that produced the problem:

| Feedback | Where to change |
|---|---|
| "this isn't a problem for that machine" | `inventory.tsv` `expect` column, or the rule in `evaluate.py` |
| "check for X too" | a probe (`node_probe.py`, `mac_probe.py`, `cluster_probe.py`) plus a rule in `evaluate.py`, and a row in the matching checklist |
| "too noisy / too long" | severity or roll-up in `evaluate.py` / `ROLLUPS` in `render.py` |
| "show me Y" | `render.py` |
| new machine | one row in `inventory.tsv` (and an SSH host alias) |

Keep three properties intact while changing things: probes stay read-only,
finding IDs stay stable (`<machine>.<check>`; the fix skill and the
run-to-run comparison depend on them), and the PDF stays three pages.
