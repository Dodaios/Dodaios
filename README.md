<!-- Living document. Change it only when the maintainer asks for an update. The steps
     are in docs/positioning.md, "Updating the README". The one exception is the
     contributors block: its workflow rewrites it. -->
<div align="center">
<a href="https://dodaios.ai">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg" />
    <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" alt="Dodaios" width="112" />
  </picture>
</a>

<h1>Dodaios</h1>

<p><b>Tell Dodaios what to build. Take over in the same terminal.</b></p>

</div>

Dodaios is a desktop assistant for working with coding agents. In its Agentic
IDE, you can name a terminal out loud and give the agent in it a task. Its brief
appears at the prompt. Click into that pane and type your next instruction
while the project and the conversation are still open.

<!-- Reserved for a verified recording of the spoken task and live terminal handoff. -->

## Try it in an empty folder

1. [Install Dodaios](#install), connect a model for the assistant and sign in
   to a supported coding CLI on the same computer. The [first-run guide](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md)
   walks through voice setup.
2. In **Agentic IDE**, open a new workspace in an empty folder. Choose the
   terminal grid, assign your coding agent to one pane and note its name.
3. Start a voice call. If the pane is **T1**, say “Tell T1 to write a Python
   script called `hello.py` that prints ‘Hello, Moon!’” Watch for the brief in T1.
4. Click inside T1 and type “Change the greeting to ‘Hello, Mars!’ and run
   it.” You can read the agent’s output where you gave it the first task.

If you ask the assistant to start a coding agent without specifying a
terminal, it can open a **coding thread**. Click the agent link in the
assistant’s reply to continue in that thread. For a live command prompt,
ask for a terminal explicitly. [Agentic IDE guide](https://github.com/Dodaios/Dodaios/blob/main/docs/product/extend-and-automate/agentic-ide.md)

## Install

Choose a [release download](https://github.com/Dodaios/Dodaios/releases/latest) for your computer.

| Windows | macOS | Linux |
| --- | --- | --- |
| [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) | [Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) | [x86_64 AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) |

For the browser interface on x86_64 Linux, download the AppImage above.
From its download folder, run the following and open
`http://127.0.0.1:47821` in your browser.

```bash
chmod +x Dodaios-Linux-x86_64.AppImage
./Dodaios-Linux-x86_64.AppImage --appimage-extract-and-run serve
```

For local voice on a desktop, use the managed installer. On macOS or Linux, run

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

On Windows, open PowerShell and run

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

The managed installer creates its own Python environment and adds the
`dodaios` launcher. Use `dodaios update` to check for and install a release.
For a server, the shell installer accepts `--headless`. The smaller Python
package is also available with `pipx install dodaios`.

[Installation guide](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) ·
[Platform support](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) ·
[Headless servers](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md) ·
[Code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)

<details>
<summary>Languages and community</summary>

<p>
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?label=release&amp;labelColor=0A0A0A&amp;color=FAFAFA" alt="Latest release" /></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-FAFAFA?labelColor=0A0A0A" alt="MIT" /></a>
  <a href="https://github.com/Dodaios/Dodaios/stargazers"><img src="https://img.shields.io/github/stars/Dodaios/Dodaios?labelColor=0A0A0A&amp;color=FAFAFA&amp;logo=github" alt="GitHub stars" /></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/discord-join-FAFAFA?labelColor=0A0A0A&amp;logo=discord&amp;logoColor=white" alt="Discord" /></a>
</p>

<p>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> ·
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a>
</p>

</details>

## Documentation

The project also studies how an assistant learns from its own work. The [research write-up](https://github.com/Dodaios/Dodaios/blob/8e34fea9367ef44d9cec735e2f1fec340a454041/README.md#3-experiments) includes the experiments, figures and limitations.

- [Feature tour](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md) covers voice, workspaces and the rest of the desktop. The guides are also available under **Docs** in the app.
- [Providers and API keys](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) explains how to connect the assistant’s model and your coding agents’ existing subscriptions.
- [Coding run verification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) describes how Dodaios checks an agent’s work. [Self-improvement](https://github.com/Dodaios/Dodaios/blob/main/docs/self-improvement.md) explains how it tests changes against past tasks.
- [Privacy and local data](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md) and [Safety and approvals](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) explain where your work is stored and when the assistant requests permission.
- [Troubleshooting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [Architecture](https://github.com/Dodaios/Dodaios/blob/main/docs/architecture-overview.md) · [Project website](https://dodaios.ai)

## Contributing

Fixes, tests, platform reports and documentation are welcome. The
[contributing guide](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md)
covers local setup and the checks to run before opening a pull request. Questions and
ideas go to [Discord](https://discord.gg/x7USduHxbc).

Thanks to everyone who has shipped something here:

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <!-- i18n-allow -->
<a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <!-- i18n-allow -->
<a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## License

The license is in [LICENSE](https://github.com/Dodaios/Dodaios/blob/main/LICENSE),
with the attribution in
[NOTICE](https://github.com/Dodaios/Dodaios/blob/main/NOTICE). The name and
the logo are covered by the
[trademark policy](https://github.com/Dodaios/Dodaios/blob/main/docs/legal/TRADEMARK.md).
Dodaios is an independent project: the products it works with belong to their
makers, and supporting a tool does not mean its maker approves of Dodaios.
Until October 2026 it was called Personal Jarvis
([why the name changed](https://dodaios.ai/blog/personal-jarvis-is-now-dodaios/)).
Sponsors are in [SPONSORS.md](https://github.com/Dodaios/Dodaios/blob/main/docs/legal/SPONSORS.md).
