#!/usr/bin/env python3
"""Render findings.json into the 3-page report (report.html, then report.pdf).

  render.py <run-dir> [--no-pdf]

Page 1  the fleet: one card per computer + what to do first
Page 2  action groups S/U/C/D/B/W: say "do group U" and Claude takes it
Page 3  Inference Club map, cyber-posture scorecard, change since last run

Everything on the page comes from findings.json except the prose, which is
read from <run-dir>/narrative.json when Claude has written one:
  {"headline": "...", "lead": "...", "do_first": [{"title","why","group"}],
   "group_notes": {"S": "..."}, "inference_note": "..."}
"""
import html
import json
import os
import re
import subprocess
import sys
import time

SEV = ["critical", "high", "medium", "low", "info"]
SEV_COLOR = {"critical": "var(--crit)", "high": "var(--high)", "medium": "var(--med)",
             "low": "var(--low)", "info": "var(--dim)", "ok": "var(--ok)", "offline": "var(--dim)"}
STATUS_WORD = {"critical": "Act now", "high": "Needs work", "medium": "Fair", "low": "Good",
               "ok": "Healthy", "offline": "Offline"}
PROFILE_LABEL = {"gpu-workstation": "GPU workstation", "dgx-spark": "DGX Spark", "laptop": "Laptop node",
                 "cloud-vps": "Cloud VPS", "mac": "MacBook"}
# How the same finding on several machines collapses into one line.
ROLLUPS = {
    "cleanup": ("Space that can be reclaimed safely", r"About (\d+) GB", "{} GB"),
    "apt.pending": ("Routine package updates waiting", r"^(\d+)", "{}"),
    "apt.security": ("Security updates waiting", r"^(\d+)", "{}"),
    "reboot-required": ("Reboot needed to finish updates", r"up (\d+) days", "up {} d"),
    "firmware": ("Firmware updates available", r"^(\d+)", "{}"),
    "net.flapping": ("Network link drops many times a day", r"about (\d+)", "{}×/day"),
    "net.wifi": ("Server uplink is WiFi, not cable", None, ""),
    "crash.unclean-boots": ("Unclean shutdowns in the last 30 days", r"^(\d+)", "{}"),
    "thermal.max": ("Ran hot in the last 24 hours", r"(\d+) °C", "{} °C"),
    "exposed.vnc": ("VNC desktop open to the whole LAN", None, ""),
    "exposed.host-docker": ("Host Docker containers published on the LAN, outside GitOps", None, ""),
    "exposed.fileshare": ("File-sharing daemons listening", None, ""),
    "tailscale.logged-out": ("Tailscale installed but logged out", None, ""),
    "ssh.password-auth": ("SSH still accepts passwords", None, ""),
    "disk.root": ("Root disk filling up", r"(\d+)% full", "{}%"),
    "lockup-guard": ("Kernel lockup guard not active", None, ""),
}
E = html.escape


def rollup(findings):
    rows, index = [], {}
    for f in findings:
        key = f["id"].split(".", 1)[1]
        k = (f["group"], key)
        if key in ROLLUPS and k in index:
            index[k]["members"].append(f)
            continue
        row = {"group": f["group"], "key": key, "members": [f]}
        if key in ROLLUPS:
            index[k] = row
        rows.append(row)
    out = []
    for r in rows:
        m = r["members"]
        first = min(m, key=lambda f: SEV.index(f["severity"]))
        if len(m) == 1:
            out.append({**first, "nodes": [(first["node"], "")]})
            continue
        title, pat, fmt = ROLLUPS[r["key"]]
        nodes = []
        for f in sorted(m, key=lambda f: SEV.index(f["severity"])):
            mm = re.search(pat, f["title"]) if pat else None
            nodes.append((f["node"], fmt.format(mm.group(1)) if mm else ""))
        if pat and fmt.endswith("GB"):
            total = sum(int(re.search(pat, f["title"]).group(1)) for f in m if re.search(pat, f["title"]))
            title = f"{total} GB can be reclaimed safely"
        who = "claude" if all(f["who"] == "claude" for f in m) else ("you" if all(f["who"] == "you" for f in m) else "both")
        out.append({**first, "title": title, "nodes": nodes, "who": who,
                    "issue": next((f.get("issue") for f in m if f.get("issue")), None),
                    "state": "new" if any(f.get("state") == "new" for f in m) else first.get("state")})
    out.sort(key=lambda f: (SEV.index(f["severity"]), -len(f["nodes"])))
    return out


def bar(pct, label, value, color=None):
    pct = max(0, min(100, pct or 0))
    color = color or ("var(--crit)" if pct >= 92 else "var(--high)" if pct >= 82 else "var(--blue)")
    return (f'<div class="bar"><span class="bl">{E(label)}</span><span class="bt"><i style="width:{pct:.0f}%;'
            f'background:{color}"></i></span><span class="bv">{E(value)}</span></div>')


def dot(sev):
    return f'<i class="dot" style="background:{SEV_COLOR[sev]}"></i>'


