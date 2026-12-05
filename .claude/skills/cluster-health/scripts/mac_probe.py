#!/usr/bin/env python3
"""Read-only health + security probe for the Mac that drives the cluster.

Runs locally (no sudo). Prints one JSON doc. Same shape idea as node_probe.py
but macOS-specific: FileVault, firewall, SIP, Gatekeeper, pending OS updates,
kernel panics, Time Machine, and the usual reclaimable-space suspects.
"""
import glob
import json
import os
import re
import subprocess
import time

NOW = time.time()
HOME = os.path.expanduser("~")


def sh(cmd, timeout=30):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True,
                              timeout=timeout, errors="replace").stdout.strip()
    except Exception:
        return ""


def du_bytes(path, timeout=40):
    out = sh(f"du -sk {json.dumps(path)} 2>/dev/null | cut -f1", timeout)
    return int(out) * 1024 if out.isdigit() else None


def main():
    doc = {"probe_version": 1, "collected_at": NOW, "platform": "macos"}
    boot = re.search(r"sec = (\d+)", sh("sysctl -n kern.boottime"))
    doc["identity"] = {
        "hostname": sh("scutil --get LocalHostName"),
        "os": f"macOS {sh('sw_vers -productVersion')} ({sh('sw_vers -buildVersion')})",
        "model": sh("sysctl -n hw.model"), "chip": sh("sysctl -n machdep.cpu.brand_string"),
        "cores": os.cpu_count(), "mem_total_kb": int(sh("sysctl -n hw.memsize") or 0) // 1024,
        "uptime_s": int(NOW - int(boot.group(1))) if boot else None,
        "load": [float(x) for x in re.findall(r"[\d.]+", sh("sysctl -n vm.loadavg"))[:3]],
    }
    df = sh("df -k /System/Volumes/Data | tail -1").split()
    doc["disks"] = {"filesystems": [{
        "mount": "/ (Data)", "size": int(df[1]) * 1024, "used": int(df[2]) * 1024,
        "avail": int(df[3]) * 1024, "pct": int(df[4].rstrip("%"))}] if len(df) > 4 else []}
    su = sh("softwareupdate -l 2>&1", 90)
    labels = re.findall(r"\* Label: (.+)", su)
    brew = sh("brew outdated --quiet 2>/dev/null", 60).splitlines()
    doc["updates"] = {
        "os_updates": labels, "os_update_restart": "restart" in su.lower(),
        "auto_check": sh("defaults read /Library/Preferences/com.apple.SoftwareUpdate AutomaticCheckEnabled 2>/dev/null"),
        "auto_security": sh("defaults read /Library/Preferences/com.apple.SoftwareUpdate CriticalUpdateInstall 2>/dev/null"),
        "brew_outdated": len(brew), "brew_sample": brew[:10],
    }
    panics = [p for p in glob.glob("/Library/Logs/DiagnosticReports/*.panic") +
              glob.glob("/Library/Logs/DiagnosticReports/Retired/*.panic")
              if os.path.getmtime(p) > NOW - 30 * 86400]
    crashes = [p for p in glob.glob(HOME + "/Library/Logs/DiagnosticReports/*.ips")
               if os.path.getmtime(p) > NOW - 7 * 86400]
    top = {}
    for c in crashes:
        name = os.path.basename(c).split("-20")[0]
        top[name] = top.get(name, 0) + 1
    doc["crashes"] = {"kernel_panics_30d": len(panics), "app_crashes_7d": len(crashes),
                      "app_crash_top": sorted(top.items(), key=lambda kv: -kv[1])[:6]}
    fw = "/usr/libexec/ApplicationFirewall/socketfilterfw"
    listen = set()
    for l in sh("lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | tail -n +2").splitlines():
        p = l.split()
        if len(p) >= 9 and not p[8].startswith(("127.0.0.1", "[::1]", "localhost")):
            listen.add((p[0], p[8].rsplit(":", 1)[-1]))
    kube = sh("kubectl get --raw /version --request-timeout=6s 2>&1", 12)
    doc["security"] = {
        "filevault": sh("fdesetup status"),
        "firewall": sh(f"{fw} --getglobalstate"),
        "firewall_stealth": sh(f"{fw} --getstealthmode"),
        "sip": sh("csrutil status"),
        "gatekeeper": sh("spctl --status 2>&1"),
        "remote_login": sh("systemsetup -getremotelogin 2>&1"),
        "screen_lock_delay": sh("sysadminctl -screenLock status 2>&1"),
        "listening": sorted([{"proc": a, "port": b} for a, b in listen], key=lambda x: x["proc"]),
        "ssh_keys": len(glob.glob(HOME + "/.ssh/id_*.pub")),
        "ssh_key_types": sorted({open(k).read().split()[0] for k in glob.glob(HOME + "/.ssh/id_*.pub")}),
        "kubeconfig_mode": oct(os.stat(HOME + "/.kube/config").st_mode & 0o777)
        if os.path.exists(HOME + "/.kube/config") else None,
        "kubectl_local_ok": '"gitVersion"' in kube,
        "kubectl_local_error": "" if '"gitVersion"' in kube else kube[-160:],
    }
    tm = sh("tmutil latestbackup 2>&1", 20)
    m = re.search(r"(\d{4}-\d{2}-\d{2}-\d{6})", tm)
    doc["backup"] = {"time_machine_latest": m.group(1) if m else None,
                     "time_machine_configured": "No destinations" not in sh("tmutil destinationinfo 2>&1", 20)}
    items = []
    for kind, path in (("caches", HOME + "/Library/Caches"), ("xcode-derived", HOME + "/Library/Developer/Xcode/DerivedData"),
                       ("ios-simulators", HOME + "/Library/Developer/CoreSimulator"),
                       ("docker-desktop", HOME + "/Library/Containers/com.docker.docker"),
                       ("hf-cache", HOME + "/.cache/huggingface"), ("uv-cache", HOME + "/.cache/uv"),
                       ("pip-cache", HOME + "/Library/Caches/pip"), ("npm-cache", HOME + "/.npm"),
                       ("ollama", HOME + "/.ollama"), ("lmstudio", HOME + "/.lmstudio"),
                       ("trash", HOME + "/.Trash"), ("downloads", HOME + "/Downloads"),
                       ("homebrew-cache", HOME + "/Library/Caches/Homebrew")):
        if os.path.isdir(path):
            size = du_bytes(path)
            if size and size > 500e6:
                items.append({"kind": kind, "path": path.replace(HOME, "~"), "bytes": size})
    for root in ("git", "code", "projects", "src", "dev"):
        base = os.path.join(HOME, root)
        if not os.path.isdir(base):
            continue
        found = sh(f"find {json.dumps(base)} -maxdepth 5 \\( -name pyvenv.cfg -o -name node_modules -prune \\) "
                   f"-not -path '*/node_modules/*' 2>/dev/null | head -300", 60).splitlines()
        for f in found:
            d = os.path.dirname(f) if f.endswith("pyvenv.cfg") else f
            size = du_bytes(d, 15)
            if not size or size < 300e6:
                continue
            try:
                idle = int((NOW - os.path.getmtime(os.path.dirname(d))) / 86400)
            except OSError:
                idle = None
            items.append({"kind": "python-env" if f.endswith("pyvenv.cfg") else "node_modules",
                          "path": d.replace(HOME, "~"), "bytes": size, "idle_days": idle})
    items.sort(key=lambda i: -i["bytes"])
    doc["cleanup"] = {"items": items[:40]}
    print(json.dumps(doc))


if __name__ == "__main__":
    main()
