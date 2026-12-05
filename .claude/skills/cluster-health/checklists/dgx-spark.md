# DGX Spark (spark)

arm64, 128 GB unified memory (GPU memory *is* system memory), NVIDIA's own
kernel line (`linux-nvidia-hwe-24.04`), one NVMe. Hosts the large LLM slot.

Same checks as `gpu-workstation.md`, with these differences:

| Check | Why it differs |
|---|---|
| Memory % is the GPU-memory gauge | no separate VRAM figure from `nvidia-smi`; the report sums per-pod VRAM from `vram-reporter` |
| Kernel meta-package is `linux-nvidia-hwe-24.04` | generic kernels are wrong for this box |
| OS updates follow NVIDIA's guide (drain → apt → fwupd → reboot) | firmware and kernel ship together |
| Kernel error count is naturally noisy (arm-smmu, mt76) | only the named patterns (Oops, stall, Xid, I/O) count |
| node-exporter runs with `--no-collector.cpufreq` | reading cpufreq sysfs blocks forever on this hardware |
| Lockup guard | the Intel watchdog part does not apply, but `softlockup_panic` does |

Watch closely: security updates (it has no unattended-upgrades by default),
WiFi link flaps, Hugging Face cache and Downloads growth, old NVIDIA kernels.