def computer_card(name, c, top):
    f = c["facts"]
    status = c["status"]
    col = SEV_COLOR[status]
    if f.get("unreachable"):
        return (f'<div class="pc off"><div class="pch"><b>{E(name)}</b><span class="role">{E(PROFILE_LABEL.get(c["profile"], c["profile"]))}</span>'
                f'<span class="pill" style="color:{col};border-color:{col}">Offline</span></div><p class="mut small">Could not be reached for this run.</p></div>')
    bars = []
    disks = sorted(f.get("disks", []), key=lambda d: -(d.get("pct") or 0))
    if disks:
        d = disks[0]
        bars.append(bar(d["pct"], "disk " + d["mount"][:9], f'{d["pct"]}% · {d["free_gb"]} GB free'))
    if f.get("mem_used_pct") is not None:
        bars.append(bar(f["mem_used_pct"], "memory", f'{f["mem_used_pct"]}% of {f["mem_total_gb"]} GB', "var(--purple)" if f["mem_used_pct"] < 92 else None))
    g = f.get("gpu")
    if g and g.get("total_gb"):
        bars.append(bar(100 * g["used_gb"] / g["total_gb"], "VRAM", f'{g["used_gb"]:.0f}/{g["total_gb"]} GB · {g["temp"]:.0f}°C', "var(--ok)"))
    elif g:
        bars.append(bar(f.get("mem_used_pct", 0), "VRAM", f'unified · {g["temp"]:.0f}°C', "var(--ok)"))
    elif f.get("cpu_avg_24h") is not None:
        bars.append(bar(f["cpu_avg_24h"], "CPU 24h", f'{f["cpu_avg_24h"]:.0f}% avg', "var(--ok)"))
    tags = []
    if f.get("unclean_boots_30d"):
        tags.append(f'<span class="t r">{f["unclean_boots_30d"]} crash{"es" if f["unclean_boots_30d"] > 1 else ""}</span>')
    if f.get("security_updates"):
        tags.append(f'<span class="t o">{f["security_updates"]} sec updates</span>')
    elif f.get("updates"):
        tags.append(f'<span class="t">{f["updates"]} updates</span>')
    if f.get("reboot_required"):
        tags.append('<span class="t o">reboot owed</span>')
    if c["profile"] not in ("mac",) and f.get("link"):
        wifi_bad = f["link"] == "wifi" and "wifi-ok" not in c.get("expect", "") and c["profile"] != "cloud-vps"
        tags.append(f'<span class="t {"o" if wifi_bad else ""}">{f["link"]}</span>')
    if f.get("reclaim_safe_gb", 0) >= 15:
        tags.append(f'<span class="t g">{f["reclaim_safe_gb"]} GB reclaimable</span>')
    kern = (f.get("kernel") or "").replace("-generic", "").replace("-nvidia", "")
    sub = " · ".join(x for x in [E((f.get("product") or "")[:22]) if c["profile"] in ("mac", "dgx-spark", "laptop") else "",
                                 E(kern or (f.get("os") or "")), f'up {f.get("uptime_d", 0):.0f} d'] if x)
    issue = f'<p class="top">{dot(top["severity"])}{E(top["title"])}</p>' if top else '<p class="top okc">Nothing needs attention.</p>'
    role = c["role"] if c["role"] not in ("agent", "workstation") else PROFILE_LABEL.get(c["profile"], c["profile"])
    return (f'<div class="pc" style="border-top-color:{col}"><div class="pch"><b>{E(name)}</b><span class="role">{E(role)}</span>'
            f'<span class="pill" style="color:{col};border-color:{col}">{STATUS_WORD[status]}</span></div>'
            f'<div class="sub">{sub}</div>{"".join(bars)}<div class="tags">{"".join(tags)}</div>{issue}</div>')


def finding_row(f):
    nodes = ""
    if len(f["nodes"]) > 1 or f["nodes"][0][0] != "cluster":
        nodes = '<span class="nodes">' + " ".join(
            f'<span class="nd">{E(n)}{(" " + E(v)) if v else ""}</span>' for n, v in f["nodes"]) + "</span>"
    who = {"claude": '<span class="who c">Claude</span>', "you": '<span class="who y">you</span>',
           "both": '<span class="who c">Claude</span><span class="who y">+ you</span>'}[f["who"]]
    extra = f' <span class="who i">#{f["issue"]}</span>' if f.get("issue") else ""
    new = ' <span class="who n">new</span>' if f.get("state") == "new" else ""
    # Evidence only where it earns the space: single-machine critical/high rows.
    ev = f["evidence"] if len(f["nodes"]) == 1 and f["severity"] in ("critical", "high") else ""
    if len(ev) > 150:
        ev = ev[:150].rsplit(" ", 1)[0] + "…"
    body = E((ev + " " if ev else ""))
    return (f'<div class="fr">{dot(f["severity"])}<div><div class="ft">{E(f["title"])}{new}{extra} {who}</div>'
            f'{nodes}<div class="fx">{body}<b>Fix:</b> {E(f["fix"])}</div></div></div>')


