<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="64" height="64" alt="">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<p align="center">
  <strong>One desktop chat for AI coding agents like Codex and Claude Code.</strong><br>
  Switching terminals means repeating instructions and piecing together results.
  Describe a change by voice or text. Dodaios can look up project decisions, assign each tool a task and report back in the same chat.
</p>

![Codex checks speed settings. Antigravity adds a reply arrow. Both report back to Dodaios, where the developer quotes an answer.](https://raw.githubusercontent.com/Dodaios/Dodaios/00027e89c1869d9742b20f99eb9c1856baea3dfa/assets/demo/readme/hero.webp)

In the scripted demo, Codex checks for extra charges while Antigravity adds quoted replies.

## Example

We told Dodaios that only the current owner can release a job in [Relay](https://github.com/Dodaios/Dodaios/blob/d9f96de0b4e869f0317b3676f16124cafa33518d/docs/branch-review/README.md), our test project.

> Can we ship the retry change in Relay?

Dodaios checked that rule with Codex. Five tests passed, but Codex found that a previous owner could still release the job. We added a failing test and requested a fix. Codex updated `jobs.py` and [all six tests passed](https://github.com/Dodaios/Dodaios/blob/d9f96de0b4e869f0317b3676f16124cafa33518d/docs/branch-review/output.txt).

## Beyond the terminal

- [Dictate a task](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md) once. Dodaios can pass earlier decisions to each agent.
- [Review changed lines](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) and test output in each agent’s conversation.
- [Pair your phone](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) to answer questions and approve actions on the go.

## Requirements

[64-bit Windows, macOS or glibc-based Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md), Python 3.11–3.14, Git and internet access for installation. macOS also needs Xcode Command Line Tools.

Dodaios is free. For OpenAI, Anthropic or Google Gemini, use a supported subscription or API key. Provider fees may apply.

[Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) can run a downloaded model offline without either. Tools and cloud fallbacks can still send data out.

<details>
<summary>Supported command-line tools (CLIs) and model providers</summary>

- [Coding CLIs](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) include Codex, Claude Code, Cursor CLI, OpenCode, Kimi Code, Grok Build, Antigravity, DeepSeek Harness and Devin. GLM Coding Plan uses Claude Code.
- [Model providers](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) include OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter and NVIDIA NIM. LiteLLM and local OpenAI-compatible servers also work.

</details>

**[Beta](https://github.com/Dodaios/Dodaios/blob/v7.3.1/pyproject.toml#L50)** · Dodaios can miss earlier decisions. [Checks](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) may finish after the agent replies.

## Install

[Inspect the scripts](https://github.com/Dodaios/Dodaios/tree/main/install) before running them or [install manually](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md).

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows · PowerShell**

```powershell
Invoke-RestMethod https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 |
  Invoke-Expression
```

## Quick start

1. Open Dodaios from the app menu or run this command in a terminal.

   ```sh
   dodaios
   ```

2. [Connect a model](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md) and open a trusted project. For a read-only trial with Codex, sign in and choose **Plan**.

3. Ask Dodaios, “Which file starts this app? Show me the command to run it.”

## Privacy and permissions

Dodaios [stores chats and logs locally](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md), but cloud services can receive prompts, history, code, tool output and microphone audio.

Switch from the default **Bypass permissions** to [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) to approve Dodaios edits and commands. [Separate CLI permissions and Codex auto-review](https://github.com/Dodaios/Dodaios/blob/main/dodaios/agent_chat/permissions.py)

## Documentation

[Voice](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [Conversation history](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [Task assignment](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [CLI reference](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [Headless Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md) · [Troubleshooting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [Security](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md)

<details>
<summary>Other languages</summary>

[简体中文](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md) · [Español](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md) · [हिन्दी](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md) · [العربية](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md) · [Français](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md) · [বাংলা](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md) · [Português (Brasil)](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md) · [Русский](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md) · [Bahasa Indonesia](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md) · [日本語](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md)

</details>

## Contributing

[Contributing guide](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [Issues](https://github.com/Dodaios/Dodaios/issues) · [Discussions](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc) · [Website](https://dodaios.ai/) · [Releases](https://github.com/Dodaios/Dodaios/releases/latest)

## Contributors

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## License

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE)
