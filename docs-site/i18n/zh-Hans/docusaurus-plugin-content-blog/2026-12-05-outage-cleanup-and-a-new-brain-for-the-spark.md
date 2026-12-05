---
title: "一次断网、一次大扫除，以及 Spark 的新大脑"
slug: outage-cleanup-and-a-new-brain-for-the-spark
authors: brian
tags: [ai, inference, alerting, incident, hardware, lessons]
description: "我的两个节点断网了四天半，而触发的那条告警是我早已学会无视的。修它变成了一整天的活：DGX Spark 上的新本地 LLM、一个从 38 分钟缩短到 77 秒的 TTS 重启、一个悄悄失灵的保险库桥接，以及大约 1.1 TB 我用不着的磁盘。"
draft: true
---

先说句老实话：我有两个本该常在线的节点断网了四天半，而我没发现。告警按时触发了。我无视了它，因为这条告警几乎每天都会为那些本来就该关着的机器响一次。修这件事，最后变成了一个漫长的周六，顺带修了一堆别的：Spark 的 LLM 槽位换了新模型，一个语音服务器的重启从 38 分钟变成 77 秒，一个谁也没通知就失灵的密钥桥接，还有一大堆删掉的磁盘。

<!-- truncate -->

## 我没看见的那次断网

a1 和 t430 是我目前仅有的两个有线节点。它们挂在一台 Netgear 路由器和一台 TP-Link 交换机后面，在 eero 下面自成一个 192.168.4.x 子网。12 月 1 日前后，那台 Netgear 卡死了。两个节点本身都好好的，只是什么都连不上。

`NodeDown` 在五分钟内为它们俩都触发了。可是 a2 双系统启动 Windows 打游戏，blade（那台游戏本）也一样，spark 又经常关机，所以 `NodeDown` 几乎每天都会为其中一台响一次。我早就不看它了。规则是好的，是我把自己训练成了无视它。

修复在告警规则里，而不在网络里。`NodeDown` 现在只为应当一直在线的节点通知：a1、a3、x1 和 t430。a2、spark 和 blade 则在 24 小时后收到一条更温和的 `ExpectedHostOfflineLong`。`TargetDown` 也不再把同一条坏消息说好几遍：一台主机挂了就是一条告警，而不是它上面每个 exporter 各一条。细节见[告警页面](/observability/alerting#always-on-nodes-and-expected-offline-ones)。

## Spark 的新大脑

DGX Spark 一次只在一个槽位里跑一个 LLM，Hermes、hn.fm 和我的 LiteLLM 网关都调用它。从今天起，那是 **FP8 版的 Qwen4-35B-A3B**：一个混合式混合专家模型，总共 35B 参数，每个 token 激活 3B，外加一张 20B 的 n-gram 嵌入表和一个用于推测解码的 MTP 头。它接受文字、图像和视频，我给它开了 256K 上下文。

让它启动起来试了三次，教训是关于统一内存的。vLLM 的 `gpu_memory_utilization` 决定引擎占内存的比例。权重大约 38 GiB，所以我第一次用的是 0.42，引擎拒绝启动。在普通 GPU 上，那张 20 GB 的 n-gram 表放在锁页的主机内存里，不算进这个预算。在 Spark 上，主机内存和 GPU 内存是同一块内存，所以它也算，读取 56 GB 检查点产生的页缓存也算。到 0.62 它还是拒绝，因为剩下的 KV 缓存连一个满长度请求都装不下。到 0.70，它有大约 11 GiB 的 KV 缓存，约合 70.4 万个 token。为了腾地方，我停放了 Spark 上的 FLUX 3 Klein NIM。FLUX 3 Klein 现在改由 a1 的 4090 提供服务，它的提示词扩写器则在 Qwen4 上跑 BFL 自己的配方，不额外占用显存。

我还从上一个模型 Inkling 2 Mini 身上学到了东西，它在这个槽位里待了三天。一张超过 vLLM 调度预算的图片不会干净地失败：它要么挂着，要么返回 400。所以 Qwen4 在入口处就把图片限制在 4 MP。在切换任何东西之前，我先跑了一套 17 个用例的测试，又跑了一轮压力测试：一张 12 MP 的图、纯噪声、一张全景图、一个请求塞 8 张图、6 个并发请求，以及藏在 15 万 token 里的一根针。没有一次重启。然后 LiteLLM、Hermes、hn.fm 和 club.lan 都切了过去。给客户端提个醒：reasoning effort 只接受 `low`、`high`、`xhigh` 或 `off`，没有 `medium`。

完整的故事在[推理舰队页面](/ai/inference-fleet)。

## 从 38 分钟到 77 秒

Magpie 是 NVIDIA 的 TTS NIM，以前每次启动都要从零编译 TensorRT 引擎。在冷节点上最多要 38 分钟，这意味着任何一次重启之后，hn.fm 的电台都要失声半小时。现在 Magpie 固定在 blade 上，一个初始化容器只编译一次引擎，把它们打成 tar 包存在 blade 的磁盘上，并用 NIM 版本、profile 和 GPU 打上标记。此后每次启动只需解包。现在重启只要 77 秒；真有东西变了需要重新编译时，在 5090 上约 4 分钟。Studio Voice 也固定到了 blade，这样 a2 的 4090 就留给视频和 3D。

## 活着却锁着的桥接

一次重新调度之后，把 External Secrets 连到 Vaultwarden 的那个 Pod 起来时已登录，却是锁着的。它的启动脚本执行的是 `export BW_SESSION="$(bw unlock …)"`，而即使里面的命令失败，`export` 本身也会成功，所以解锁失败是看不见的。每次密钥刷新都拿到 400，四个 Argo CD 应用变成了 Degraded。现在解锁失败会让 Pod 崩溃、被重启，一个每五分钟的循环也会在保险库重新锁上时把它解开。这是这个桥接第二次悄悄失灵，所以 [Vaultwarden 页面](/platform/vaultwarden)现在有两个战争故事了。

## 早该存在的主机配置

- **内核和 NVIDIA 驱动一起走。** 无人值守升级在 a3 上装了更新的 NVIDIA 用户态，而旧的内核模块还加载着，GPU 拒绝干活，直到重启。`scripts/node-gpu-update-hold.sh` 现在在每台 GPU 节点上把内核和 NVIDIA 包排除在无人值守升级之外。其他东西照旧自动更新。
- **SSH 只认密钥，而且这次我确认了。** 我原以为它本来就是。Ubuntu 的 sshd 在没被告知的情况下是接受密码的，所以 `scripts/node-ssh-keyonly.sh` 现在明确地设置了它。Mac 是唯一的管理中枢，节点之间不能互相 SSH。

## 大扫除

a2 上一个旧的 Cloudflare 隧道没了，所以实验室里现在没有任何东西能从公网访问。local-studio 没了。按服务划分的推理主机名（`trellis.lan`、`nano.lan` 等十几个）也没了：现在每个模型都只从 club.lan 上的 Inference Club 进。Spark 上退役的几代模型也没了（Ripple-65B、Nemotron 3 Nano、Nemotron Omni、Bolt、Qwen-Image 2.1 和 Qwen3.6-27B），大约 420 GB。其他节点上的 Docker 镜像、venv 卷和缓存，加起来又是大约 730 GB。

## 我带走的东西

我会记住的是那次断网。没有什么东西以监控看不见的方式坏掉。监控看见了，也说了，而我早已决定不听。如果一条告警总为正常的事情响，该改的是告警，而不是让自己习惯它。