def page_groups(d, rolled, notes):
    blocks = []
    for g in ("S", "C", "U", "D", "W", "B"):
        rows = [f for f in rolled if f["group"] == g and f["severity"] != "info"]
        meta = d["groups"][g]
        if not rows:
            blocks.append((1.5, f'<div class="grp"><div class="gh"><span class="gl">{g}</span><b>{E(meta["title"])}</b>'
                                f'<span class="gc okc">all clear</span></div></div>'))
            continue
        main = [f for f in rows if f["severity"] in ("critical", "high", "medium")]
        low = [f for f in rows if f["severity"] == "low"]
        cap = {"S": 5, "C": 6, "U": 5, "D": 3, "W": 3, "B": 2}[g]
        shown, hidden = main[:cap], main[cap:]
        c = meta["counts"]
        counts = " ".join(f'<span style="color:{SEV_COLOR[s]}">{c[s]} {s[:4] if s != "low" else s}</span>' for s in ("critical", "high", "medium", "low") if c[s])
        also = ""
        rest = hidden + low
        if rest:
            also = '<div class="also"><b>Also:</b> ' + " · ".join(
                E(f["title"]) + (f' <span class="dim">({", ".join(n for n, _ in f["nodes"])})</span>' if f["nodes"][0][0] != "cluster" or len(f["nodes"]) > 1 else "")
                for f in rest[:7]) + (f' · +{len(rest) - 7} more' if len(rest) > 7 else "") + "</div>"
        note = f'<p class="gn">{E(notes.get(g, ""))}</p>' if notes.get(g) else ""
        def lines(f):  # rough rendered height of one row, in text lines
            ev = f["evidence"] if len(f["nodes"]) == 1 and f["severity"] in ("critical", "high") else ""
            has_nodes = len(f["nodes"]) > 1 or f["nodes"][0][0] != "cluster"
            return 0.7 + (len(f["title"]) + 12) / 46 + (1.1 if has_nodes else 0) + (min(len(ev), 150) + len(f["fix"]) + 5) / 64
        rest_len = sum(len(f["title"]) + 14 for f in rest[:7])
        weight = 2.2 + sum(lines(f) for f in shown) + (0.6 + rest_len / 66 if rest else 0) + (len(notes.get(g, "")) / 62 + 0.4 if note else 0)
        blocks.append((weight, f'<div class="grp"><div class="gh"><span class="gl">{g}</span><b>{E(meta["title"])}</b>'
                               f'<span class="gc">{counts}</span><span class="say">“do group {g}”</span></div>{note}'
                               + "".join(finding_row(f) for f in shown) + also + "</div>"))
    # Two explicit columns, filled greedily, so neither runs off the page.
    cols, load = [[], []], [0, 0]
    for w, block in sorted(blocks, key=lambda b: -b[0]):
        i = 0 if load[0] <= load[1] else 1
        cols[i].append(block)
        load[i] += w
    return "".join(f'<div>{"".join(c)}</div>' for c in cols)


def inference_table(d):
    inf = d["inference"]
    vram = {}
    for v in inf.get("vram_by_pod", []):
        pod = v["labels"].get("pod", "")
        vram[pod.rsplit("-", 2)[0]] = vram.get(pod.rsplit("-", 2)[0], 0) + v["gib"]
    infra = ("agent", "firecrawl-nuq", "firecrawl-redis", "firecrawl-rabbitmq", "firecrawl-playwright")
    by_box = {}
    for dep in inf.get("deployments", []):
        if dep["name"].startswith(infra):
            continue
        by_box.setdefault(dep["box"], []).append(dep)
    rows = []
    order = ["spark", "a1", "a2", "a3", "blade", "x1", "t430"]
    for box in sorted(by_box, key=lambda b: order.index(b) if b in order else 99):
        f = d["computers"].get(box, {}).get("facts", {})
        g = f.get("gpu") or {}
        if g.get("total_gb"):
            meter = bar(100 * g["used_gb"] / g["total_gb"], g["name"][:14], f'{g["used_gb"]:.0f}/{g["total_gb"]} GB', "var(--ok)")
        elif g:
            used = sum(v for k, v in vram.items() if any(x["name"] == k for x in by_box[box]))
            meter = bar(100 * used / max(f.get("mem_total_gb", 1), 1), "GB10 unified", f'{used:.0f}/{f.get("mem_total_gb", 0)} GB', "var(--ok)")
        else:
            meter = '<span class="dim small">CPU only</span>'
        run, park = [], []
        for dep in sorted(by_box[box], key=lambda x: x["name"]):
            ok = dep["ready"] >= dep["want"] > 0
            v = vram.get(dep["name"])
            label = E(dep["name"]) + (f' <i>{E(dep["type"])}</i>' if dep["type"] else "") + (f' <u>{v:.0f} GB</u>' if v else "")
            if dep["want"] == 0:
                park.append(f'<span class="sv p">{label}</span>')
            else:
                run.append(f'<span class="sv {"r" if ok else "x"}">{label}</span>')
        rows.append(f'<tr><td class="bx"><b>{E(box)}</b>{meter}</td><td>{"".join(run) or "<span class=dim>-</span>"}</td>'
                    f'<td>{"".join(park) or "<span class=dim>-</span>"}</td></tr>')
    deps = [x for x in inf.get("deployments", []) if not x["name"].startswith(infra)]
    running = sum(1 for x in deps if x["want"] > 0 and x["ready"] >= x["want"])
    parked = sum(1 for x in deps if x["want"] == 0)
    def chip(label, val):
        ok = val.startswith(("200", "30"))
        ms = f'{float(val.split()[1]) * 1000:.0f} ms' if ok and len(val.split()) > 1 else (val.split(" ")[0] or "timeout")
        return f'<div class="chip"><b style="color:{"var(--ok)" if ok else "var(--crit)"}">{"●"}</b> {E(label)} <b>{ms}</b></div>'
    cloud = inf.get("cloud_containers", [])
    up = sum(1 for c in cloud if len(c) > 1 and c[1].startswith("Up"))
    agents = inf.get("agents", {})
    agent_ok = sum(1 for a in agents.values() if not a.get("registration_errors"))
    chips = (chip("club.lan (local)", inf.get("club_lan", "")) + chip("inference.club (cloud)", inf.get("inference_club_cloud", ""))
             + f'<div class="chip">cloud containers <b>{up}/{len(cloud)} up</b></div>'
             + f'<div class="chip">agents registered <b>{agent_ok}/{len(agents)}</b></div>'
             + f'<div class="chip">services <b>{running} running</b> · {parked} parked</div>')
    table = ('<table class="inf"><tr><th style="width:27%">Computer · GPU memory</th><th>Running now</th><th style="width:26%">Parked (scaled to 0)</th></tr>'
             + "".join(rows) + "</table>")
    return chips, table


