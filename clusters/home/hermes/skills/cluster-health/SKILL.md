---
name: cluster-health
description: "Run Brian's cluster health report: probe every machine and the k3s cluster, grade the findings, write the narrative, render the 3-page PDF and publish it to Paperless and the private Forgejo repo. Use when asked to run the health report, check how the cluster or the computers are doing, or for the daily report."
version: 1.0.0
platforms: [linux]
metadata:
  hermes:
    tags: [infrastructure, monitoring, kubernetes, report]
    related_skills: [home-cluster, vaultwarden]
---

# cluster-health: the health report, run from Hermes

Scripts do the measuring and grading. Your job is the part a script can't do:
read the findings, decide what matters most today, and say it plainly in
`narrative.json`. Everything runs through one driver:

```sh
D=/opt/data/git/home-lab/.claude/skills/cluster-health/scripts/hermes-report.sh
```

`collect` pulls the latest scripts each run. Only if `/opt/data/git/home-lab`
does not exist at all, clone it once first:

```sh
mkdir -p /opt/data/git && git -C /opt/data/git -c http.sslCAInfo=/etc/mkcert/rootCA.pem \
  -c http.extraHeader="Authorization: Basic $(printf 'hermes:%s' "$(vault-secret forgejo-gitops)" | base64 -w0)" \
  clone https://forgejo.lan/brian/home-lab.git
```

## Steps

1. **Collect and grade** (about 2 minutes):
   `bash $D collect`
   It prints the run directory, the finding counts, every critical/high/medium
   finding with its evidence, and what was resolved since the previous run,
   then a **CONTEXT** block (see "Using the context" below).
   - A machine marked `UNREACHABLE` is itself a finding unless it is a2
     (dual-boot, often in Windows) or blade (laptop, often off).
   - `m1: skipped` is expected: the Mac can't be probed from the cluster.
2. **Read the CONTEXT block, then check the important findings against the
   raw data** before writing.
   Raw files: `<run>/raw/<machine>.json`, `<run>/raw/cluster.json`; graded:
   `<run>/findings.json`. Look for causes shared by several findings (one
   WiFi link behind link flaps + NotReady + unclean shutdowns: one fix, not
   three). Keep follow-up probing read-only (kubectl get/describe/logs,
   Prometheus queries).
3. **Write `<run>/narrative.json`** (schema below) with `write_file`.
4. **Render**: `bash $D render`. It must print `pages: 3`. If it is not 3,
   shorten the narrative and render again.
5. **Publish**: `bash $D publish`. Report the links it prints.
6. **Reply to Brian**: the headline, the do-first list, and per group letter
   how many items Claude can fix. Do not start fixing anything: fixing is a
   separate, explicit request.

## narrative.json

```json
{
  "headline": "under 70 characters: the actual situation, not a count",
  "lead": "2-3 sentences: state of the fleet, the one or two things that matter, what changed since the previous run",
  "do_first": [
    {"title": "short imperative, names the machine", "why": "one sentence: the consequence and the fix", "group": "S"}
  ],
  "group_notes": {"C": "one line of context, only where it helps"}
}
```

- Groups: S stability, U updates, C cyber, D disk, B backups, W workloads,
  I inference.
- `do_first`: at most 5, ranked by what would hurt most if left alone, not by
  severity label alone. A medium that takes one command can outrank a high
  that needs new hardware.
- Write for someone reading on a phone: full sentences, machine names, the
  consequence and the fix. No finding IDs in prose. No numbers you did not
  see in the findings or raw data.

## Using the context

The findings are a snapshot; the CONTEXT block is what Brian already knows.
A good report connects the two:

- **Recent changes explain findings.** If the ops log or a commit from the
  last few days already addressed a finding's cause (a model was parked, a
  limit lowered, a node rebooted on purpose), say so and rank it as "watch",
  not "do first". Check the finding's own timestamp against the change.
- **Known constraints are not news.** Long-standing, accepted conditions in
  CLAUDE.md (a3 on WiFi, a2/blade/spark often off, a1 and t430 sharing the
  Netgear path) belong in `do_first` only if they got worse or caused
  something this run. Use them to explain causes: if a1 and t430 both show
  network trouble, suspect the shared Netgear/switch before a NIC.
- **Open health issues:** if a finding already has a Forgejo issue, mention
  the number rather than presenting it as newly discovered.
- **Previous report:** the lead says what changed since it, by its date.
  Never describe runs that aren't listed there.
- **Numbers:** copy counts from "Exact numbers"; never recount by hand. Only
  state a duration if both timestamps appear in the data.
- **Headline:** proportionate. Two unclean shutdowns in 30 days is "a1 had
  two unclean shutdowns", not "a1 is crashing". If you don't know a cause,
  say it is unknown rather than guessing one.

## Working efficiently (unattended runs have a turn limit)

- In a one-shot or cron run nobody can approve flagged commands, so heredocs,
  `python3 -c`, `execute_code` and writes to `~/.ssh` are blocked. To analyse
  JSON, `write_file` a small script to `/opt/data/cache/scratch/` and run it
  with `python3 <file>`.
- Trust the driver's summary first; open raw files only for the findings you
  will put in `do_first`.
- If `collect` shows most machines `UNREACHABLE` or Prometheus down, the probe
  itself is broken (key, SSH config, RBAC): stop and report that, do not
  patch around it.

## Ground rules

- Read-only. Never change nodes, workloads or git while running the report.
- Never put a secret, token or tailnet name (`*.ts.net`, `100.x` IPs) in the
  narrative; `publish` refuses to run if one is present.
- If a script fails, report the error output instead of working around it.
