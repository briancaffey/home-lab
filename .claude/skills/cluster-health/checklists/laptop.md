# Laptop node (blade, x1, t430)

Laptops used as agents. WiFi is accepted where the inventory says `wifi-ok`
(blade, x1); t430 is wired.

Same checks as `gpu-workstation.md`, with these differences:

| Check | Why it differs |
|---|---|
| WiFi uplink | not a finding when `wifi-ok`; link flaps and gateway loss still are |
| GPU checks | only where the inventory expects a GPU (blade) |
| blade after a kernel bump | confirm `linux-modules-nvidia-580-open-<kernel>` exists (check 4) - it booted with no GPU once |
| Hardware watchdog | often absent on laptops; the sysctl guard is enough |
| Failed systemd units | desktop snaps fail harmlessly; reported as low |
| Leftover host Docker | laptops carry old experiments: exited containers and unused images are cleanup items |
| Lid / sleep | a node that sleeps shows up as unclean shutdowns and NotReady |

Small disks (t430: 29 GB free is a low finding) fill fastest - check cleanup first.