def posture_block(d):
    rows = []
    for p in d["posture"]:
        pct = 100 * p["have"] / p["of"] if p["of"] else 0
        col = "var(--ok)" if pct >= 99 else "var(--med)" if pct >= 50 else "var(--crit)"
        val = ("yes" if p["have"] else "no") if p["of"] == 1 else f'{p["have"]}/{p["of"]}'
        rows.append(f'<div class="ps"><span class="pl">{E(p["control"])}</span><span class="bt"><i style="width:{max(pct, 3):.0f}%;background:{col}"></i></span>'
                    f'<span class="pv" style="color:{col}">{val}</span></div>')
    return '<div class="psg">' + "".join(rows) + "</div>"


def utilization(d):
    per = d["cluster"].get("per_node", {})
    pods = {}
    rows = []
    def cell(v, unit="%", hot=None):
        if v is None:
            return "<td class=dim>-</td>"
        col = "var(--crit)" if hot and v >= hot[1] else "var(--high)" if hot and v >= hot[0] else "var(--blue)"
        return f'<td><span class="bt"><i style="width:{min(v, 100):.0f}%;background:{col}"></i></span>{v:.0f}{unit}</td>'
    for name in ("a3", "a1", "a2", "spark", "blade", "x1", "t430"):
        m = per.get(name)
        if not m:
            continue
        f = d["computers"].get(name, {}).get("facts", {})
        up = m.get("up_pct_7d")
        upc = "var(--ok)" if (up or 0) >= 99.5 else "var(--med)" if (up or 0) >= 97 else "var(--crit)"
        rows.append(f'<tr><td>{E(name)}</td>{cell(m.get("cpu_avg_24h"))}{cell(m.get("cpu_avg_7d"))}{cell(m.get("mem_used_avg_24h"), hot=(85, 95))}'
                    f'{cell(m.get("temp_max_24h"), "°C", hot=(88, 97))}<td style="color:{upc}">{up:.1f}%</td>'
                    f'<td>{m.get("reboots_7d", 0):.0f}</td><td>{f.get("uptime_d", 0):.0f} d</td></tr>')
    return ('<table class="ut"><tr><th>Node</th><th>CPU 24 h</th><th>CPU 7 d</th><th>Memory 24 h</th><th>Peak temp 24 h</th>'
            '<th>Reachable 7 d</th><th>Reboots 7 d</th><th>Uptime</th></tr>' + "".join(rows) + "</table>")


