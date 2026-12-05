---
title: 能找到人的告警
tags: [observability, alerting, alertmanager, telegram, karma]
description: 从规则朝虚空开火，到手机嗡嗡作响——完整的告警管线。
---

# 能找到人的告警

**这是什么：** 一条把"某个指标越线了"变成"我手机响了"的管线。Prometheus 计算规则，**Alertmanager** 负责分组和路由，**Telegram** 送达我的口袋，**Mailpit** 保留一份永在线的书面记录，而 **Karma**（`karma.lan`）是我想看全景、想静默某条告警时的仪表盘。

**它为什么存在——缺失器官的故事：** 有好几个星期，这个实验室有告警*规则*，却没有任何地方可以投递。Prometheus 尽职尽责地计算着 `VLLMTargetDown` 和它的朋友们，把它们标成 FIRING……然后射进虚空。Alertmanager 根本不存在。这个教训可以推而广之：监控教程热爱仪表盘、跳过投递环节，而一条没人收到的规则只是日记，不是告警。与此同时，账单在堆积——Jellyfin 曾经宕了*三天*、一个开发部署崩溃循环了*十三天*，才被别的东西偶然翻出来。

{/* screenshot: observability/karma.png — karma with a firing test alert */}
{/* screenshot: observability/telegram-alert.png — the phone view, redact chat details */}

**我每天从中得到什么：**
- 📱 任何真实问题 → 几秒内到 Telegram（节点宕机、磁盘快满、端点死亡）
- 🧾 每条告警*及其恢复* → Mailpit，就算我划掉了手机通知，记录永远都在
- 🖥️ 看全景用 `karma.lan`：什么在触发、怎么分的组、维护窗口静默已知问题
- 🔗 每条告警都带一个可点击的 `prometheus.lan` 链接，直达触发它的查询——点一下，看到曲线，明白问题的形状

**这套规则包是挣来的，不是抄来的。** 每条规则都能追溯到一个真实事件：5 分钟触发的 `NodeDown` 之所以存在，是因为 x1（一台笔记本节点）曾在凌晨 5:40 耗尽电池，十二个小时无人知晓。磁盘将满的规则存在，是因为这里的每个字节都住在节点本地磁盘上。而推理舰队适用一套截然不同的哲学——见下文。

