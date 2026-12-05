---
title: "Clusterscape 2.0：看着一次提交变成一个 Pod"
slug: clusterscape-2-watching-a-commit-become-a-pod
authors: brian
tags: [3d, visualization, gitops, kubernetes, lessons]
description: "我围绕一个想法重做了 clusterscape，我的 3D 集群探索器：把东西从哪里来画出来。它现在除了 Kubernetes，还读取 Forgejo、Harbor 和 Argo CD，在节点前面放了一个 GitOps 街区，并把一次真实的变更从提交到运行中的 Pod 做成导览重放出来。"
draft: true
---

先说句老实话：clusterscape 的第一版是个不错的立体模型。你能看到哪些 Pod 在哪台机器上，也就仅此而已。它没有展示任何东西是怎么到那儿的。2.0 版是我的一次尝试：做一个在我在乎的每个方面都好十倍的可视化。它更清晰，尺寸有含义，数据来源一目了然，还能把一次真实的部署从我笔记本上的一次提交一路重放到某个节点上的 Pod。它目前在本地跑，还没部署，待办清单也还很长。但核心想法已经成立了。

{/* truncate */}

{/* screenshot: blog/clusterscape-2/hero.png — iso view of the whole archipelago with the GitOps district in front, night lighting */}

## 我提的要求

动代码之前我先把目标写了下来，因为"让它更好"最后往往只会变成更多粒子特效。清单如下：

- **清晰、有点写实、科幻霓虹风。** 真实的金属和玻璃，像一个场景那样打光，而不是调试视图。
- **每个服务长得像它自己。** 镜像仓库应该像个港口，而不是又一块发光的水晶。
- **能跟着看的数据流**，但不能让场景变成一团管道意大利面。
- **一目了然的数据来源。** 某个东西又大又亮，我应该说得出是哪个 API 让它这样的。
- **有含义的尺寸。**
- 悬停和点击用的 **HUD**、**导览**，以及第一人称、第三人称和等距视角。
- 以后：**带旁白的视频**，每个故事一部（Inference Club、Hermes 智能体、OpenShell 策略）。

## 不止 Kubernetes

Clusterscape 1.0 只读取 Kubernetes。它能告诉你 Pod 在哪，但不能告诉你它们为什么在那。在这个集群上，"为什么"永远是同一条链：我推送一次提交，Forgejo Actions 构建镜像，Harbor 存储它，CI 在 home-lab 里更新标签，Argo CD 同步。这些都不在 Kubernetes API 里。

所以在集群快照旁边多了一个新的**系统采集器**。它读取：

- **Forgejo：** 仓库、最近 14 天的提交，以及 Actions 运行记录。
- **Harbor：** 项目、仓库和镜像大小，包括 docker.io 和 ghcr.io 的拉取缓存（pull-through cache）。
- **Argo CD：** 全部 60 个应用，带同步状态、健康状态和历史。

然后把它们缝合成**真实的发布记录**。它在 home-lab 里找到一条 "deploy: image abc123" 提交，查出 Harbor 里哪个镜像带这个标签、哪次 CI 运行构建了那个提交、那个提交来自哪个仓库。这是跨三个互不相识的 API 做的一次 join，它们唯一共享的键就是 git SHA。

公开站点是静态构建，而我大多数 Forgejo 仓库是私有的。采集器会抹掉私有仓库的名称、描述和提交信息，但只在缝合*之后*才抹。如果先抹，join 就对不上了。私有仓库保留活动数字，其他一律去掉。最后一遍会去掉 tailnet 主机名、tailnet IP 和密钥，和集群快照的处理方式一样。采集器是 clusterscape 仓库里的 `scripts/systems.mjs`，短到值得读一遍。

## 外观

{/* screenshot: blog/clusterscape-2/island-closeup.png — close-up of one node platform: metal deck, neon trim, GPU reactor, RAM/disk tanks */}

视觉上的升级大部分来自光照和材质，而不是更多物体：

- **用 Lightformer 做环境光**，金属反射出来的像个摄影棚，而不是一片灰蒙蒙的天空。
- 节点是**带霓虹边条的物理金属平台**，加上四角的塔柱和底部辉光。
- **不抢戏的后期处理：** AgX 色调映射（明亮的霓虹不会像用 ACES 时那样过曝成白色）、N8AO 环境光遮蔽、只给该发光的东西加泛光，以及少量色差和颗粒。
- **带子网区域的霓虹地面网格**，让 192.168.4/5/6 的划分成为看得见的东西。

**尺寸现在来自真实数字。** GPU 反应堆的高度取决于 GPU 显存，所以 spark 的 GB10 凭 128 GB 统一内存高高耸立在那些 24 GB 显卡之上。内存和磁盘罐按容量缩放。看起来大的东西，就是真的大。

**布局不再重叠。** 控制平面（a3）在正中间。其他节点按子网分组排在一个环上，环的半径根据岛屿大小求解，所以无论我加多少节点，岛屿都不会重叠。1.0 里我是手工摆放的，加了 blade 和 t430 之后就乱套了。

## GitOps 街区

{/* screenshot: blog/clusterscape-2/gitops-district.png — the five stations in front of the archipelago, tethers back to a2 */}