CSS = """
@page{size:A4;margin:0}
:root{--bg:#1b2030;--card:#232b40;--soft:#1f263a;--line:#333d57;--ink:#e9edf7;--mut:#9aa6bd;--dim:#6b7793;
--blue:#37b6e6;--purple:#a874d8;--grad:linear-gradient(120deg,#37b6e6,#a874d8);
--crit:#ff5d6c;--high:#ff9f43;--med:#ffd166;--low:#5ec8f0;--ok:#43c59e}
*{box-sizing:border-box;margin:0;padding:0}
html{font-family:'Nunito',system-ui,sans-serif;color:var(--ink);font-size:11.6px;line-height:1.4;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.mono,code{font-family:'IBM Plex Mono',monospace;font-size:.9em}
.page{width:210mm;height:297mm;overflow:hidden;padding:8.5mm 12mm 13mm;background:var(--bg);page-break-after:always;position:relative}
.page:last-child{page-break-after:auto}
h1{font-size:21px;font-weight:900;letter-spacing:-.015em;line-height:1.15;margin:3px 0 5px;color:#8fb4f0}
h1 .when{display:block;font-size:13px;font-weight:700;color:var(--mut);letter-spacing:0;margin-bottom:1px}
h2{font-size:15.5px;font-weight:900;margin:10px 0 5px;display:flex;align-items:center;gap:9px}
h2 .hb{width:5px;height:17px;border-radius:3px;background:var(--grad)}
h2 small{font-weight:600;color:var(--mut);font-size:11px;margin-left:auto}
.grad{background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
.kick{font-family:'IBM Plex Mono',monospace;font-weight:600;letter-spacing:.2em;text-transform:uppercase;font-size:10px;color:var(--blue)}
.lead{font-size:11.8px;color:#c7d0e4;max-width:184mm}
.mut{color:var(--mut)}.dim{color:var(--dim)}.small{font-size:10.5px}.okc{color:var(--ok)}
.meta{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 2px}
.chip{background:var(--soft);border:1px solid var(--line);border-radius:8px;padding:4px 9px;font-size:10.6px;color:var(--mut)}
.chip b{color:var(--ink)}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:8px 0 2px}
.stat{border:1px solid var(--line);border-radius:12px;padding:7px 12px;background:var(--card);position:relative;overflow:hidden}
.stat .n{font-size:20px;font-weight:900;line-height:1}.stat .l{font-size:9.8px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;margin-top:3px}
.stat .d{font-size:9.8px;color:var(--mut);margin-top:3px;line-height:1.3}
.stat::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--c,var(--blue))}
.grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}
.pc{min-width:0;overflow:hidden;border:1px solid var(--line);border-top:3px solid var(--ok);border-radius:11px;background:var(--card);padding:7px 10px 5px}
.pc.off{opacity:.6;border-top-color:var(--dim)}
.pch{display:flex;align-items:center;gap:6px}.pch b{font-size:14.5px;font-weight:900}
.role{font-size:9.6px;color:var(--mut);font-family:'IBM Plex Mono',monospace}
.pill{margin-left:auto;font-size:9.4px;font-weight:800;border:1px solid;border-radius:20px;padding:1px 7px;text-transform:uppercase;letter-spacing:.04em;white-space:nowrap}
.sub{font-size:9.6px;color:var(--dim);font-family:'IBM Plex Mono',monospace;margin:1px 0 5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar{display:flex;align-items:center;gap:6px;font-size:9.6px;margin:2.5px 0}
.bl{width:58px;color:var(--mut);white-space:nowrap;overflow:hidden}.bv{width:86px;text-align:right;color:var(--ink);font-family:'IBM Plex Mono',monospace;font-size:9px;white-space:nowrap}
.bt{flex:1;height:6px;border-radius:4px;background:#161b28;overflow:hidden;display:block}.bt i{display:block;height:100%;border-radius:4px}
.tags{display:flex;gap:4px;flex-wrap:wrap;margin:4px 0 3px;min-height:15px}
.t{font-size:9px;font-family:'IBM Plex Mono',monospace;border:1px solid var(--line);border-radius:5px;padding:0 5px;color:var(--mut);background:var(--soft)}
.t.r{color:var(--crit);border-color:rgba(255,93,108,.5)}.t.o{color:var(--high);border-color:rgba(255,159,67,.45)}.t.g{color:var(--ok)}
.top{font-size:10.2px;color:#cfd7ea;line-height:1.3;display:flex;gap:5px;align-items:flex-start;min-height:26px;max-height:27px;overflow:hidden}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;flex:none;margin-top:4px}
.rank{display:flex;gap:9px;align-items:flex-start;margin:4px 0}
.rank .num{font-family:'IBM Plex Mono',monospace;font-weight:800;font-size:12px;color:#0b1220;background:var(--grad);border-radius:8px;width:23px;height:23px;display:flex;align-items:center;justify-content:center;flex:none}
.rank h3{font-size:11.6px;font-weight:800}.rank p{font-size:10.4px;color:#c2cbe0;line-height:1.32}
.rank .g{font-family:'IBM Plex Mono',monospace;font-size:9.5px;color:var(--blue);border:1px solid var(--line);border-radius:5px;padding:0 5px;margin-left:5px}
.cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:11px;align-items:start}
.grp{break-inside:avoid;border:1px solid var(--line);border-radius:11px;background:var(--card);padding:7px 10px 6px;margin:0 0 7px}
.gh{display:flex;align-items:center;gap:6px;margin-bottom:4px}.gh b{font-size:12.6px;font-weight:900;white-space:nowrap}
.gl{flex:none;font-family:'IBM Plex Mono',monospace;font-weight:800;color:#0b1220;background:var(--grad);border-radius:6px;width:20px;height:20px;display:flex;align-items:center;justify-content:center;font-size:11.5px}
.gc{font-size:9.6px;font-family:'IBM Plex Mono',monospace;margin-left:auto;white-space:nowrap}
.say{font-size:9.2px;color:var(--mut);border:1px dashed var(--line);border-radius:5px;padding:0 5px;white-space:nowrap}
.gn{font-size:10.4px;color:#c2cbe0;margin:0 0 4px}
.fr{display:flex;gap:6px;padding:3px 0;border-top:1px solid rgba(51,61,87,.6)}
.ft{font-weight:800;font-size:10.9px;line-height:1.3}
.fx{font-size:9.6px;color:var(--mut);line-height:1.32}.fx b{color:#b9c3da}
.nodes{display:block;margin:1px 0}.nd{font-family:'IBM Plex Mono',monospace;font-size:9px;color:var(--blue);background:var(--soft);border:1px solid var(--line);border-radius:4px;padding:0 4px;margin-right:2px;white-space:nowrap}
.who{font-size:8.6px;font-weight:800;text-transform:uppercase;letter-spacing:.04em;border-radius:4px;padding:0 4px;margin-left:3px;white-space:nowrap}
.who.c{color:var(--ok);border:1px solid rgba(67,197,158,.45)}.who.y{color:var(--purple);border:1px solid rgba(168,116,216,.5)}
.who.i{color:var(--blue);border:1px solid var(--line)}.who.n{color:#0b1220;background:var(--med)}
.also{font-size:9.3px;color:var(--mut);border-top:1px solid rgba(51,61,87,.6);padding-top:4px;line-height:1.4}.also b{color:#b9c3da}
table.inf{width:100%;border-collapse:collapse;margin:6px 0;font-size:10.4px}
table.inf th{text-align:left;color:var(--mut);font-size:9.4px;text-transform:uppercase;letter-spacing:.04em;padding:3px 6px;border-bottom:1px solid var(--line)}
table.inf td{padding:5px 6px;border-bottom:1px solid var(--line);vertical-align:top}
td.bx b{font-size:12.5px;display:block}td.bx .bl{width:80px}td.bx .bv{width:56px}td.bx .bt{min-width:40px}
table.ut{width:100%;border-collapse:collapse;font-size:10.2px}table.ut th{text-align:left;color:var(--mut);font-size:9.2px;text-transform:uppercase;letter-spacing:.04em;padding:2px 6px;border-bottom:1px solid var(--line)}table.ut td{white-space:nowrap;padding:2px 6px;border-bottom:1px solid rgba(51,61,87,.6);font-family:'IBM Plex Mono',monospace;font-size:9.6px}table.ut td:first-child{font-family:'Nunito';font-weight:800;font-size:11px}table.ut .bt{display:inline-block;width:46px;vertical-align:middle;margin-right:5px}
.sv{display:inline-block;font-family:'IBM Plex Mono',monospace;font-size:9.3px;border-radius:5px;padding:1px 6px;margin:1.5px 3px 1.5px 0;border:1px solid var(--line);white-space:nowrap}
.sv i{font-style:normal;color:var(--mut)}.sv u{text-decoration:none;color:var(--ok)}
.sv.r{background:rgba(67,197,158,.12);border-color:rgba(67,197,158,.4);color:var(--ink)}
.sv.x{background:rgba(255,93,108,.12);border-color:rgba(255,93,108,.5);color:var(--crit)}
.sv.p{color:var(--dim);border-style:dashed}
.psg{column-count:2;column-gap:16px}
.ps{display:flex;align-items:center;gap:7px;font-size:10.3px;margin:3.5px 0;break-inside:avoid}
.pl{width:178px;color:#cfd7ea}.pv{width:36px;text-align:right;font-family:'IBM Plex Mono',monospace;font-size:9.6px;font-weight:700}
.two{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.box{border:1px solid var(--line);border-radius:11px;background:var(--card);padding:8px 11px}
.box h3{font-size:12px;font-weight:900;margin-bottom:3px}.box li{font-size:10.3px;color:#cbd4e8;margin:2px 0 2px 14px}
.box p{font-size:10.4px;color:#c2cbe0;margin:2px 0}
.verdict{border:1px solid var(--line);border-radius:11px;background:linear-gradient(135deg,rgba(55,182,230,.10),rgba(168,116,216,.10));padding:6px 12px;margin:5px 0 0}
.verdict h3{font-size:12.5px;font-weight:900;margin-bottom:2px}.verdict p{font-size:10.6px;color:#cfd7ea}
.foot{position:absolute;bottom:7mm;left:12mm;right:12mm;display:flex;justify-content:space-between;font-size:9px;color:var(--dim);font-family:'IBM Plex Mono',monospace;border-top:1px solid var(--line);padding-top:5px}
"""


