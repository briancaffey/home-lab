---
title: 推理服务舰队
description: 十几个 AI 模型服务器共享三块 RTX 4090、一台 RTX 5090 笔记本和一台奇特的 ARM 机器（外加几个跑在旧笔记本 CPU 上的）——以及为什么任何时刻都有一半在沉睡。
tags: [ai, inference, vllm, gpu]
repo_path: services/
---

# 推理服务舰队

**这是什么：** 一个叫 `inference-club` 的命名空间，AI 模型们以 Kubernetes 服务的身份住在这里——多模态 LLM、语音转文字、文字转语音、图像生成、视频生成、图生 3D、语音增强、网页抓取，还有一排停放着的实验品。每个服务都是一个包着模型服务器的容器（大多数是 [vLLM](https://github.com/vllm-project/vllm)，也有一些是 NVIDIA NIM 或自定义服务器）。它们都在同一扇前门后面：**club.lan 上的 Inference Club**，凭一个 club token，就有一个 UI 和一套 OpenAI 风格的 API（`/v1/chat/completions`、`/v1/images/generations`、`/v1/audio/speech`、`/v1/catalog`……）。按模型 id 选服务。以前每个服务还各有一个 `https://<name>.lan` 主机名，我在 2026-12-05 把它们撤掉了：现在 Inference Club 就是推理的唯一入口。集群内的调用方用 Service DNS（`<svc>.inference-club.svc.cluster.local`），litellm.lan 上的 [LiteLLM](./litellm.md) 继续作为集群内的 LLM 网关和管理界面。

**我为什么要跑它：** 因为"调用 API"和"拥有 API"是两种不同的爱好。在家里跑模型意味着实验不用按 token 付费、没有速率限制、数据不出家门——还逼着你真正搞懂 GPU、VRAM 和调度。这支舰队就是这个集群存在的*理由*；这个网站上的其他一切都只是配角。

{/* screenshot: ai/inference-fleet-club-catalog.png — the model catalog at club.lan, one card per service */}

## 阵容名单

```mermaid
flowchart LR
    subgraph spark["spark · GB10，128 GB 统一内存"]
        llm["spark-llm 槽位<br/>Mistral 5 Nano"]
        asr["nemotron-asr<br/>语音→文字"]
        ace["acestep<br/>音乐"]
    end
    subgraph a1["a1 · RTX 4090"]
        klein["flux3-klein-4090<br/>图像 + 编辑，fp8"]
    end
    subgraph blade["blade · RTX 5090 Laptop"]
        magpie["magpie-tts<br/>文字→语音"]
        sv["studio-voice<br/>音频修复"]
    end
    subgraph a3["a3 · RTX 4090"]
        dia["dia<br/>声音克隆"]
    end
    subgraph a2["a2 · RTX 4090，按需启动"]
        trellis["trellis2<br/>图→3D 网格"]
        ltx["LTX-2.5<br/>视频（宿主机）"]
    end
    subgraph cpu["纯 CPU"]
        nano["nano-edge-tts<br/>（t430）"]
        piper["piper<br/>（x1）"]
    end
    subgraph parked["替补席（replicas: 0）"]
        kspark["flux3-klein bf16<br/>+ NIM（spark）"]
        qwen["qwen-image<br/>（权重已删除）"]
        ltx2["ltx2<br/>视频"]
    end
    fc["firecrawl<br/>URL→markdown"]
```

## 日常主力

下面代码格式的名字都是 club.lan 上的模型 id。

- **聊天、推理、视觉与智能体任务**来自 spark 的 LLM 槽位，几乎总是经由 [LiteLLM](./litellm.md)，而不是直接调用。从 2026-12-25 起，这个槽位跑的是 `mistral-5-nano`，它同时也是 [Hermes](./hermes.md) 的本地大脑，[hn.fm](../media/hnfm.md) 写稿、筛选和看图也都用它
- **转录**用 `nvidia/nemotron-3.5-asr-streaming-0.6b`——音频进、文字出，跑在 spark 的统一内存上
- **配音**来自 `magpie-tts-multilingual`——NVIDIA 的 Magpie TTS，各种项目背后的声音，它[住在 blade 上](#voices-live-on-blade)；从 2026 年 11 月起还有 `nano-edge-tts`：[nano-edge-tts](./nano-edge-tts.md)，一个只支持英语、完全不需要 GPU 的 Kokoro 变体。它跑在 t430 这台 2012 年的 ThinkPad 上，速度约为实时的 7 倍，启动后大约 20 秒就绪
- **抓取**用 `firecrawl`——URL 进、干净的 markdown 出，喂给各路智能体
- **图像与编辑**来自 [FLUX 3 Image Klein](./flux3-klein.md)：文生图、基于最多十张参考图的编辑、边界框布局。从 2026 年 12 月起，由 a1 那块 4090 上的 fp8 版本提供服务。spark 上的 bf16 版和 NVIDIA NIM 版都已停放，好给 LLM 腾地方。提示词扩写器[在同一个 LLM 上跑 BFL 的配方](./flux3-klein.md#the-upsampler-on-the-local-llm)，不额外占用显存
- **带字的图**来自 [Qwen-Image 2.1](./qwen-image.md)，从 11 月起停放。它的权重在 12 月已从 spark 上删除，所以现在要把它请回来，除了腾出内存，还得重新下载
- **3D 网格**来自 `trellis-2`——[TRELLIS.2](./trellis2.md)：一张图进，大约一分钟后一个带贴图的 GLB 出。它在 2026 年 11 月从 spark 搬到了 a2 的 4090 上，独占那块卡，和跑在宿主机上的 LTX-2.5 视频服务器轮流使用。两者都按需启动，从 12 月起那块卡上不再调度别的东西
- **唤醒某个服务**当项目需要时：一句 `kubectl scale`，模型就醒了

## 声音住在 blade 上 {#voices-live-on-blade}

NVIDIA 的语音 NIM，Magpie TTS 和 Studio Voice，搬过好几次家：先是 a1，然后是 blade，再然后在 a2 和 blade 之间漂移。从 2026 年 12 月起，两者都固定在 [blade](/hardware/nodes#blade--the-gaming-laptop) 这台 RTX 5090 游戏本上。Magpie 独占这块卡（24 GB 里用约 14 GiB），Studio Voice 不声明 GPU、与它共享。把它们固定在那里，a2 的 4090 就能留给 LTX-2.5 视频服务器和 TRELLIS.2。代价是只要 blade 进了 Windows，GPU 语音就离线，hn.fm 的电台也会失声，直到它回来。这一点我接受。

固定节点之后，一个老毛病就值得修了。Magpie 是一个 Riva NIM，每次启动都要从零编译 TensorRT 引擎：热节点上约 17 分钟，冷启动最多约 38 分钟。任何一次重启都意味着半小时没有声音。现在有一个 `build-engines` 初始化容器，用设置了 `NIM_EXPORT_PATH` 的方式把 NIM 跑一次。在这种模式下，NIM 编译好引擎，把完成的 Triton 模型仓库打成 tar 包放到 blade 上的 `/opt/nim/magpie-engines`，然后退出。初始化容器再写一个 `.complete` 标记，记下 NIM 版本、模型 profile 和 GPU 名称。此后每次启动，主容器都带着 `NIM_DISABLE_MODEL_DOWNLOAD=true` 运行，没有任何东西需要编译，只解开 tar 包、启动 Riva。重启从大约 38 分钟变成了 **77 秒**，一次性的编译在 5090 上约 4 分钟。新镜像、不同的 profile 或不同的 GPU 都会改变标记，触发恰好一次重新编译。被中断的编译永远不会写标记，所以会干净地从头再来。manifest 和它的头部注释在 [`services/magpie-tts/magpie-tts.yaml`](https://github.com/briancaffey/home-lab/blob/main/services/magpie-tts/magpie-tts.yaml)。

## 这里的配置方式（有意思的部分）

**GPU 是刻意共享的，不是自动共享的。** 一个 Pod 要么独占整块 GPU（`nvidia.com/gpu: 1`——由调度器强制排他），要么加入"君子协定"（`NVIDIA_VISIBLE_DEVICES=all` 且*不*声明 GPU 资源——几个 Pod 共享一块卡，而调度器对此一无所知）。这里没有 time-slicing 也没有 MPS；一个自制的 `vram-reporter` 在带外记账。一块 RTX 4090 有 24 GB VRAM，每个模型大概吃多少，我心里有数。

**有些模型会自己挑节点。** 舰队里大多数模型一块 4090 就装得下，哪里有 VRAM 就去哪里；但 Qwen-Image 那条 33 GB 的流水线逼出了一段值得单独一读的安置故事：在 a3 上的两次尝试（先是 CPU 卸载，再是 4-bit 编码器）各自牺牲了我想要的东西，而 spark 的 128 GB 统一内存是唯一诚实的答案。细节——包括那次悄无声息什么都没改的编辑——都在 [Qwen-Image 页](./qwen-image.md)上。它的继任者 [FLUX 3 Image Klein](./flux3-klein.md) 在 git 里有三个版本：spark 上的 bf16、spark 上的 NVIDIA NIM，以及 a1 那块 4090 上的 fp8。从 2026 年 12 月起只有 a1 的版本在跑，因为 spark 的内存给了 LLM。还有一个模型被某台节点直接拉黑：[TRELLIS.2](./trellis2.md) 在 a3 这个控制平面上的两次测试生成，两次都让它 panic 重启，所以它住在 a2，永远不上 a3。而在另一头，[nano-edge-tts](./nano-edge-tts.md) 是这里第一个不需要 GPU 的服务，所以它去了我手头最闲的那台机器，而不是去挤占某台 GPU 机器。

**spark 只有一个 LLM 槽位。** spark 只有一块 GB10，所以一个 vLLM Deployment——`spark-llm`——一次只服务一个模型。每个模型是 [`services/vllm/models/`](https://github.com/briancaffey/home-lab/tree/main/services/vllm/models) 下的一个小 overlay，而 [`services/vllm/active/`](https://github.com/briancaffey/home-lab/blob/main/services/vllm/active/kustomization.yaml) 指向当前加载的那一个。换模型就是改那一行然后 push。这个槽位一直很忙：2026 年 11 月从 Ripple-65B Preview 换成 NVIDIA 的 Nemotron 3.5 Lightning，2026-12-02 换成 Inkling 2 Mini 跑了几天，2026-12-05 换成 FP8 版 Qwen4-35B-A3B，2026-12-25 又换成了 **Mistral 5 Nano**，也就是现在在跑的这个。

Mistral 5 Nano 的全名是 NemoChonk Nano 95B-A7B Preview。它是一个混合专家（MoE）模型，总共 95B 参数，每个 token 激活 7B。它接受文字和图像，能推理，能调用工具，我给它开了 128K 上下文。专家部分保持发布时的 4 位，其余部分在加载时转换成 8 位。它需要打过补丁的 vLLM 才能在 spark 的驱动上运行，所以有一个自己的镜像，存放在 Harbor 里（[原因](../spark/models.mdx#mistral-5-nano)）。我选它，是因为同样的智能体任务它[只用了大约一半时间](../spark/benchmarks.mdx#my-own-agent-trial)。在 club.lan 上它叫 `mistral-5-nano`，也以全名 `mistralai/nemochonk-nano-95b-a7b-preview` 列出。overlay 在 [`services/vllm/models/mistral-5-nano/`](https://github.com/briancaffey/home-lab/tree/main/services/vllm/models/mistral-5-nano)。

**在它之前：Qwen4。** 它的权重还在 spark 上，所以要换回去不用重新下载。Qwen4-35B-A3B 是一个混合式混合专家（MoE）模型：总共 35B 参数，每个 token 激活 3B，外加一张 20B 的 n-gram 嵌入表，以及一个多 token 预测（MTP）头，vLLM 用它做推测解码。它接受文字、图像和视频输入。它当时跑在厂商的 `vllm/vllm-openai:qwen4` 镜像上，用的是 vLLM 的 DGX Spark 配方：官方 FP8 检查点、fp8 KV 缓存，以及 Qwen 自己的推理和工具调用解析器。我当时开了 128K 上下文（当天从 256K 降下来，好把内存还给机器）；它 40 层里只有 10 层是全注意力，所以每个 token 的 KV 缓存很小。一个 API 上的小怪癖：reasoning effort 只接受 `low`、`high`、`xhigh` 和 `off`。没有 `medium`，所以默认用它的客户端得换个设置。overlay 在 [`services/vllm/models/qwen4-35b-a3b-fp8/`](https://github.com/briancaffey/home-lab/tree/main/services/vllm/models/qwen4-35b-a3b-fp8)，头部注释里有内存的算账过程。

Inkling 的 overlay 已经删掉了。比它更早的 overlay 还在 git 里，但它们的权重已从 spark 上删除（见[节点页面](/hardware/nodes)）。

:::warning[🔥 War story]
**在统一内存上，什么都算进 GPU 预算。** vLLM 的 `gpu_memory_utilization` 是引擎可以使用的内存比例。Qwen4 的 FP8 权重大约 38 GiB，机器有 128 GB，所以我第一次启动用的是 0.42。引擎拒绝启动，KV 缓存还差大约 24 GiB。那张 20 GB 的 n-gram 表放在锁页的*主机*内存里，在独立显卡上它本该在预算之外。可在 GB10 上，主机内存和 GPU 内存是同一块内存，所以它也算进去了。到了 0.62，它还是拒绝启动：留给 KV 缓存的只有 1.5 GiB，连一个满长度请求都装不下。读取 56 GB 检查点产生的页缓存在统一内存上同样算数，这也是为什么配方自己的 DGX Spark 说明用的是 0.75。到了 **0.70**，引擎有大约 11 GiB 的 KV 缓存，约合 70.4 万个 token，也就是大约 2.7 个满长度的 256K 请求。但这样 spark 只剩 2 GB 空闲内存，所以当天晚上我改成了 0.65 和 128K 上限，仍能容纳将近两个满长度请求。为了腾地方，我把 spark 上的 FLUX 3 Klein NIM 停放了。这个教训和 11 月 [Klein 的 4K 渲染](./flux3-klein.md)教我的是同一个，只是换了个方向：在这台机器上，"模型需要多少 GPU 内存"其实就是"模型需要多少台机器"。
:::

这些模型到底有多快、我接下来想试什么、SGLang 又放在哪里，都写在 [Spark 实验室](/spark)里。

**换模型之前要先测大图。** Inkling 2 Mini 教会我，一张超过 vLLM 调度器和编码器预算的图片不会干净地失败。它要么一直挂着排不上调度，要么返回 400。Qwen4 的处理器能接受最大约 16.7 MP 的图片，所以我当时用 `--mm-processor-kwargs` 把它限制在 4 MP（约 4096 个 token）。有了这个上限，批处理和编码器预算总能装下最大的那张图，每个请求最多 8 张图加一段视频。在把调用方切到 Qwen4 之前，我跑了一套 17 个用例的测试（17/17 通过），然后又跑了一轮并行压力测试：一张 12 MP 的图、纯噪声、一张全景图、一个请求里塞 8 张图、6 个并发请求，以及藏在 15 万 token 上下文里的一根针。Pod 一次都没重启。Mistral 的 overlay 没有这个上限，所以下文提到的换模型前测试里包含一张 12 MP 的图、一张宽幅全景图，以及一个请求里塞 8 张图。

:::warning[🔥 War story]
**spark 的 WiFi 下不完大文件。** spark 仍然走 WiFi，几个 GB 的拉取经常被截断。11 月那次换模型时，一个 4.7 GB 的镜像层就在中途被截断，只好重试。所以我不让 Pod 在启动时去下载任何东西。权重、草稿模型和 vLLM 镜像都在 overlay 生效*之前*就预先放到 spark 上，Pod 从这些本地副本离线启动。这和 a1 那块不稳定的 USB WiFi 是同一个教训：在无线节点上，就当网络一定会断，提前把文件放好。
:::

**"停放"是一等公民的生活方式。** 我没法同时跑所有东西——光是视频生成就能吃掉一整块卡——所以服务频繁地缩到零再扩回来。这塑造了两个实实在在的架构决策：

- **GitOps 在这里不管副本数。** `services/*` 的 Argo CD Application 都带一条针对 `/spec/replicas` 的 `ignoreDifferences` 规则——git 拥有一个服务*是什么*，但*它醒不醒着*属于我和 Hermes，任何同步都不会重置一次扩缩容决定。
- **告警里"停放不等于宕机"。** 舰队的存在性告警被禁用了；只有*行为*告警（KV-cache 压力、请求积压、首 token 变慢）才可能触发——而这些都是从实时指标算出来的，所以一个停放中的服务就是安安静静的。参见[告警](../observability/alerting.md)。

manifest 都在 [`services/`](https://github.com/briancaffey/home-lab/tree/main/services) 里——每个模型服务器一个目录，纯 YAML，每个都是一个 Argo Application。

## 换模型，而不用逐个改应用 {#swapping-the-model-without-touching-every-app}

换模型本身只是一行。真正的活在应用那边：每个应用都写着模型的名字，也都带着为上一个模型养成的习惯。换成 Mistral 这次，两个问题我都碰上了。

**习惯。** 我的大多数应用在做小活时会关掉思考，比如给聊天起标题、给故事打分。它们用的是 `chat_template_kwargs`，Qwen 认得这个字段。Mistral 没有关闭思考的开关，它的分词器见到这个字段就返回 400。我不想给每个应用打补丁，所以在模型前面放了一个小文件：[`compat.py`](https://github.com/briancaffey/home-lab/blob/main/services/vllm/models/mistral-5-nano/compat.py)，用 `vllm serve --middleware` 加载。

- **关闭思考：** 它替助手的回复开个头，放进一个已经闭合的思考块，于是模型直接给出答案。这样生成一个聊天标题大约 0.8 秒，允许它思考时大约 8.6 秒。两次测试的负载并不完全相同，所以差距的大小只能当个大概。
- **聊天中途的系统消息：** 这个模型只允许系统消息出现在开头，所以它们会变成标注为备注的用户消息。
- **Responses API**（Firecrawl 在用）：把文本片段拼成这个分词器能接受的纯文本。在这里思考没法跳过，只能设为 low。

对第一件事来说，vLLM 的 `thinking_token_budget` 看起来才是正经工具。但这个构建接受了它，然后忽略了它。

**名字。** LiteLLM（它自己的路由和 `nemotron-omni` 别名）、Hermes 及其各个 profile、Open WebUI、hn.fm、Firecrawl 和 FLUX 提示词扩写器都得改。Inference Club 不用改，因为它从 `spark-llm` Service 的注解里读取名字。我把整张清单写成了一个 Claude Code 技能 [`llm-swap`](https://github.com/briancaffey/home-lab/blob/main/.claude/skills/llm-swap/SKILL.md)，附带一个脚本，会实时读取每一处，并打印出还写着别的名字的地方。另一个脚本 [`llm-callers.py`](https://github.com/briancaffey/home-lab/blob/main/scripts/llm-callers.py) 会把每个应用真正发送的请求发给新模型，这样我能赶在应用之前发现那些 400。

:::warning[🔥 War story]
**被遗忘的 profile 会安静地失败。** 集群里 Hermes 的 `hnfm` profile 还写着一个两次换模型之前就被我删掉的模型。它的每次调用都以 400 失败，直到我在 2026-12-25 修好它。
:::
