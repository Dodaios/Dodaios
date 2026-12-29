<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Dodaios 标志">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">别再手动管理你的编程智能体。</h3>

<p align="center">
  <strong>Dodaios</strong> 是一款开源桌面应用（Windows、macOS、Linux），在你的编程智能体之上提供一位个人助手。<br>
  用文字或语音说出你的需求。助手会调取先前的项目决策，结合你的仓库撰写任务简报，使用你自己的套餐、API 密钥或本地模型并行调度 Claude Code、Codex、Cursor CLI 和 OpenCode，并将结果汇回同一个对话中。
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="最新发布版本"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Apache 2.0 许可证"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows、macOS 和 Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Discord 社区"></a>
</p>

<p align="center">
  <a href="#安装"><strong>安装</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">下载</a> · <a href="#为什么选择-dodaios">为什么选择 Dodaios</a> · <a href="#文档">文档</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">官网</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <strong>简体中文</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![Dodaios 桌面应用脚本演示：助手向独立分支上的 GPT-6.3 Astra 编程线程发送基于仓库的任务简报以检查十个运行器的速度模式，同时并行启动 Gemini 4 Neon 智能体实现行内引用回复，并将两项摘要汇回主对话。](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Dodaios 桌面应用脚本演示：同一个助手向两个并行的编程智能体（此处展示 GPT-6.3 Astra 与 Gemini 4 Neon）分派不同任务，打开实时编程线程查看生成的简报与测试运行，并将两项结果汇回主对话。</sub>
</p>

## 安装