节点前面新增了一排五个站点，部署链上的每个系统一个，各有各的造型：

- **MacBook：** 一台屏幕上自己在敲代码的笔记本。每次变更都从这里开始。
- **Forgejo：** 一小片天际线，每个仓库一座塔。塔高是最近 14 天的提交数，一眼就能看出我最近在忙哪些项目。
- **Actions runner：** 一个装配环，颜色取决于上一次运行的结果。
- **Harbor：** 一个集装箱港口。集装箱大小跟镜像大小走。docker.io 和 ghcr.io 的缓存是码头，还有一台龙门吊。
- **Argo CD：** 一座控制塔，每个应用是一颗珠子，按同步和健康状态着色，还有一道雷达波束在扫。

除了 MacBook，每个站点都有一根系绳连回实际运行它的 Pod 所在的节点。今天四根全都连到 a2，这和我从经验里早就知道的一件事吻合：a2 一旦重启进 Windows 打游戏，Forgejo、Harbor 和 Argo CD 就一起下线。现在场景里也看得出来了。

## 没有意大利面的数据流

一次发布被画成七段：**push、trigger、build、bump、detect、sync、pull。** 每段是一条抬高的弧线，上面跑着各自类型的数据包：提交光球、webhook 火花、集装箱、同步环。只有当前这次发布会播放动画，没事发生时弧线保持安静。这是我想从 1.0 保留下来的规则：默认安静，你要看时才给细节。

## 导览

{/* screenshot: blog/clusterscape-2/tour-step-3.png — GitOps tour, step 3 (build), camera on the runner ring with the caption panel open */}

导览跑在一个小小的数据驱动引擎上。一个导览就是一串步骤。每一步有镜头构图、要高亮的东西、要播放的流程段，以及一段从实时数据生成、而不是手写的说明文字。电影感的镜头在步骤之间移动，信标标出该看哪里，每一步都有深链接：`?tour=gitops&step=3&play=1` 会直接打开导览的构建那一步并播放。再加上 `&capture=1` 会隐藏界面元素，方便录视频。

第一个导览是 GitOps，它不用示例数据，而是重放采集器找到的最新一次发布。今天那是一次真实的 hn.fm 变更：13:16 的一次提交，runner 上的第 65 次运行耗时 **11 分 52 秒**，一个 **806 MB** 的镜像推送到 `apps/hnfm-hyperframes`，home-lab 的标签更新在推送后 15 秒到达。明天有新提交时，导览讲的就是明天的故事。

:::warning[🔥 War story]
缝合还不完美，导览也如实暴露了这一点。对今天这次 hn.fm 发布，前五段精确到秒都对得上。Argo CD 那一段匹配错了应用。它选中了 `home-apps-root`，也就是 app-of-apps，并报告了那个应用上一次同步的时间，那已经是好几天前了，所以最后的"从提交到上线"总时长是错的。Argo 的历史记录的是它同步的 home-lab 版本，而根应用和 hn.fm 应用跟踪的是同一个仓库。光靠 SHA 区分不了它们。修法是按这次标签更新改动的路径来匹配，已经在清单上了。我故意把它写在这里：当每一条箭头都来自真实数据时，错误的 join 也会一起现形。
:::

## 开发循环

让这样一天成为可能的，是一个快速的循环。`next dev` 在 Mac 上跑，带热重载，由一个小小的本地桥接供数据。桥接通过 `ssh a3 k3s kubectl` 从集群采集，因为 macOS 的本地网络隐私设置会挡住 Mac 自己的 kubectl 访问局域网，而 ssh 没问题。它通过 API 读取 Forgejo 和 Harbor，令牌在启动时从 Vaultwarden 取出，不落盘。视觉检查用一个无头 Chrome 脚本在固定机位截图，我对比改动前后的画面。每次改动都不需要重建镜像，容器构建只在我推送时才发生。

## 下一步

路线图搬进了 clusterscape 仓库的 Forgejo issue 里：七个里程碑，22 个 issue。

1. **World 2.0：** 上面讲的外观和布局。
2. **GitOps 系统层：** 采集器和街区。
3. **导览：** 不止 GitOps，还要更多导览。
4. **服务立体模型：** 走进一个应用，看看里面有什么（Harbor 的港口算是先尝一口）。
5. **视频流水线：** 用导览制作带旁白的视频。
6. **智能体与策略：** Hermes 做了什么，以及 OpenShell 策略允许它做什么。
7. **性能与实时：** 实例化渲染，以及集群内的实时桥接。

我已经用 HyperFrames 做了一个样片：片头卡、一段在录制模式下的 GitOps 导览录屏，再加片尾。很粗糙，但流水线从头到尾跑通了，这正是目的。

{/* screenshot: blog/clusterscape-2/video-frame.png — a frame from the HyperFrames sample video (intro card or tour mid-flight) */}

## 我的收获

最大的改进不是泛光，也不是金属质感，而是加上了那些能解释集群*为什么*长这样的数据源。Kubernetes 告诉你什么在运行。git、镜像仓库和 GitOps 控制器告诉你它是怎么到那儿的。用提交 SHA 把它们 join 起来，一张漂亮的图就变成了能讲真实故事的东西。它也会暴露故事里的漏洞，这一点我没想到会这么有用。
