---
title: 七台机器
description: 构成集群的七个节点——三台 RTX 4090 塔式机、一台 RTX 5090 游戏本、两台改用的 ThinkPad，以及一台 arm64 DGX Spark。
tags: [hardware, nodes, k3s]
---

# 七台机器

集群是先围绕 GPU 建起来的。主要目标是在家里运行 AI 推理，所以机器是按这个需求选的，其他服务——媒体、照片、文档、Git——是后来才加进来的，因为硬件已经在运行了。

它由七台不同的电脑组成，连在同一个家庭网络上，大多走 WiFi，运行 k3s。它们并不相同，实验室里有几个设计决策就是为了绕开某台特定机器的具体限制。

| 节点 | 角色 | CPU 架构 | GPU | 说明 |
|------|------|----------|-----|------|
| **a3** | 控制平面 + 工作节点 | amd64 | RTX 4090 | i9-14900K；运行唯一的 k3s server |
| **a2** | 工作节点 | amd64 | RTX 4090 | 最忙的节点；磁盘最多 |
| **a1** | 工作节点 | amd64 | RTX 4090 | 图像生成（FLUX 3 Klein）；有线，位于 .4.x 子网 |
| **blade** | 工作节点 | amd64 | RTX 5090 Laptop（24 GB） | 游戏本；语音模型；双系统 |
| **x1** | 工作节点 | amd64 | 无 | 纯 CPU 笔记本 |
| **t430** | 工作节点 | amd64 | 无 | 纯 CPU 的 ThinkPad；有线，位于 .4.x 子网；运行纯 CPU 的 TTS |
| **spark** | 工作节点 | arm64 | GB10（128 GB 统一内存） | arm64；本地 LLM；经常离线 |

a2、blade 和 spark 会按计划地时在时不在：a2 和 blade 双系统启动 Windows，spark 有时会关机。另外四台则应当一直在线，而从 2026 年 12 月起，[告警](/observability/alerting)对这两组区别对待。

```mermaid
flowchart LR
  subgraph lan["192.168.5.x — 主局域网（WiFi）"]
    a3["a3 · .173<br/>控制平面"]
    a2["a2 · .96<br/>RTX 4090"]
    x1["x1 · .174<br/>ThinkPad"]
  end
  subgraph lan4["192.168.4.x — 有线"]
    a1["a1 · .25<br/>RTX 4090"]
    t430["t430 · .35<br/>ThinkPad，CPU"]
  end
  subgraph lan6["192.168.6.x — 另一个子网"]
    spark["spark · .19<br/>DGX Spark"]
    blade["blade · .3<br/>RTX 5090 Laptop"]
  end
  lan <--> router(("eero mesh"))
  lan4 <--> netgear["Netgear 路由器<br/>+ TP-Link 交换机"] <--> router
  lan6 <--> router
```

## a3 —— 控制平面 {#a3--control-plane}

a3 运行着唯一的 k3s server，所以它一旦宕机，集群的 API 也随之停止。该 server 使用 SQLite 而非高可用方案，这是一个已知且被接受的风险。a3 还配有一块 RTX 4090、一块 2.6 TB 的数据盘，并承载着最需要稳定的服务：密码保险库、Prometheus 和平台的对象存储。

它是一颗 i9-14900K，装在华硕 Z790 主板上；2026 年 9 月，它给我上了这个实验室迄今最昂贵的一课。

:::warning[🔥 War story]
2026-09-22 那天，我发现 a3 摸上去发烫、往外吹热风，SSH 也连不上。它已经这样**九个小时**了，而由于 a3 是唯一的控制平面，集群 API 这九个小时里一直处于降级状态。我的第一反应是风扇坏了，或者某个 GPU 任务失控。都不是。旧的 6.17 内核里有一个 Linux 内核 bug，把两个 CPU 核心困进了*内核内部*的死循环：一个正在读取 `/proc/*/maps` 的 `fuser` 进程，和一个正在处理缺页的 `kubectl`，同时卡在了同一棵内存映射树的遍历里。两个核心以满睿频空转九个小时，这*就是*热量的来源。这条卡死的路径还握着内核的网络锁，于是 SSH、NetworkManager 和 k3s 一起被卡住。内核其实完全清楚发生了什么——日志的最后一行就是 `soft lockup - CPU#12 stuck for 30629s`——但机器上没有任何东西被配置成对此做点什么。一台无头（headless）机器陷入内核锁死，在有人走过去之前，它就是一台暖风机。