仅限官方来源：github.com/Dodaios/Dodaios 与 dodaios.ai — Apache 2.0 协议、免费、无付费版、无代币。

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**直接安装包：** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[安装脚本源码](https://github.com/Dodaios/Dodaios/tree/main/install) · [手动安装](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [验证下载（`SHA256SUMS` 与 `gh attestation verify`）](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [无界面 Linux 服务器](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

从系统应用菜单打开 Dodaios，或在终端中启动桌面应用：

```sh
dodaios
```

支持 64 位 [Windows、macOS 或基于 glibc 的 Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md)。如果缺少 Python 3.11–3.14（以及 Windows 上的 MinGit），安装脚本会自动获取隔离的独立副本；macOS 桌面启动器需要 Xcode Command Line Tools。Windows 安装包尚未进行代码签名（见[代码签名政策](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)）。

## 为什么选择 Dodaios

同时打开五个编程智能体标签页，仍然会让你沦为全职项目经理：反复重述昨天的决策、手动编写提示词、频繁切换窗口，还要逐一确认每个工具是否真的测试了自己改过的代码。

Dodaios 位于你的所有编程工具之上，并将完整的 Agentic IDE 直接放在对话旁。

- **一位会记忆、会澄清、会分派的助手。** 用文字或语音描述改动。助手会从[对话记录](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md)中查找先前的项目决策，在需求存在歧义时提出有针对性的问题，撰写包含真实文件路径和测试命令的[基于仓库的任务简报](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md)，调度你的编程工具执行，并在同一对话中汇报结果。
- **同一窗口内的完整 Agentic IDE。** 点击任意委派任务即可查看实时[编程线程](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md)，最多并排对比四个线程、查看 diff、在终端网格中运行测试、在 Git worktree 中隔离修改，或在 [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md) 中审查 Pull Request。切换视图不会中断正在运行的工具。
- **多模型 Team Threads（团队线程）。** 在 [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) 中将一条提示词交给 2–8 个来自不同模型家族的编程智能体。应用层协调器会自动组织独立规划、互相评审、统一总方案、并行实现以及跨模型审查，直到每位评审者明确批准，全程无需在模型之间手动复制粘贴。
- **使用你自己的订阅、API 密钥或本地模型。** Dodaios 通过每款编程 CLI 的官方可执行文件驱动它，保留其原生的工具、技能、MCP 服务器和登录状态。支持在线程中途切换提供商并自动移交上下文（包含触发速率限制时的可选故障转移），也可搭配 [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) 本地运行，并清晰标注本地与云端模型。
- **真正的 Diff 核查，而不仅是“测试全部通过”。** 对于助手委派的运行，[编程运行验证](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md)会记录提交哈希、CLI 版本与完整 diff，扫描是否存在被削弱或删除的检查，并在合并前拉取该提交对应的 GitHub 检查状态。
- **语音、手机与远程机器协同。** 支持可选离线本地语音识别（NVIDIA Parakeet）的[语音听写](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md)；通过二维码将手机与[移动网页应用](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md)配对，随时随地审批命令并跟踪进度；还可通过 SSH 使用[会话移交](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md)把未提交的工作无缝转交到另一台机器。

## 兼容工具与模型

| 类别 | 开箱即用支持 |
| --- | --- |
| **编程 CLI（10 款）** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *（运行 Claude Code）*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **模型提供商（11 家）** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *（本地与云端）*, 本地 OpenAI 兼容服务器 |

同一个工作区还内置文档、演示文稿、表格和白板（[节点 / nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)）、浏览器自动化，以及基于实测的提示词与路由调优（[自学习](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)）。查看完整[功能导览](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md)。

## 快速开始

1. 从应用菜单**启动 Dodaios**，或在终端运行 `dodaios`。
2. 在[首次运行设置](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md)中**连接一个模型和一款编程 CLI**。你可以添加 API 密钥、登录已有的 CLI（如 `claude`、`codex` 等），或选择本地 Ollama 模型。
3. **打开一个受信任的仓库，交给它一个真实任务** — 或点击 **Try safe playground repo** 启动 **Dodaios Playground**，一键打开内置一个失败测试的离线示例仓库，无需连接你自己的代码即可无风险体验。若想在现有仓库上先以只读方式运行，可选择 **Plan** 模式，让助手追踪一个 bug 或审查某个开放分支而不修改任何文件。

## 须知

**你们转售 Token 或要求注册账号吗？**  
不会。Dodaios 采用 Apache 2.0 协议免费开源，没有 Dodaios 账号，也没有付费版。它直接运行各款编程 CLI 的官方可执行文件，使用你已有的套餐、API 密钥或本地模型。你对每家服务提供商的使用均遵循该提供商自身的条款。

**哪些内容留在本地，哪些会离开我的电脑？**  
聊天记录、记忆、文档/演示文稿/表格/白板（节点）、运行记录和设置均以文件形式保存在你的电脑上（见[本地数据与隐私](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)）。云端模型、远程语音转写和已连接的 CLI 只会收到完成各自请求部分所需的上下文。可选的 Google、Slack 和 Figma 登录会经过本项目维护的 OAuth 令牌服务。搭配已下载的 Ollama 模型和本地语音识别即可完全离线推理。

**是什么防止助手或编程 CLI 执行破坏性操作？**  
新的交互式对话默认处于[执行前询问（Ask before acting）](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md)模式（文件修改、Shell 命令以及资金、凭据、永久删除、首次对外联系等高风险操作均需等你批准），你自己新建的编程线程默认以安全审批或沙箱模式启动（不提供询问模式的 CLI 保留其自身策略），并支持一键切换至 **Auto** 或 **Bypass permissions**。语音、后台/Society 自动化以及 7.4.0 及更早版本的对话仍使用 **Bypass permissions** 模式，在该模式下几乎不会暂停（但付款、管理员操作、会清空文件或读取已保存密码的命令以及首次给新联系人发消息仍会询问）；由助手委派打开的编程线程同样以完全访问权限启动，直到你在线程中调低权限。被拦截的操作在任何模式下都会被拒绝，每款编程 CLI 仍保留各自的[权限设置](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md)。

**目前还有哪些不够完善的地方？**  
Dodaios 目前处于活跃测试期。Windows 安装包尚未进行代码签名，因此首次启动时 SmartScreen 会弹出警告；macOS 和 Linux 上有记录的实机验证少于 Windows 11；长对话回溯依赖摘要，可能会遗漏较早的原话；目前只有由助手委派的运行会经过 diff 验证。

## 文档

| 我想要…… | 指南 |
| --- | --- |
| 连接订阅、密钥或 Ollama | [提供商与 API 密钥](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [本地模型](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| 运行并行或多模型编程线程 | [线程与工作区](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| 了解简报、回溯与验证 | [智能体简报](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [对话回溯](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [运行验证](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| 使用语音、手机或 SSH 移交 | [语音](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [移动伴侣](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [会话移交](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| 查看 CLI 命令、安全或排错 | [CLI 参考](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [故障排查](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [安全政策](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## 开发

要从源码运行测试套件，请先安装 Git、Python 3.11–3.14 和 [uv](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[贡献指南](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [报告问题](https://github.com/Dodaios/Dodaios/issues/new/choose) · [讨论区](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## 贡献者

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## 许可证

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · 原名 *Personal Jarvis*（[更名说明](https://dodaios.ai/renamed/)）。