def find_chrome():
    """Mac Chrome when run by Claude on the Mac; Chromium in the Hermes pod."""
    import glob
    import shutil
    for c in [os.environ.get("CH_CHROME", ""),
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              *sorted(glob.glob("/opt/hermes/tools/chromium-*/chrome-linux64/chrome"), reverse=True),
              shutil.which("chromium") or "", shutil.which("google-chrome") or ""]:
        if c and os.path.exists(c):
            return c
    sys.exit("no Chrome/Chromium found (set CH_CHROME)")


def pdf_pages(path):
    if sys.platform == "darwin":
        n = subprocess.run(["mdls", "-raw", "-name", "kMDItemNumberOfPages", path],
                           capture_output=True, text=True).stdout.strip()
        if n.isdigit():
            return n
    m = re.findall(rb"/Type\s*/Pages\b.*?/Count\s+(\d+)", open(path, "rb").read(), re.S)
    return m[0].decode() if m else "?"


def main(run, pdf=True):
    d = json.load(open(f"{run}/findings.json"))
    nar = json.load(open(f"{run}/narrative.json")) if os.path.exists(f"{run}/narrative.json") else {}
    rolled = rollup(d["findings"])
    when = time.strftime("%a %d %b %Y · %H:%M", time.localtime(d["generated_at"]))
    comps = d["computers"]
    online = [c for c in comps.values() if not c["facts"].get("unreachable")]
    healthy = sum(1 for c in online if c["status"] in ("ok", "low"))
    c = d["counts"]
    reclaim = sum(x["facts"].get("reclaim_safe_gb", 0) for x in online)
    crashes = sum(x["facts"].get("unclean_boots_30d", 0) or 0 for x in online)
    headline = nar.get("headline") or (f"{c['critical']} critical, {c['high']} high-priority findings" if c["critical"] + c["high"] else "No urgent findings")
    lead = nar.get("lead") or (f"{len(online)} of {len(comps)} computers answered. {len(d['findings'])} findings in total; "
                               f"{sum(g['claude'] for g in d['groups'].values())} can be fixed remotely.")
    stats = [
        (c["critical"] + c["high"], "Urgent findings", f'{c["critical"]} critical · {c["high"]} high · {c["medium"]} medium', "var(--crit)" if c["critical"] else "var(--high)"),
        (f"{healthy}/{len(comps)}", "Computers in good shape", "no finding above low", "var(--ok)"),
        (crashes, "Unclean shutdowns · 30 d", f'{d["cluster"]["alerts_firing"]} alerts firing right now', "var(--purple)"),
        (f"{reclaim} GB", "Safely reclaimable", "docker, idle venvs, caches, old kernels", "var(--blue)"),
    ]
    order = ["a3", "a1", "a2", "spark", "blade", "x1", "t430", "vps", "m1"]
    cards = []
    for name in sorted(comps, key=lambda n: order.index(n) if n in order else 99):
        top = next((f for f in d["findings"] if f["node"] == name and f["severity"] != "info"), None)
        cards.append(computer_card(name, comps[name], top))
    do_first = nar.get("do_first") or [{"title": f["title"] + (f' ({", ".join(n for n, _ in f["nodes"])})' if f["nodes"][0][0] != "cluster" else ""),
                                        "why": f["fix"], "group": f["group"]} for f in rolled[:5]]
    ranks = "".join(f'<div class="rank"><div class="num">{i}</div><div><h3>{E(x["title"])}<span class="g">group {E(x.get("group", ""))}</span></h3>'
                    f'<p>{E(x["why"])}</p></div></div>' for i, x in enumerate(do_first[:5], 1))
    p1 = f"""<div class="page"><div class="kick">Health report · home cluster + computers</div>
<h1><span class="when">{E(when)}</span>{E(headline)}</h1>
<p class="lead">{E(lead)}</p>
<div class="meta"><div class="chip"><b>Run</b> {E(d["run"])}</div><div class="chip"><b>Reachable</b> {len(online)}/{len(comps)}</div>
<div class="chip"><b>Findings</b> {len(d["findings"])}</div><div class="chip"><b>Cluster</b> {len(d["cluster"]["nodes"])} nodes · {d["cluster"]["pods_total"]} pods · {d["cluster"]["argo_apps"]} Argo apps</div>
<div class="chip"><b>vs</b> {E(d["previous_run"] or "first run")}</div></div>
<div class="cards">{"".join(f'<div class="stat" style="--c:{col}"><div class="n" style="color:{col}">{n}</div><div class="l">{E(l)}</div><div class="d">{E(dd)}</div></div>' for n, l, dd, col in stats)}</div>
<h2><span class="hb"></span>Each computer<small>bar = worst disk · memory · GPU memory &nbsp;|&nbsp; line = its most important finding</small></h2>
<div class="grid3">{"".join(cards)}</div>
<h2><span class="hb"></span>Do these first</h2>{ranks}
<div class="foot"><span>Cluster health report · {E(d["run"])}</span><span>1 / 3</span></div></div>"""

    groups = page_groups(d, rolled, nar.get("group_notes", {}))
    p2 = f"""<div class="page"><h2 style="margin-top:0"><span class="hb"></span>Action groups<small>
<span class="who c">Claude</span> can be fixed remotely (git → Argo CD, or SSH) &nbsp; <span class="who y">you</span> needs hands, a decision or a credential</small></h2>
<div class="cols">{groups}</div>
<div class="foot"><span>Say “do group S” (or name single items). Claude files Forgejo issues, ships fixes, re-measures.</span><span>2 / 3</span></div></div>"""

    chips, table = inference_table(d)
    new = [f for f in d["findings"] if f.get("state") == "new"]
    res = d.get("resolved_since_previous", [])
    if d["previous_run"]:
        change = (f'<p><b style="color:var(--ok)">{len(res)} resolved</b> since {E(d["previous_run"])}'
                  + (": " + "; ".join(E(f'{r["node"]}: {r["title"]}') for r in res[:2]) if res else "") + "</p>"
                  + f'<p><b style="color:var(--med)">{len(new)} new</b>' + (": " + "; ".join(E(f'{f["node"]}: {f["title"]}') for f in new[:2]) if new else "") + "</p>")
    else:
        change = "<p>This is the first run, so there is nothing to compare against yet. From the next run on, this box lists what was fixed and what is new.</p>"
    open_i, closed_i = d["cluster"].get("health_issues_open", []), d["cluster"].get("health_issues_closed", [])
    issues = (f'<p><b>{len(open_i)}</b> health issue(s) open in Forgejo' + (": " + ", ".join(f'#{i["n"]}' for i in open_i[:8]) if open_i else "")
              + f' · <b>{len(closed_i)}</b> closed.</p>')
    am = d["cluster"].get("alert_minutes_7d", {})
    alerts = ", ".join(f"{k} {v / 60:.0f} h" for k, v in sorted(am.items(), key=lambda kv: -kv[1])[:4]) or "none"
    gat = d["cluster"].get("gatus", [])
    gup = sum(1 for g in gat if g.get("up_now"))
    tv = d["cluster"].get("trivy", {})
    p3 = f"""<div class="page"><h2 style="margin-top:0"><span class="hb"></span>Inference Club<small>what is serving right now, on which GPU</small></h2>
<div class="meta" style="margin-top:0">{chips}</div>{table}
<p class="mut small" style="margin-bottom:-3px">{E(nar.get("inference_note", "Green = running and ready · dashed = parked · red = should be running but is not · GB = GPU memory held now."))}</p>
<h2><span class="hb"></span>Utilization<small>from Prometheus: how hard each node worked, how hot it ran, how available it was</small></h2>
<div class="box">{utilization(d)}</div>
<h2><span class="hb"></span>Cyber posture scorecard<small>standing controls: how many machines / namespaces / repos have each</small></h2>
<div class="box">{posture_block(d)}</div>
<div class="two" style="margin-top:5px"><div class="box"><h3>Since the last report</h3>{change}{issues}</div>
<div class="box"><h3>Signals this week</h3><p><b>Alert hours (7 d):</b> {E(alerts)}.</p>
<p><b>Uptime checks:</b> {gup}/{len(gat)} endpoints up. <b>Image scan:</b> {tv.get("reports", 0)} images, {tv.get("critical", 0)} critical CVEs.</p>
<p><b>Tailnet:</b> {len(d["cluster"].get("tailnet_ingresses", []))} services published.</p></div></div>
<div class="verdict"><p><b>How to use this report:</b> {E(nar.get("verdict", "Pick a group letter from page 2 and say “do group X”. Claude opens a Forgejo issue per item, makes the change through git and Argo CD (or over SSH for node work), re-runs the matching checks, and closes the issue with the before/after numbers. Items tagged “you” get an issue with exact steps."))}</p></div>
<div class="foot"><span>Raw data + findings.json sit next to this file in the cluster-health-reports repo</span><span>3 / 3</span></div></div>"""

    doc = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Cluster health report ' + E(d["run"]) + '</title>'
           '<link href="https://fonts.googleapis.com/css2?family=Nunito:wght@400;600;700;800;900&family=IBM+Plex+Mono:wght@400;600;700&display=swap" rel="stylesheet">'
           f"<style>{CSS}</style></head><body>{p1}{p2}{p3}</body></html>")
    out = f"{run}/report.html"
    open(out, "w").write(doc)
    print("wrote", out)
    if pdf:
        chrome = find_chrome()
        extra = ["--no-sandbox"] if os.geteuid() == 0 else []  # root in a pod (Hermes)
        subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", *extra,
                        "--run-all-compositor-stages-before-draw", "--virtual-time-budget=12000",
                        f"--print-to-pdf={run}/report.pdf", "file://" + os.path.abspath(out)],
                       capture_output=True, timeout=120)
        pages = pdf_pages(f"{run}/report.pdf")
        print(f"wrote {run}/report.pdf · {os.path.getsize(run + '/report.pdf') // 1024} KB · pages: {pages or '?'} (must be 3)")

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    run_dir = args[0] if args else open(os.path.join(os.environ.get("TMPDIR", "/tmp"), "cluster-health-last-run")).read().strip()
    main(run_dir.rstrip("/"), pdf="--no-pdf" not in sys.argv)