a3 为什么在跑一个有 bug 的内核？因为它装的是一个"裸"内核包，没有元包（meta-package），所以从来收不到任何小版本更新；与此同时 a1 早已悄悄用上了 7.0 HWE 线，从没锁死过一次。而且 `intel-microcode` 包不知何时被卸掉了，这颗 14900K 一直跑在 2023 年的 BIOS 微码上——内核每次启动都在给自己打 `CPU_OUT_OF_SPEC` 的污点标记，而我从来没看过。这不是根因，但恰恰是最不该跑着陈旧微码的那颗 CPU。
:::

修复分三层，全部在 [`scripts/node-lockup-guard.sh`](https://github.com/briancaffey/home-lab/blob/main/scripts/node-lockup-guard.sh) 里，现在作为标准准备工作的一部分在每台 amd64 节点上运行：内核被设置为在软锁死或硬锁死时**直接 panic 并重启**，而不是空转（从卡住到重新开机大约 75 秒）；Intel 芯片组的**硬件看门狗**在启动时加载、由 systemd 喂狗，这样即使 PID 1 停止运行主板也会自行复位；`intel-microcode` 也装回来了，CPU 开机就能用上当前微码。在 a3 上，这个脚本还额外安装了 HWE 内核元包，把它升到了 7.0，更重要的是从此它会持续收到更新。配套的一组[告警](/observability/alerting)现在会在 CPU 被钉在内核态、核心过热、I/O 停滞或意外重启时触发。完整的事后分析（含内核栈）在仓库里的 [`docs/22`](https://github.com/briancaffey/home-lab/blob/main/docs/22-a3-thermal-runaway-postmortem.md)。

这个守护在 2026 年 11 月迎来了第一次实战。我在 a3 的 4090 上试跑 [TRELLIS.2](/ai/trellis2) 图生 3D 模型，两次测试生成都在密集的编译和 IO 期间撞上了另一个内核 bug（7.0.0-42 上的 `kernel BUG at fs/namei.c:934`）。panic-on-oops 每次都让 a3 自动重启，集群大约五分钟就恢复了，全程没人插手。journal 里什么都没有，所以内核栈是从 `/var/lib/systemd/pstore` 里捞出来的。结论是一条安置规则：突发性的 GPU 任务不上控制平面，TRELLIS 跑在 a2 上。

这次排查还翻出了一个慢性问题：a3 的 k3s 数据目录——containerd 的镜像存储加上大约 14 GB 的节点本地数据库卷——放在一块 5400 转的机械硬盘上，所以每次重启之后都要经历大约十五分钟的 I/O 饱和，等所有东西重新起来。这不是发热的原因，但正是 a3 重启后 Pod 看起来"抖"的原因。此后集群数据库和节点本地卷都已挪到 SSD 上，而大块数据（对象存储、有声书媒体）刻意留在机械盘上，这样 228 GB 的 SSD 只装需要快的东西。细节见 [`docs/22`](https://github.com/briancaffey/home-lab/blob/main/docs/22-a3-thermal-runaway-postmortem.md) 的附录。BIOS 更新仍在 a3 的清单上。

## a2 —— 最忙的节点

a2 运行的服务最多，远超其他节点：全家的 DNS（Pi-hole）、Git 托管平台、容器镜像仓库、CI 运行器、所有媒体服务，以及备份目标。它能承担这些，是因为它的磁盘最多——两块 2 TB NVMe，加上 6 TB 和 4 TB 的机械盘，还有一块几乎空着的 5.5 TB 盘，用作下载、备份和存储副本的着陆区。新服务通常都放在这里。

a2 也是我的游戏电脑。它双系统启动 Windows，所以经常显示为 `NotReady`，这是预期之内的。麻烦在于它托管的其他东西：Argo CD、Forgejo、Harbor，还有 Pi-hole——集群内的 `*.lan` DNS 就是转发给它的。大多数时候 a2 从 Windows 回来后一切都会自动重连。2026 年 11 月那次没有。

:::warning[🔥 War story]
一次例行更新加重启之后，a2 跟自己死锁了。Pi-hole 的 Pod 绑定了 `hostPort: 53`，这意味着节点自己的 DNS 查询会被 DNAT 进 Pi-hole 的 Pod。而那个 Pod 没有镜像可以运行。与此同时，kubelet 的镜像垃圾回收清空了镜像缓存，因为根盘用到了 85%，恰好就是 kubelet 默认的高水位阈值。它删掉了一切，包括每个 Pod 沙箱都需要的 `pause` 镜像。Harbor 也跑在 a2 上，所以 a2 得通过 Harbor 去拉 Harbor 自己的镜像，而 Harbor 没在运行；每次拉取又都需要 DNS，而 DNS 是一个没有镜像的 Pod。每一块都在等另一块。我手动打破了这个环：把 Pi-hole 缩到 0，让 a2 的 DNS 落到一个能应答的地方；用 `k3s ctr` 把缺失的镜像直接拉进 containerd；等 Harbor 起来后再把 Pi-hole 恢复。这是[七月那次 Pi-hole 死锁](/blog/2026/07/07/the-pihole-deadlock)换了个形式重演，教训也一样：**节点启动某个 Pod 时，绝不应该依赖它自己托管的 Pod。**三项后续：让 CoreDNS 自己应答 `*.lan`，把 a2 的解析器指向路由器，并给 a2 腾出足够的磁盘，让镜像 GC 永远不会在启动期间触发。
:::

## a1 —— 图像生成 {#a1--image-generation}

第三台配备 RTX 4090 的机器。它以前承载语音模型，但 2026 年 11 月它的显卡给了 fp8 版的 [FLUX 3 Image Klein](/ai/flux3-klein)（`flux3-klein-4090`），语音模型则搬到了 [blade](#blade--the-gaming-laptop)。从 2026 年 12 月起，FLUX 3 Klein 实际就是由 a1 提供服务的。它常驻的服务比 a2 或 a3 少。它现在插着网线，和 t430 一起位于有线的 192.168.4.x 子网。它也是上面 a3 那段故事里的对照组：同一档硬件、HWE 内核、连续运行数周、零锁死。

:::warning[🔥 War story]
大约十九天里，a1 的 RTX 4090 什么也没干，也没有任何东西告诉我。a1 的 NVIDIA 驱动来自 Ubuntu 预编译的 `linux-modules-nvidia-595-open-*` 包——为某一个确切内核构建的内核模块——而不是由 DKMS 在本机编译。本该跟踪最新内核的那个元包卡在了一个旧内核上，而更新的内核还在不断安装并成为默认启动项。于是 a1 启动进了一个没有 `nvidia.ko` 的内核。节点是 `Ready`，不需要 GPU 的 Pod 照常运行，GPU 负载则安静了下来。这看起来和"停放"一模一样，而"停放不等于宕机"正是我刻意写进[告警](/observability/alerting)的规则。为当前运行的内核装上对应的模块元包后，显卡就回来了。a2 和 a3 用的是 `nvidia-dkms`，每次装内核都会重新编译模块，所以没有这种故障模式。教训：用预编译内核模块时，**驱动和内核是两个必须一起前进的包**；我需要的检查是"这台 GPU 节点没有 GPU"，而不只是"这个 Pod 挂了"。
:::

## blade —— 游戏本 {#blade--the-gaming-laptop}

一台雷蛇 Razer Blade 16，配 RTX 5090 Laptop GPU（24 GB，Blackwell）。它在 2026-11-08 作为 agent 加入集群。它是一台走 WiFi 的笔记本，和 spark 一样位于 192.168.6.x 子网，而且双系统启动 Windows 打游戏，所以和 a2 一样，有时它就是不在。对它跑的东西来说这可以接受：NVIDIA 的语音 NIM，[Magpie TTS](/ai/inference-fleet#voices-live-on-blade) 和 Studio Voice。从 2026 年 12 月起，这两个服务都固定在 blade 上，好让 a2 的 4090 留给 LTX-2.5 视频服务器和 [TRELLIS.2](/ai/trellis2)。blade 进了 Windows 时，实验室的 GPU 语音就离线，这一点我接受。

它的 NVIDIA 驱动来自 Ubuntu 预编译的 `linux-modules-nvidia-580-open-<kernel>` 包，正是让 a1 丢了十九天 GPU 的那种方式（故事见下文）。blade 加入当天就遇到了自己的小版本：它启动了一个没有对应模块的新内核，GPU 不见了。所以 blade 上的内核一有变动，我第一件事就是跑 `nvidia-smi`。从 12 月起，无人值守升级已经完全动不了内核和驱动（见[让内核和驱动一起走](#holding-the-kernel-and-the-driver-together)）。

## x1 —— 笔记本节点

一台 ThinkPad X1 Carbon，纯 CPU，加入集群用来承载 [Hermes](/ai/hermes)——集群内的 AI 智能体——以及浏览器版代码编辑器。笔记本很适合当智能体宿主：它安静、低功耗，电池相当于自带的 UPS。有一个需要注意的地方是，电池也会掩盖供电问题：如果电源线松了，机器会靠电池继续运行，直到电量耗尽才关机。为此它现在设置了电池告警。

## t430 —— 第二台笔记本节点 {#t430--the-second-laptop-node}

一台老旧的 ThinkPad T430：四核、8 GB 内存、约 108 GB 的 SATA SSD，没有 GPU。它是编队里最弱的机器，远弱于其他——而这正是重点：它来这儿是为了吸收一些小型的纯 CPU 服务，把 4090 机器腾出来干 GPU 的活。和 x1 一样，它被刻意排除在 Longhorn 存储成员之外，也不承担任何 GPU 角色：一台孱弱的旧笔记本不适合承载复制存储或模型权重。它还位于自己的子网上（192.168.4.x），因此顺便验证了一件事：节点不必和主局域网同网段也能加入。从 2026 年 11 月起它插上了网线，和 a1 接在同一台交换机上。

好几个月里它一个工作负载都没有。2026 年 11 月它迎来了第一个，而且出乎我意料的是，那是一个推理服务：[nano-edge-tts](/ai/nano-edge-tts)，一个小到连这颗 2012 年的 i5-3320M 都能以约 7 倍实时的速度运行的文字转语音模型。权重直接打包在镜像里，所以"孱弱的笔记本上不放模型权重"这条规矩在精神上依然成立：没有卷，节点挂了也没有任何东西会丢。

而给它做上线（onboarding）时，有意思的部分才开始。

:::warning[🔥 War story]
t430 在 `kubectl get nodes` 里显示为 `Ready`，我差点就打了勾、翻篇了。但*加入*集群和*为集群做好准备*是两码事。加入只需要一个 token；而真正让一台笔记本节点保持健康的东西全都是另外的主机准备工作——屏蔽睡眠和挂起、告诉它忽略合盖、关闭 WiFi 省电（就是这一项防止笔记本节点抖动成 `NotReady`）、调高 inotify 上限好让监视文件的 Pod 不至于 crashloop、信任局域网证书颁发机构（CA），以及固定 `harbor.lan`。在 t430 上，这些全都被悄悄跳过了。（这份清单后来又长了一项：上面 a3 故事里的内核锁死守卫，如今也是必做的准备工作。）它是靠运气 `Ready`，不是靠真的就绪。我反复重新学到的教训：绿色的节点状态只告诉你 kubelet 在和 API 通话——它对准备工作是否做过只字不提。去核实准备工作，别信状态。
:::

## spark —— arm64 节点

一台 NVIDIA DGX Spark：arm64 架构、GB10 芯片，以及 **128 GB 由 GPU 和 CPU 共享的统一内存**，这让它装得下 4090 装不下的模型。它与其他节点有几处不同：不同的 CPU 架构（镜像必须是多架构的才能在它上面运行）、不同的子网，以及经常离线。集群把它当作专用节点，不在它上面运行任何关键服务。它的主要工作是实验室的本地 LLM 槽位，从 2026 年 12 月起放的是 [FP8 版 Qwen4-35B-A3B](/ai/inference-fleet)，也就是 [Hermes](/ai/hermes) 不用我的 ChatGPT 订阅时所用的模型。这个模型要占 spark 约 70% 的内存，所以以前住在这里的大图像模型都停放了：[Qwen-Image 2.1](/ai/qwen-image) 从 11 月起，[FLUX 3 Image Klein](/ai/flux3-klein)（bf16 版和 NVIDIA NIM 版）从 12 月起，Klein 的服务也随之搬到了 a1。音乐生成和语音转文字仍和 LLM 一起跑在 spark 上。spark 仍然走 WiFi，而 WiFi 会截断几个 GB 的下载，所以换模型之前，模型权重和镜像会先预先放到节点上，而不是在启动时拉取。

12 月我还把旧一代的模型从 spark 的磁盘上删掉了：Ripple-65B、Nemotron 3 Nano、Nemotron Omni、Bolt、Qwen-Image 2.1 和 Qwen3.6-27B，大约 420 GB。它们的 overlay 还留在 git 里，但现在要用回其中任何一个，都得重新下载。

## 打补丁日

2026-11-07，我把 a1、a2 和 a3 全部更新并重启了一遍。a1 和 a3 现在跑的是 7.0.0-42 HWE 内核，a2 是 6.8.0-149，全部通过内核元包安装，这样它们会持续收到修复（原因就是上面 a3 的故事）。spark 是我刻意跳过的：它是那台与众不同的 arm64 机器，当时正忙着提供服务。上面两个故事都出自这同一个打补丁日。一次性重启所有机器，就是我发现哪些节点一直在靠运气运行的方式。

## 让内核和驱动一起走 {#holding-the-kernel-and-the-driver-together}

这一页上的两个故事，a1 丢失的模块和 a2 偶发的 NVML 不匹配，根源相同：内核和 NVIDIA 驱动在不同的时间变了。2026 年 12 月它又发生了一次，这回是 a3。某天早上 Ubuntu 的无人值守升级装了更新的 NVIDIA 用户态（580.196），而旧的 580.178 内核模块还加载着，于是 a3 的 GPU 以 "Driver/library version mismatch" 拒绝新任务，直到重启。

所以 GPU 节点（a1、a2、a3、blade、spark）现在都跑了 [`scripts/node-gpu-update-hold.sh`](https://github.com/briancaffey/home-lab/blob/main/scripts/node-gpu-update-hold.sh)。它加了一个 apt drop-in，把内核和 NVIDIA 包排除在无人值守升级之外。其他东西，比如 OpenSSL 和 sudo，照旧自动更新。内核是*刻意*和驱动一起被扣下的：在使用预编译模块的节点上，单独让内核往前走，正是 a1 启动进没有 `nvidia.ko` 的内核的原因。现在这两者一起、手动、一台一台地更新：drain、`apt full-upgrade`、确认新内核有对应模块、重启、`nvidia-smi`、uncordon。每日健康报告会持续列出被扣下的更新和"需要重启"，所以它们不会被忘掉。

同一天，[`scripts/node-ssh-keyonly.sh`](https://github.com/briancaffey/home-lab/blob/main/scripts/node-ssh-keyonly.sh) 让每个节点的 SSH 都只认密钥。Ubuntu 的 sshd 在没有明确设置时是允许密码登录的，所以我现在明确地设置它，而不是想当然。Mac 是管理中枢，节点之间的 SSH 我刻意没有配置：一个被攻破的节点不应该顺手握着通往其他节点的钥匙。

## 大扫除

同一周我删掉了没人在用的东西。a2 上一个旧的 Cloudflare 隧道（`cloudflared`）没了，所以实验室里现在没有任何东西能从公网访问；[远程访问](/foundations/networking#remote-access-without-opening-ports)只走 Tailscale。local-studio，一个我移植到 Kubernetes 上的实验，被整个删掉了。各节点上还腾出了大约 730 GB 可以随时重建的磁盘空间：Docker 镜像、Python venv 卷和各种缓存。这还不算 spark 上那约 420 GB 退役的模型。

## 大多走 WiFi，以及第一根网线的教训 {#mostly-wifi-and-the-first-cable-lesson}

这个实验室的大部分时间里，没有一台机器插着网线，存储复制、CI 镜像推送和多 GB 的模型下载全部通过消费级 WiFi 运行。2026 年 11 月，a1 和 t430 插上了网线：eero 接一台 Netgear 路由器，Netgear 再接一台 TP-Link 交换机，两个节点挂在它后面的 192.168.4.x 上。a2、a3、x1、spark 和 blade 仍走 WiFi，接下来给 a3 拉网线是[愿望清单](/hardware/the-rest-of-the-fleet)上价值最高的升级。

:::warning[🔥 War story]
网线带来了一种 WiFi 从来没有的故障：中间多了一个盒子。2026-12-01 前后，那台 Netgear 卡死了。a1 和 t430 本身都好好的，但谁也连不上，就这样断了大约四天半，直到 2026-12-05 我给 Netgear 断电重启才恢复（只重启交换机没用）。`NodeDown` 告警按时触发了。我没注意到，因为 a2 双系统、spark 经常关机，`NodeDown` 几乎每天都会为它们之一响一次，我早就学会了无视它。一个平时总是噪音的告警，会把它真正有用的那一次藏起来。修复在告警里，而不在网络里：`NodeDown` 现在只为应当一直在线的节点立即通知，经常离线的节点则在一天之后收到一个更温和的告警。细节见[告警页面](/observability/alerting#always-on-nodes-and-expected-offline-ones)。
:::
