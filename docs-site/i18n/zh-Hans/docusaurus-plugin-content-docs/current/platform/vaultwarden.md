---
title: "Vaultwarden：唯一的密钥仓库"
tags: [platform, security, secrets]
service: vaultwarden
repo_path: clusters/home/vaultwarden
description: 自托管密码保险库——实验室里每一个人、每一个代理、每一个工作负载的凭据都从这里领取。
---

# Vaultwarden：唯一的密钥仓库

**它是什么。** Vaultwarden 是一个轻量的自托管服务器，讲 Bitwarden 协议——所以所有官方 Bitwarden 应用、浏览器扩展和 CLI 都能直接对接它，而数据存在我自己的硬件上。在这个实验室里，它运行在 a3 节点，服务地址是 `https://vault.lan`。

**为什么我推荐它。** 家庭实验室生产凭据的速度快得吓人：管理员密码、API token、机器人账号、bot token、加密密钥。没有一个统一的存放处，它们就会散落在 shell 历史、便利贴和你迟早会弄丢的 gitignore 文件里。Vaultwarden 给了我的实验室一个统一的密钥叙事——而意外的红利是，它让这个实验室**可以被 AI 代理操作**：一个有保险库访问权的代理，可以在任务需要的那一刻取到任何凭据，而不用停下来问我。

**看看它长什么样。**

{/* screenshot: platform/vaultwarden-vault.png — the web vault, Automation collection visible, values redacted */}

**每天有什么流经它：**

- 我自己的各种登录，走手机和笔记本上的普通 Bitwarden 应用
- 代理的每一次取凭据：`scripts/vault-secret.sh <item>` 在内存中取值并直接管道给需要它的命令——从来不落盘
- 每一个 Kubernetes Secret：它们全部由保险库中的值*带外*创建，而且每份清单的头部注释都写明了自己的重建配方——就算集群全没了，也能靠保险库把每个 Secret 重新铸造出来
- Hermes 代理在 Pod 内的 `vault-secret` 之手——没错，家里*另一个* AI 也有保险库访问权

**它是这样接线的：**

```mermaid
flowchart LR
    V[("Vaultwarden<br/>vault.lan · a3")]
    V --> H["人类<br/>Bitwarden 应用"]
    V --> C["Claude<br/>vault-secret.sh + Keychain 引导"]
    V --> HM["Hermes 代理<br/>Pod 内 bw CLI"]
    C --> K["Kubernetes Secrets<br/>带外创建，<br/>配方写在清单头部"]
```

**密钥进集群，不经人手：** 上面那套带外配方是起点；如今大多数工作负载的密钥是通过 **External Secrets** 送达的，它经由一个很小的集群内桥接来读取 Vaultwarden——一个以同一个机器人账号登录、跑着 `bw serve` 的 Pod。往保险库里加一个条目，提交一个写明条目名的 `ExternalSecret`，Kubernetes Secret 就会自己出现。桥接在 [`clusters/home/external-secrets/`](https://github.com/briancaffey/home-lab/tree/main/clusters/home/external-secrets)。

:::warning[🔥 War story]
从桥接存在的第一天起，一个*新*的 Vaultwarden 条目在有人重启桥接 Pod 之前，从来不会出现在集群里。`bw serve` 把保险库缓存在内存里，所以桥接跑着一个小循环，每五分钟敲一次自己的 `/sync` 端点——而这个循环调用的是 `node`，镜像的 PATH 上根本没有它。它每五分钟悄悄失败一次，永远如此；readiness 探针全程是绿的，因为提供一份*过期的*保险库仍然算在提供服务。我是在一个晚上立起[七个可观测性后端](../observability/otel-backends.md)时才注意到的——每一个都有自己的新条目，每一个都莫名其妙地缺席。现在循环用的是镜像里确实有的 `wget`。教训便宜，找到却贵：一个吞掉自己错误的后台循环，和一个正常工作的循环看起来一模一样。
:::

:::warning[🔥 War story]
2026 年 12 月，桥接又一次悄无声息地坏了，这回换了个方式。一次重新调度之后，Pod 起来时已登录，但处于**锁定**状态。启动脚本写的是 `export BW_SESSION="$(bw unlock …)"`，而在 shell 里，即使里面的命令失败了，`export` 本身也会成功，所以 `set -e` 根本没看到解锁失败。`bw serve` 照样启动了，对每个请求都回答"已锁定"。每次 ExternalSecret 刷新都拿到 400，Secret 都过期了，四个 Argo CD 应用变成了 Degraded。而 Pod 全程看起来都很健康。现在脚本会自己检查会话：如果解锁什么也没返回，Pod 就退出，由 Kubernetes 重启，而不是对外提供一个锁着的保险库。每五分钟的同步循环也会检查 `/status`，如果保险库重新锁上了，就再解锁一次，密码通过临时文件传递，永远不会出现在日志里。和第一次是同一个教训，只是换了个方向：一个活着却干不了活的进程应该崩溃，而不是礼貌地等着。改动在 [`bridge.yaml`](https://github.com/briancaffey/home-lab/blob/main/clusters/home/external-secrets/bridge.yaml) 里。
:::

**我真正踩过的坑：** 如何安全地给一个*代理*授权。答案是一个只限定到单个集合的专用机器人账号、放在 macOS Keychain 里的引导凭据，外加严格的条目命名规则——完整的故事（包括那个曾让所有以 `forgejo…` 开头的条目集体罢工的子串匹配陷阱）写在[信任织物](../tissue/trust-fabric.md)里。

**坦白地说清风险：** 整个保险库就是一个 **760 KB 的 SQLite 文件**。它是集群里最珍贵的 760 KB——丢了它，其他所有恢复流程都会跟着一起死。这就是为什么它是每晚[备份系统](./backups.md)的第一号目标，也是唯一真正演练过恢复的对象：解密、`integrity_check: ok`、每条凭据都可读。