**`node-runaway` 规则组（2026-09-22 新增）。** 最新的这几条规则是代价最高的。控制平面[在一次内核锁死里空转了九个小时](/hardware/nodes#a3--control-plane)——两个核心 100% 处于*内核态*，机器摸上去发烫——却没有一条告警触发，因为 `NodeDown` 盯的是"节点不再应答"，而 a3 始终没有完全不应答：node-exporter 还活着，只是从一台网络栈已被卡住的机器上慢吞吞地回话。缺口在于我没有一条规则描述"节点活着，但卡住了"。现在有四条，都由 node-exporter 提供数据：

- `NodeCPUStuckInKernel`（**critical**）——任意单个 CPU 内核态占比超过 95% 持续十分钟。这是软锁死的指纹，那天早上它会在 09:25 触发，而不是等我 18:22 才发现。
- `NodeHighTemperature`——任意核心温度传感器超过 95 °C 持续十分钟。把我真正注意到的那个症状写成规则。
- `NodeIOStalled`——压力停滞（PSI）的 I/O "full" 超过 50% 持续三十分钟，因为 a3 的数据目录在机械盘上，每次重启后都有一刻钟的 I/O 饱和，让 Pod 看起来坏了，其实只是在等。
- `NodeRebooted`——启动时间变了。节点现在会[在锁死时自行重启](/foundations/k3s#nodes-that-reboot-themselves)，这正是我要的，但一次自我触发的重启绝不该是个意外。

这些规则和其他规则一起放在 [`clusters/home/monitoring/config/homelab-alerts.yml`](https://github.com/briancaffey/home-lab/blob/main/clusters/home/monitoring/config/homelab-alerts.yml)，按老路子到达 Prometheus：Argo CD 同步配置，Reloader 重启 Prometheus。

{/* screenshot: observability/node-runaway-cpu-graph.png — a3's per-CPU system-mode graph from 2026-09-22, two flat lines at 100% */}

## 常在线节点与预期会离线的节点 {#always-on-nodes-and-expected-offline-ones}

直到 2026 年 12 月，`NodeDown` 对所有节点一视同仁。听起来公平，其实不然，因为七个节点里有三个经常按计划离线：a2 双系统启动 Windows 打游戏，blade 是一台同样如此的游戏本，spark 有时会关机。于是 `NodeDown` 几乎每天都会为其中一台响一次，我也学会了看都不看就划掉。

:::warning[🔥 War story]
2026-12-01 前后，有线 192.168.4.x 路径（eero → Netgear → TP-Link 交换机）上的那台 Netgear 路由器卡死了。a1 和 t430 挂在它后面，两台都断网了大约四天半，直到 2026-12-05 我给 Netgear 断电重启才恢复（只重启交换机没用）。`NodeDown` 按时为它们两个都触发了，而我没注意到，因为它看起来和平常 a2、spark 的告警一模一样。规则本身是好的。失灵的是我的注意力，因为这条规则早已把我训练成会无视它。一个平时总是噪音的告警，没法告诉你它不是噪音的那一次。
:::

所以现在规则包按节点*应有*的表现把它们分成两组：

- `NodeDown`（**critical**，5 分钟）只覆盖常在线的节点：a1、a3、x1 和 t430。这几台里任何一台连不上，就是出事了，应该把我叫醒。
- `ExpectedHostOfflineLong`（**warning**，24 小时）覆盖 a2、spark 和 blade。离线一个晚上对它们来说很正常。离线超过一天，多半意味着机器还停在 Windows 里、被拔了电，或者丢了，值得去看一眼。
- `TargetDown` 不再重复报节点故障。它跳过 node-exporter 这个 job（上面两条规则已经覆盖），并且压制所在主机 node-exporter 已经挂掉的所有目标。一台机器掉线时，我收到的是这台主机的一条告警，而不是它上面每个 exporter 各一条。

这些规则按局域网 IP 匹配节点，所以新节点得手动加到正确的组里。这是刻意的：一台节点是不是常在线，由我决定，而不是靠推断。规则在 [`homelab-alerts.yml`](https://github.com/briancaffey/home-lab/blob/main/clusters/home/monitoring/config/homelab-alerts.yml) 里。

**"停放不等于宕机。"** 这里的模型服务器为了共享四块 GPU 而频繁缩容到零——那是一种运维节奏，不是故障。所以推理舰队完全豁免*存在性*告警；取而代之的是**行为**规则（KV-cache 压力、请求积压、首 token 变慢），它们只在模型正经服务时*才可能*触发，停放时自动沉默。每个服务零配置，两个方向都正确。

三个告警源共享同样两条通道：Prometheus/Alertmanager（指标）、**Gatus**（18 个端点健康检查——`jellyfin.lan` 真的在应答吗？）、**Scrutiny**（磁盘健康）。一部手机，一份书面记录，谁先发现谁上报。

```mermaid
flowchart LR
    P[Prometheus 规则] --> AM[Alertmanager]
    GA[Gatus——18 个端点] --> TG
    SC[Scrutiny——12 块磁盘] --> TG
    AM --> TG[📱 Telegram]
    AM --> MP[📬 Mailpit 记录]
    GA --> MP
    SC --> MP
    AM --> K[Karma 仪表盘]
```

配置住在 [`clusters/home/monitoring/`](https://github.com/briancaffey/home-lab/tree/main/clusters/home/monitoring)；Alertmanager 的配置本身是一个带外 Secret，因为它触及 Telegram 凭据——这一页里唯一在 git 中找不到的部分，故意的。
