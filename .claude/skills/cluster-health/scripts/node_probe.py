#!/usr/bin/env python3
"""Read-only health + security probe for one Linux box. Prints one JSON doc.

Runs ON the machine as root:  ssh <host> sudo python3 - < node_probe.py
Stdlib only, never changes anything, never prints secret values, and keeps
tailnet names / 100.x addresses out of its output. Every external command has
a timeout so one hung disk or sysfs file cannot stall the whole report.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import time

NOW = time.time()
HOME_DIRS = [d for d in glob.glob("/home/*") if os.path.isdir(d)]


def sh(cmd, timeout=20):
    """Run a shell command; return stdout ('' on any failure or timeout)."""
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=timeout, errors="replace")
        return p.stdout.strip()
    except Exception:
        return ""


def rc(cmd, timeout=20):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True,
                              timeout=timeout).returncode
    except Exception:
        return -1


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except Exception:
        return default


def have(binary):
    return shutil.which(binary) is not None


def du_bytes(path, timeout=25):
    out = sh(f"du -sxb {json.dumps(path)} 2>/dev/null | cut -f1", timeout)
    return int(out) if out.isdigit() else None


# ── identity & load ────────────────────────────────────────────────────────
def identity():
    mem = dict(re.findall(r"(\w+):\s+(\d+)", read("/proc/meminfo")))
    load = read("/proc/loadavg").split()
    osr = dict(re.findall(r'(\w+)="?([^"\n]*)"?', read("/etc/os-release")))
    return {
        "hostname": sh("hostname"),
        "os": osr.get("PRETTY_NAME", ""),
        "kernel": sh("uname -r"),
        "arch": sh("uname -m"),
        "product": read("/sys/class/dmi/id/product_name"),
        "bios_date": read("/sys/class/dmi/id/bios_date"),
        "cores": os.cpu_count(),
        "uptime_s": int(float(read("/proc/uptime", "0 0").split()[0])),
        "load": [float(x) for x in load[:3]] if len(load) >= 3 else [],
        "mem_total_kb": int(mem.get("MemTotal", 0)),
        "mem_avail_kb": int(mem.get("MemAvailable", 0)),
        "swap_total_kb": int(mem.get("SwapTotal", 0)),
        "swap_free_kb": int(mem.get("SwapFree", 0)),
        "microcode": (re.search(r"microcode\s*:\s*(\S+)", read("/proc/cpuinfo")) or [None, ""])[1],
        "cpu_model": (re.search(r"model name\s*:\s*(.+)", read("/proc/cpuinfo")) or [None, ""])[1],
    }


# ── crashes & stability ────────────────────────────────────────────────────
KERNEL_PATTERNS = {
    "bug_oops": r"BUG:|Oops|general protection fault|kernel panic|Kernel panic",
    "lockup_stall": r"soft lockup|hard LOCKUP|rcu.*stall|hung_task|blocked for more than",
    "hardware_mce": r"Machine check|mce:|Hardware Error|EDAC.*(CE|UE)|Uncorrected error",
    "io_error": r"I/O error|blk_update_request|ata\d.*(failed|error)|nvme.*(I/O.*timeout|controller is down|resetting controller)|EXT4-fs error|XFS.*corrupt",
    "gpu_xid": r"NVRM: Xid|NVRM:.*fell off the bus|NVRM: GPU.*(lost|failed)",
    "oom_host": r"Out of memory: Killed process",
    "oom_container": r"Memory cgroup out of memory",
    "thermal": r"thermal.*critical|temperature above threshold|cpu clock throttled",
    "net_link": r"deauthenticat|disassociat|link is not ready|NIC Link is Down|carrier lost",
}


def crashes():
    boots = []
    raw = sh("journalctl --list-boots --no-pager -o json 2>/dev/null", 30)
    try:
        for b in json.loads(raw):
            boots.append({"idx": b["index"], "first": b["first_entry"] / 1e6,
                          "last": b["last_entry"] / 1e6})
    except Exception:
        pass
    boots.sort(key=lambda b: b["first"])
    # An older boot that did not end with a shutdown sequence died unclean:
    # crash, panic-reboot, watchdog reset or power loss.
    for b in boots[-8:-1]:
        tail = sh(f"journalctl -b {b['idx']} -n 400 --no-pager -o cat 2>/dev/null", 30)
        b["clean_end"] = bool(re.search(
            r"Journal stopped|Reached target.*(Shutdown|Reboot|Power-Off)|"
            r"System is (rebooting|powering down)|systemd-shutdown|Stopped target", tail, re.I))
        if not b["clean_end"]:
            # The last kernel lines before the box died are the best cause hint.
            k = sh(f"journalctl -k -b {b['idx']} -n 3 --no-pager -o cat 2>/dev/null", 30)
            b["last_kernel_lines"] = [l[:200] for l in k.splitlines()]
    recent = [b for b in boots if b["first"] > NOW - 30 * 86400]

    kern = {}
    klog = sh("journalctl -k --since '-7 days' --no-pager -o short-iso 2>/dev/null", 60)
    lines = klog.splitlines()
    for name, pat in KERNEL_PATTERNS.items():
        hits = [l for l in lines if re.search(pat, l)]
        if hits:
            kern[name] = {"count": len(hits), "last": hits[-1][:240],
                          "first_ts": hits[0][:19], "last_ts": hits[-1][:19]}
    err_now = sh("journalctl -k -b -p 3 --no-pager -o cat 2>/dev/null", 30).splitlines()
    top = {}
    for l in err_now:
        key = re.sub(r"\b(0x)?[0-9a-f]{4,}\b|\d+", "N", l)[:140]
        top[key] = top.get(key, 0) + 1

    pstore = []
    for d in ("/sys/fs/pstore", "/var/lib/systemd/pstore"):
        for root, _dirs, files in os.walk(d):
            for f in files:
                p = os.path.join(root, f)
                try:
                    pstore.append({"path": p, "mtime": os.path.getmtime(p)})
                except OSError:
                    pass
    crashfiles = [{"path": p, "mtime": os.path.getmtime(p)}
                  for p in glob.glob("/var/crash/*") if os.path.isfile(p)]
    coredumps = sh("coredumpctl list --since '-7 days' --no-pager --no-legend 2>/dev/null | "
                   "awk '{print $NF}' | sort | uniq -c | sort -rn | head -8", 20)
    edac = {}
    for f in glob.glob("/sys/devices/system/edac/mc/mc*/[cu]e_count"):
        edac[f.split("/edac/")[1]] = read(f)
    return {
        "boots_30d": len(recent),
        "boots_7d": len([b for b in boots if b["first"] > NOW - 7 * 86400]),
        "unclean_boots": [b for b in boots[-8:-1] if b.get("clean_end") is False
                          and b["last"] > NOW - 30 * 86400],
        "kernel_events_7d": kern,
        "kernel_err_this_boot": len(err_now),
        "kernel_err_top": sorted(top.items(), key=lambda kv: -kv[1])[:6],
        "pstore_files": len(pstore),
        "pstore_newest": max([p["mtime"] for p in pstore], default=None),
        "var_crash": [os.path.basename(c["path"]) for c in
                      sorted(crashfiles, key=lambda c: -c["mtime"])[:6]],
        "var_crash_newest": max([c["mtime"] for c in crashfiles], default=None),
        "coredumps_7d": coredumps.splitlines(),
        "edac": edac,
        "failed_units": sh("systemctl --failed --no-legend --plain 2>/dev/null | awk '{print $1}'").split(),
        "lockup_guard": {
            "softlockup_panic": read("/proc/sys/kernel/softlockup_panic"),
            "hardlockup_panic": read("/proc/sys/kernel/hardlockup_panic"),
            "panic_s": read("/proc/sys/kernel/panic"),
            "hw_watchdog": os.path.exists("/dev/watchdog0"),
            "runtime_watchdog": sh("systemctl show -p RuntimeWatchdogUSec --value"),
        },
    }


# ── updates ────────────────────────────────────────────────────────────────
def updates():
    up = sh("apt list --upgradable 2>/dev/null | tail -n +2", 60).splitlines()
    sec = [l for l in up if "-security" in l]
    stamp = "/var/lib/apt/periodic/update-success-stamp"
    lists_age = (NOW - os.path.getmtime(stamp)) if os.path.exists(stamp) else None
    installed = sorted(
        (m.group(1) for m in (re.match(r"ii\s+linux-image-(\d\S+)", l) for l in
                              sh("dpkg -l 'linux-image-[0-9]*' 2>/dev/null").splitlines()) if m),
        key=lambda v: [int(x) for x in re.findall(r"\d+", v)])
    running = sh("uname -r")
    metas = [l.split()[1] for l in sh(
        "dpkg -l 'linux-generic*' 'linux-image-generic*' 'linux-nvidia*' 'linux-image-nvidia*' "
        "'linux-oem*' 2>/dev/null | grep '^ii'").splitlines()]
    uu = sh("apt-config dump APT::Periodic::Unattended-Upgrade 2>/dev/null")
    fw = ""
    if have("fwupdmgr"):
        fw = sh("fwupdmgr get-updates --json --no-unreported-check 2>/dev/null", 45)
    fw_count = None
    try:
        fw_count = sum(len(d.get("Releases", [])) > 0 for d in json.loads(fw).get("Devices", []))
    except Exception:
        pass
    k3s_unit = "k3s" if rc("systemctl is-enabled k3s >/dev/null 2>&1") == 0 else "k3s-agent"
    return {
        "upgradable": len(up),
        "security_upgradable": len(sec),
        "upgradable_sample": [l.split("/")[0] for l in (sec or up)[:12]],
        "apt_lists_age_s": lists_age,
        "reboot_required": os.path.exists("/var/run/reboot-required"),
        "reboot_pkgs": read("/var/run/reboot-required.pkgs").split()[:8],
        "kernel_running": running,
        "kernels_installed": installed,
        "kernel_newest_installed": installed[-1] if installed else "",
        "kernel_meta_packages": metas,
        "held": sh("apt-mark showhold 2>/dev/null").split(),
        "unattended_upgrades": '"1"' in uu,
        "unattended_last_run": sh("ls -1t /var/log/unattended-upgrades/unattended-upgrades.log* "
                                  "2>/dev/null | head -1 | xargs -r stat -c %Y"),
        "firmware_updates": fw_count,
        "needs_restart": sh("needrestart -b 2>/dev/null | grep -c NEEDRESTART-SVC") if have("needrestart") else None,
        "k3s_unit": k3s_unit,
        "k3s_active": sh(f"systemctl is-active {k3s_unit}"),
        "k3s_version": sh("k3s --version 2>/dev/null | head -1 | awk '{print $3}'"),
        "ntp_synced": sh("timedatectl show -p NTPSynchronized --value"),
        "tailscale_version": sh("tailscale version 2>/dev/null | head -1"),
        "esm_apps_pending": len([l for l in up if "esm" in l]),
    }


# ── disks ──────────────────────────────────────────────────────────────────
REAL_FS = {"ext4", "xfs", "btrfs", "zfs", "vfat", "ntfs", "ntfs3", "fuseblk", "exfat"}


def disks():
    fs = []
    seen = set()
    for l in sh("df -PT -B1 2>/dev/null | tail -n +2").splitlines():
        p = l.split(None, 6)
        if len(p) < 7 or p[1] not in REAL_FS or p[0] in seen:
            continue
        if "/kubelet/" in p[6] or "/containerd/" in p[6]:
            continue
        seen.add(p[0])
        fs.append({"dev": p[0], "type": p[1], "size": int(p[2]), "used": int(p[3]),
                   "avail": int(p[4]), "pct": int(p[5].rstrip("%")), "mount": p[6]})
    for l in sh("df -Pi 2>/dev/null | tail -n +2").splitlines():
        p = l.split()
        for f in fs:
            if f["dev"] == p[0] and p[4].rstrip("%").isdigit():
                f["inode_pct"] = int(p[4].rstrip("%"))
    # Mount options: ext4 flips a filesystem to (emergency) read-only after an
    # I/O error, and the node keeps looking healthy to Kubernetes.
    for l in sh("findmnt -rn -o TARGET,OPTIONS 2>/dev/null").splitlines():
        p = l.split(None, 1)
        for f in fs:
            if len(p) == 2 and f["mount"] == p[0]:
                f["readonly"] = "ro" in p[1].split(",") or "emergency_ro" in p[1]
    ext4_err = {}
    for f in fs:
        if f["type"] == "ext4":
            out = sh(f"dumpe2fs -h {f['dev']} 2>/dev/null | grep -E '^(FS Error count|Last error time):'", 15)
            if out:
                ext4_err[f["mount"]] = dict(x.split(":", 1) for x in out.splitlines() if ":" in x)
    smart = []
    if have("smartctl"):
        for l in sh("lsblk -dn -o NAME,TYPE,SIZE,ROTA,MODEL 2>/dev/null").splitlines():
            p = l.split(None, 4)
            if len(p) < 4 or p[1] != "disk" or p[0].startswith(("loop", "zram", "sr")):
                continue
            try:
                j = json.loads(sh(f"smartctl -a -j /dev/{p[0]} 2>/dev/null", 25) or "{}")
            except Exception:
                j = {}
            nv = j.get("nvme_smart_health_information_log", {})
            attrs = {a["name"]: a.get("raw", {}).get("value") for a in
                     j.get("ata_smart_attributes", {}).get("table", [])}
            smart.append({
                "dev": p[0], "size": p[2], "rotational": p[3] == "1",
                "model": j.get("model_name") or (p[4] if len(p) > 4 else ""),
                "passed": j.get("smart_status", {}).get("passed"),
                "temp_c": j.get("temperature", {}).get("current"),
                "power_on_hours": j.get("power_on_time", {}).get("hours"),
                "nvme_pct_used": nv.get("percentage_used"),
                "nvme_media_errors": nv.get("media_errors"),
                "nvme_critical_warning": nv.get("critical_warning"),
                "nvme_spare_pct": nv.get("available_spare"),
                "reallocated": attrs.get("Reallocated_Sector_Ct"),
                "pending": attrs.get("Current_Pending_Sector"),
                "offline_uncorrectable": attrs.get("Offline_Uncorrectable"),
                "crc_errors": attrs.get("UDMA_CRC_Error_Count"),
            })
    return {"filesystems": fs, "smart": smart, "smartctl_present": have("smartctl"),
            "ext4_errors": {m: {k.strip(): v.strip() for k, v in e.items()} for m, e in ext4_err.items()}}


# ── temperatures & GPU ─────────────────────────────────────────────────────
def thermals():
    temps = []
    for z in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        t = read(z)
        if t.lstrip("-").isdigit():
            temps.append(int(t) / 1000)
    for h in glob.glob("/sys/class/hwmon/hwmon*/temp*_input"):
        t = read(h)
        if t.lstrip("-").isdigit():
            temps.append(int(t) / 1000)
    temps = [t for t in temps if 0 < t < 130]
    return {"max_c": max(temps) if temps else None}


def gpu():
    if not have("nvidia-smi"):
        return {"present": False}
    q = ("name,driver_version,temperature.gpu,memory.used,memory.total,"
         "utilization.gpu,power.draw")
    p = subprocess.run(f"nvidia-smi --query-gpu={q} --format=csv,noheader,nounits",
                       shell=True, capture_output=True, text=True, timeout=30)
    gpus = []
    for l in p.stdout.strip().splitlines():
        f = [x.strip() for x in l.split(",")]
        if len(f) >= 7:
            num = lambda s: float(s) if re.match(r"^-?[\d.]+$", s) else None
            gpus.append({"name": f[0], "driver": f[1], "temp_c": num(f[2]),
                         "mem_used_mb": num(f[3]), "mem_total_mb": num(f[4]),
                         "util_pct": num(f[5]), "power_w": num(f[6])})
    procs = sh("nvidia-smi --query-compute-apps=pid,used_memory,process_name "
               "--format=csv,noheader,nounits 2>/dev/null").splitlines()
    # a1 lost its GPU for 19 days because the prebuilt module lagged the kernel.
    newest = updates_cache.get("kernel_newest_installed", "")
    module_for_newest = None
    if newest:
        module_for_newest = rc(f"modinfo -k {newest} nvidia >/dev/null 2>&1") == 0
    return {"present": True, "ok": p.returncode == 0 and bool(gpus),
            "error": (p.stdout + p.stderr).strip()[:300] if p.returncode else "",
            "gpus": gpus, "compute_procs": len(procs),
            "module_for_newest_kernel": module_for_newest,
            "newest_kernel": newest}


# ── network ────────────────────────────────────────────────────────────────
def network():
    route = sh("ip -o route show default | head -1")
    m = re.search(r"dev (\S+)", route)
    iface = m.group(1) if m else ""
    base = f"/sys/class/net/{iface}"
    wifi = os.path.isdir(f"{base}/wireless") or os.path.isdir(f"{base}/phy80211")
    out = {
        "default_iface": iface, "wifi": wifi,
        "speed_mbps": read(f"{base}/speed"),
        "carrier_changes": read(f"{base}/carrier_changes"),
        "rx_errors": read(f"{base}/statistics/rx_errors"),
        "tx_errors": read(f"{base}/statistics/tx_errors"),
        "rx_dropped": read(f"{base}/statistics/rx_dropped"),
        "lan_ip": (re.search(r"src (\S+)", route) or [None, ""])[1],
        "wired_ifaces_down": [os.path.basename(p) for p in glob.glob("/sys/class/net/e*")
                              if read(p + "/operstate") == "down"],
    }
    if wifi:
        link = sh(f"iw dev {iface} link 2>/dev/null")
        out["wifi_signal_dbm"] = (re.search(r"signal: (-?\d+)", link) or [None, None])[1]
        out["wifi_bitrate"] = (re.search(r"tx bitrate: ([\d.]+ \S+)", link) or [None, None])[1]
        out["wifi_freq"] = (re.search(r"freq: ([\d.]+)", link) or [None, None])[1]
        out["wifi_usb"] = "usb" in os.path.realpath(f"{base}/device")
    gw = (re.search(r"via (\S+)", route) or [None, ""])[1]
    if gw:
        ping = sh(f"ping -c 5 -i 0.3 -W 1 {gw} 2>/dev/null | tail -2", 10)
        loss = (re.search(r"(\d+)% packet loss", ping) or [None, None])[1]
        if int(loss or 0) > 0:
            # 5 pings is a small sample (3 drops on a busy WiFi link read as 60%):
            # confirm with 20 before reporting loss.
            ping = sh(f"ping -c 20 -i 0.3 -W 1 {gw} 2>/dev/null | tail -2", 20)
            loss = (re.search(r"(\d+)% packet loss", ping) or [None, loss])[1]
        out["gw_loss_pct"] = loss
        out["gw_rtt_avg_ms"] = (re.search(r"= [\d.]+/([\d.]+)/", ping) or [None, None])[1]
    return out


# ── security posture ───────────────────────────────────────────────────────
def security():
    sshd = dict(l.split(None, 1) for l in sh("sshd -T 2>/dev/null").splitlines() if " " in l)
    listen = []
    for proto, flag in (("tcp", "-tlnpH"), ("udp", "-ulnpH")):
        for l in sh(f"ss {flag} 2>/dev/null").splitlines():
            p = l.split()
            if len(p) < 5:
                continue
            addr = p[3] if proto == "tcp" else p[3]
            host, _, port = addr.rpartition(":")
            if host.startswith(("127.", "[::1]", "100.")) or host.startswith("[fd7a"):
                continue  # loopback and tailnet-only listeners are not LAN exposure
            proc = (re.search(r'\("([^"]+)"', l) or [None, "?"])[1]
            listen.append({"proto": proto, "bind": "any" if host in ("0.0.0.0", "*", "[::]") else "addr",
                           "port": int(port) if port.isdigit() else port, "proc": proc})
    uniq = {(x["proto"], x["port"], x["proc"]): x for x in listen}
    keys = {}
    for home in HOME_DIRS + ["/root"]:
        ak = os.path.join(home, ".ssh/authorized_keys")
        if os.path.exists(ak):
            keys[os.path.basename(home)] = len([l for l in read(ak).splitlines()
                                                if l.strip() and not l.startswith("#")])
    shells = [l.split(":")[0] for l in read("/etc/passwd").splitlines()
              if l.split(":")[-1] not in ("/usr/sbin/nologin", "/bin/false", "/sbin/nologin", "/bin/sync")]
    auth = sh("journalctl -u ssh -u sshd --since '-7 days' --no-pager -o cat 2>/dev/null", 40)
    failed = re.findall(r"(?:Failed password|Invalid user|authentication failure).*?from (\S+)", auth)
    accepted = re.findall(r"Accepted \S+ for (\S+) from (\S+)", auth)
    lanonly = lambda ip: ip.startswith(("192.168.", "10.", "100.", "fd", "fe80", "172."))
    k3s_yaml = "/etc/rancher/k3s/k3s.yaml"
    ts = {}
    try:
        st = json.loads(sh("tailscale status --json 2>/dev/null") or "{}")
        me = st.get("Self", {})
        ts = {"online": me.get("Online"), "backend": st.get("BackendState"),
              "key_expiry": me.get("KeyExpiry"), "ssh_enabled": bool(me.get("SSH_HostKeys"))}
    except Exception:
        pass
    return {
        "ssh_password_auth": sshd.get("passwordauthentication"),
        "ssh_root_login": sshd.get("permitrootlogin"),
        "ssh_kbd_interactive": sshd.get("kbdinteractiveauthentication"),
        "ssh_x11": sshd.get("x11forwarding"),
        "authorized_keys": keys,
        "login_shell_users": shells,
        "nopasswd_sudo": sh("grep -rhs NOPASSWD /etc/sudoers /etc/sudoers.d 2>/dev/null | "
                            "grep -v '^#' | awk '{print $1}' | sort -u").split(),
        "listening": sorted(uniq.values(), key=lambda x: (x["proto"], str(x["port"]))),
        "ufw": sh("ufw status 2>/dev/null | head -1"),
        "nft_rules": sh("nft list ruleset 2>/dev/null | grep -c 'drop\\|reject'"),
        "fail2ban": sh("systemctl is-active fail2ban 2>/dev/null"),
        "ssh_failed_7d": len(failed),
        "ssh_failed_sources": len(set(failed)),
        "ssh_failed_public_sources": len({ip for ip in failed if not lanonly(ip)}),
        "ssh_accepted_7d": len(accepted),
        "ssh_accepted_public_sources": len({ip for _u, ip in accepted if not lanonly(ip)}),
        "secure_boot": sh("mokutil --sb-state 2>/dev/null | head -1"),
        "k3s_kubeconfig_mode": oct(os.stat(k3s_yaml).st_mode & 0o777) if os.path.exists(k3s_yaml) else None,
        "docker_tcp_exposed": any(x["proc"] == "dockerd" for x in listen),
        "apparmor": sh("aa-status --enabled 2>/dev/null; echo $?").splitlines()[-1:] == ["0"],
        "tailscale": ts,
        # Remote-access / tunnel daemons widen the attack surface beyond the LAN.
        # Names only - their command lines can carry tunnel tokens.
        "remote_access_daemons": sorted(set(sh(
            "ps -eo comm= | grep -iE '^(cloudflared|ngrok|frpc|zerotier-one|teamviewerd|anydesk|rustdesk|"
            "x11vnc|Xtigervnc|Xvnc|xrdp|sunshine)' | sort -u").split())),
        "secrets_in_process_args": int(sh(
            "ps -eo args= | grep -ciE -- '--token[= ]+[A-Za-z0-9_.-]{20,}|--password[= ]+[^ ]{6,}|"
            "api[-_]?key[= ]+[A-Za-z0-9_-]{16,}' ") or 0),
        "world_writable_etc": sh("find /etc -xdev -type f -perm -0002 2>/dev/null | head -5", 20).splitlines(),
    }


# ── reclaimable space ──────────────────────────────────────────────────────
def cleanup():
    out = {"journal_bytes": None, "items": []}
    j = sh("journalctl --disk-usage 2>/dev/null")
    m = re.search(r"take up ([\d.]+)([KMGT])", j)
    if m:
        out["journal_bytes"] = int(float(m.group(1)) * {"K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[m.group(2)])

    def add(kind, path, size, note=""):
        if size and size > 200e6:
            out["items"].append({"kind": kind, "path": path, "bytes": size, "note": note})

    add("apt-cache", "/var/cache/apt/archives", du_bytes("/var/cache/apt/archives"))
    add("coredumps", "/var/lib/systemd/coredump", du_bytes("/var/lib/systemd/coredump"))
    add("var-crash", "/var/crash", du_bytes("/var/crash"))
    running = sh("uname -r")
    inst = updates_cache.get("kernels_installed", [])
    old = [k for k in inst if k not in (running, inst[-1] if inst else "")]
    out["old_kernels"] = old
    out["snap_disabled"] = int(sh("snap list --all 2>/dev/null | grep -c disabled") or 0)
    if have("docker"):
        df = sh("docker system df --format '{{.Type}}\t{{.Size}}\t{{.Reclaimable}}' 2>/dev/null", 40)
        out["docker_df"] = df.splitlines()
        out["docker_containers"] = sh(
            "docker ps -a --format '{{.Names}}\t{{.Status}}\t{{.Image}}' 2>/dev/null", 20).splitlines()[:40]
    if have("k3s"):
        info = sh("k3s crictl imagefsinfo -o json 2>/dev/null", 30)
        try:
            fsinfo = json.loads(info)["status"]["imageFilesystems"][0]
            out["containerd_image_bytes"] = int(fsinfo["usedBytes"]["value"])
        except Exception:
            pass
        out["containerd_images"] = len(sh("k3s crictl images -q 2>/dev/null", 30).split())
    for home in HOME_DIRS:
        user = os.path.basename(home)
        for kind, rel in (("hf-cache", ".cache/huggingface"), ("pip-cache", ".cache/pip"),
                          ("uv-cache", ".cache/uv"), ("npm-cache", ".npm"),
                          ("trash", ".local/share/Trash"), ("downloads", "Downloads"),
                          ("ollama", ".ollama"), ("conda-pkgs", "miniconda3/pkgs"),
                          ("conda-pkgs", "anaconda3/pkgs"), ("docker-user", ".docker")):
            p = os.path.join(home, rel)
            if os.path.isdir(p):
                add(kind, p, du_bytes(p), user)
        # Virtualenvs / conda envs: size plus how long since anything in them was touched.
        venvs = sh(f"timeout 40 find {home} -xdev -maxdepth 6 -name pyvenv.cfg "
                   f"-not -path '*/node_modules/*' 2>/dev/null | head -80", 45).splitlines()
        envs = [os.path.dirname(v) for v in venvs]
        for base in ("miniconda3/envs", "anaconda3/envs", "miniforge3/envs", ".conda/envs"):
            envs += [d for d in glob.glob(os.path.join(home, base, "*")) if os.path.isdir(d)]
        for e in envs[:80]:
            size = du_bytes(e, 15)
            if not size or size < 300e6:
                continue
            try:
                # atime of the interpreter = last time the env actually ran
                py = os.path.join(e, "bin/python")
                last = max(os.stat(py).st_atime, os.path.getmtime(e)) if os.path.exists(py) else os.path.getmtime(e)
            except OSError:
                last = None
            out["items"].append({"kind": "python-env", "path": e, "bytes": size,
                                 "idle_days": int((NOW - last) / 86400) if last else None})
        top = sh(f"timeout 45 du -x -d1 -B1 {home} 2>/dev/null | sort -rn | head -9", 50)
        out.setdefault("home_top", {})[user] = [
            {"bytes": int(l.split(None, 1)[0]), "path": l.split(None, 1)[1]}
            for l in top.splitlines() if l.split(None, 1)[0].isdigit()][1:]
    out["items"].sort(key=lambda i: -i["bytes"])
    out["items"] = out["items"][:40]
    return out


# ── control-plane extras (only where the k3s server runs) ─────────────────
def control_plane():
    if rc("systemctl is-active k3s >/dev/null 2>&1") != 0:
        return None
    data_dir = "/var/lib/rancher/k3s"
    cfg = read("/etc/rancher/k3s/config.yaml")
    m = re.search(r"data-dir:\s*(\S+)", cfg)
    if m:
        data_dir = m.group(1).strip("\"'")
    certs = []
    for c in glob.glob(f"{data_dir}/server/tls/*.crt")[:40]:
        end = sh(f"openssl x509 -enddate -noout -in {c} 2>/dev/null | cut -d= -f2")
        if end:
            try:
                ts = time.mktime(time.strptime(end, "%b %d %H:%M:%S %Y %Z"))
                certs.append((int((ts - NOW) / 86400), os.path.basename(c)))
            except ValueError:
                pass
    db = f"{data_dir}/server/db/state.db"
    return {
        "data_dir": data_dir,
        "datastore": "sqlite" if os.path.exists(db) else "etcd/other",
        "db_bytes": os.path.getsize(os.path.realpath(db)) if os.path.exists(db) else None,
        "cert_min_days": min(certs)[0] if certs else None,
        "cert_min_name": min(certs)[1] if certs else None,
        "secrets_encryption": sh("k3s secrets-encrypt status 2>/dev/null | head -1", 20),
        "token_mode": oct(os.stat(f"{data_dir}/server/node-token").st_mode & 0o777)
        if os.path.exists(f"{data_dir}/server/node-token") else None,
        "etcd_snapshots": len(glob.glob(f"{data_dir}/server/db/snapshots/*")),
    }


# ── coding agents (Claude Code / Codex / Hermes) ───────────────────────────
def agents():
    """Read what scripts/node-agent-status.sh publishes for node-exporter, so
    the report and the Prometheus alert can never disagree. Booleans and
    version strings only - no account names."""
    path = "/var/lib/node_exporter/textfile/agents.prom"
    text = read(path)
    if not text:
        return {"reporter": False}
    out = {"reporter": True, "tools": {}}
    for line in text.splitlines():
        m = re.match(r'homelab_agent_cli_(installed|logged_in|info)\{tool="(\w+)"(?:,version="([^"]*)")?\} (\d)', line)
        if m:
            kind, tool, version, val = m.groups()
            t = out["tools"].setdefault(tool, {})
            if kind == "info":
                t["version"] = version
            else:
                t[kind] = val == "1"
            continue
        m = re.match(r"homelab_agent_(remote_control_up|status_timestamp_seconds) (\d+)", line)
        if m and m.group(1) == "remote_control_up":
            out["remote_control_up"] = m.group(2) == "1"
        elif m:
            out["age_s"] = int(NOW - int(m.group(2)))
    return out


if __name__ == "__main__":
    doc = {"probe_version": 1, "collected_at": NOW, "is_root": os.geteuid() == 0}
    updates_cache = {}
    sections = [("identity", identity), ("updates", updates), ("crashes", crashes),
                ("disks", disks), ("thermals", thermals), ("gpu", gpu),
                ("network", network), ("security", security), ("cleanup", cleanup),
                ("control_plane", control_plane), ("agents", agents)]
    for name, fn in sections:
        t0 = time.time()
        try:
            doc[name] = fn()
            if name == "updates":
                updates_cache = doc[name]
        except Exception as e:  # one broken check must not sink the probe
            doc[name] = {"probe_error": f"{type(e).__name__}: {e}"[:300]}
        doc.setdefault("timings_s", {})[name] = round(time.time() - t0, 1)
    print(json.dumps(doc))
