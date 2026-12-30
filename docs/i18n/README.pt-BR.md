<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Logotipo do Dodaios">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">Pare de gerenciar seus agentes de código manualmente.</h3>

<p align="center">
  <strong>Dodaios</strong> é um aplicativo desktop de código aberto (Windows, macOS, Linux) com um assistente pessoal acima dos seus agentes de código.<br>
  Descreva o que você precisa por texto ou por voz. O assistente resgata decisões anteriores do projeto, escreve briefs baseados no repositório para Claude Code, Codex, Cursor CLI e OpenCode usando seus próprios planos, chaves ou modelos locais, executa tudo em paralelo e traz os resultados de volta para um único chat.
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="Versão mais recente"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Licença Apache 2.0"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows, macOS e Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Comunidade no Discord"></a>
</p>

<p align="center">
  <a href="#instalação"><strong>Instalar</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">Download</a> · <a href="#por-que-dodaios">Por que Dodaios</a> · <a href="#documentação">Docs</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">Site</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <strong>Português (Brasil)</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![Demonstração roteirizada no app desktop do Dodaios: o assistente envia um brief baseado no repositório para uma thread de código do GPT-6.3 Astra em sua própria branch para auditar modos de velocidade em dez executores, inicia em paralelo um agente Gemini 4 Neon para citações de resposta em linha e traz ambos os resumos de volta ao chat principal.](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Demonstração roteirizada no app desktop do Dodaios: um assistente orienta dois agentes de código em paralelo (mostrados aqui com GPT-6.3 Astra e Gemini 4 Neon) em tarefas separadas, abre uma thread ao vivo para inspecionar o brief gerado e a execução dos testes, e relata ambos os resultados no chat principal.</sub>
</p>

## Instalação

Somente fontes oficiais: github.com/Dodaios/Dodaios e dodaios.ai — Apache 2.0, gratuito, sem plano pago e sem token.

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**Instaladores diretos:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[Código do instalador](https://github.com/Dodaios/Dodaios/tree/main/install) · [Instalação manual](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [Verificar download (`SHA256SUMS` e `gh attestation verify`)](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [Linux sem tela](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

Abra o Dodaios pelo menu de aplicativos ou inicie o aplicativo desktop pelo terminal:

```sh
dodaios
```

Compatível com [Windows, macOS ou Linux baseado em glibc](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) de 64 bits. Os scripts de instalação baixam automaticamente um Python 3.11–3.14 isolado (e MinGit no Windows) quando ausentes; o inicializador desktop no macOS precisa do Xcode Command Line Tools. Os instaladores do Windows ainda não têm assinatura de código ([política de assinatura de código](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

## Por que Dodaios

Manter cinco abas de agentes de código abertas lado a lado ainda deixa você no papel de gerente de projetos em tempo integral: repetindo decisões de ontem, escrevendo prompts à mão, alternando entre janelas e conferindo se cada ferramenta realmente testou o que alterou.

O Dodaios fica uma camada acima das suas ferramentas de código e mantém o Agentic IDE completo bem ao lado do chat.

- **Um assistente que lembra, esclarece e delega.** Descreva uma mudança por texto ou por voz. O assistente consulta decisões anteriores do projeto no [registro de conversas](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md), faz uma pergunta objetiva quando os requisitos estão ambíguos, escreve [briefs baseados no repositório](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) com caminhos reais de arquivos e comandos de teste, aciona suas ferramentas de código e retorna o resultado na mesma conversa.
- **Agentic IDE completo na mesma janela.** Clique em qualquer tarefa delegada para acompanhar sua [thread de código](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) ao vivo, comparar até quatro threads lado a lado, ler diffs, rodar testes na grade de terminais, isolar alterações em worktrees do Git ou revisar pull requests no [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md). Trocar de visualização nunca interrompe uma ferramenta em execução.
- **Team Threads multimodelo.** Envie um único prompt para 2 a 8 agentes de código de diferentes famílias de modelos em uma [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md). Um coordenador no nível do aplicativo conduz planos independentes, críticas mútuas, um plano mestre compartilhado, a implementação e a revisão entre modelos até que cada revisor aprove explicitamente, sem copiar e colar manualmente entre modelos.
- **Suas assinaturas, chaves de API ou modelos locais.** O Dodaios aciona cada CLI de código pelo próprio binário oficial, preservando suas ferramentas nativas, skills, servidores MCP e logins. Troque de provedor no meio de uma thread com transferência automática de contexto (incluindo fallback opcional em caso de limite de taxa), ou rode localmente com modelos do [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) claramente identificados como locais ou na nuvem.
- **Verificação de diffs, não apenas "todos os testes passaram".** Para execuções delegadas pelo assistente, a [verificação de execuções de código](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) registra o commit, a versão da CLI e o diff, analisa se houve checagens enfraquecidas ou removidas e busca o status dos checks do GitHub para aquele commit antes do merge.
- **Voz, celular e máquinas remotas.** [Dite](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md) com reconhecimento de fala local offline opcional (NVIDIA Parakeet), pareie seu celular via QR code com o [app web móvel](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) para aprovar comandos e acompanhar o progresso de onde estiver, ou transfira trabalho ainda não commitado via SSH com a [transferência de sessão](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md).

## Funciona com

| Categoria | Suportado nativamente |
| --- | --- |
| **CLIs de código (10)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(executa Claude Code)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **Provedores de modelos (11)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(local e nuvem)*, Servidores locais compatíveis com OpenAI |

O mesmo espaço de trabalho também inclui documentos, apresentações, planilhas e quadros brancos ([nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)), automação de navegador e ajuste medido de prompts e roteamento ([aprendizado](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)). Veja o [tour completo de recursos](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md).

## Início rápido

1. **Abra o Dodaios** pelo menu de aplicativos ou execute `dodaios` em um terminal.
2. **Conecte um modelo e uma CLI de código** na [configuração inicial](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md). Adicione uma chave de API, faça login em uma CLI existente (`claude`, `codex`, etc.) ou escolha um modelo local do Ollama.
3. **Abra um repositório confiável e passe uma tarefa real** — ou clique em **Try safe playground repo** para iniciar o **Dodaios Playground**, um repositório de exemplo offline em um clique com um teste falhando para experimentar sem riscos e sem conectar seu próprio código. Para um teste somente leitura em um repositório existente, escolha o modo **Plan** e peça ao assistente para investigar um bug ou revisar uma branch aberta sem editar arquivos.

## Bom saber

**Vocês revendem tokens ou exigem uma conta?**  
Não. O Dodaios é gratuito e de código aberto sob a licença Apache 2.0, sem conta do Dodaios nem plano pago. Ele executa o binário oficial de cada CLI de código usando os planos, chaves de API ou modelos locais que você já tem. O uso de cada provedor segue os termos desse provedor.

**O que fica local e o que sai do meu computador?**  
Chats, memória, documentos/apresentações/planilhas/quadros brancos (nodes), registros de execução e configurações permanecem como arquivos no seu computador ([dados locais e privacidade](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)). Modelos na nuvem, transcrição remota e CLIs conectadas recebem o contexto necessário para a parte delas na solicitação. Os logins opcionais do Google, Slack e Figma usam o serviço de tokens OAuth do projeto. A inferência totalmente offline funciona com um modelo baixado do Ollama e reconhecimento de fala local.

**O que impede o assistente ou uma CLI de código de fazer algo destrutivo?**  
Novos chats interativos começam em [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) (edições, comandos de shell e ações de alto risco como dinheiro, credenciais, exclusão permanente e primeiro contato aguardam sua aprovação), e novas threads de código abertas por você iniciam por padrão em um modo seguro de aprovação ou em sandbox (CLIs sem modo de confirmação mantêm sua própria política), com troca em um clique para **Auto** ou **Bypass permissions**. Voz, automação em segundo plano/Society e chats da versão 7.4.0 ou anteriores usam **Bypass permissions**, onde quase nada pausa (pagamentos, ações de administrador, comandos que apagariam seus arquivos ou leriam senhas salvas e a primeira mensagem a alguém novo ainda pedem confirmação); threads de código delegadas pelo assistente também abrem com acesso total até que você reduza o nível na própria thread. Ações bloqueadas são recusadas em todos os modos, e cada CLI de código mantém suas próprias [configurações de permissão](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md).

**O que ainda está em evolução?**  
O Dodaios está em beta ativo. Os instaladores do Windows ainda não têm assinatura de código, por isso o SmartScreen exibe um aviso na primeira execução; macOS e Linux têm menos verificações ao vivo registradas do que o Windows 11; o resgate em conversas longas depende de resumos e pode perder formulações antigas; e apenas execuções delegadas pelo assistente passam pela verificação de diff.

## Documentação

| Eu quero… | Guia |
| --- | --- |
| Conectar assinaturas, chaves ou Ollama | [Provedores e chaves de API](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [Modelos locais](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| Rodar threads de código paralelas ou multimodelo | [Threads e workspaces](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| Inspecionar briefs, memória e verificação | [Briefs de agentes](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [Resgate de conversas](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [Verificação](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| Usar voz, celular ou transferência via SSH | [Voz](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [App móvel](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [Transferência de sessão](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| Ver comandos CLI, segurança ou soluções | [Referência CLI](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [Solução de problemas](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [Segurança](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## Desenvolvimento

Para executar a suíte de testes a partir do código-fonte, instale Git, Python 3.11–3.14 e [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[Guia de contribuição](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [Reportar um bug](https://github.com/Dodaios/Dodaios/issues/new/choose) · [Discussões](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## Contribuidores

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## Licença

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · Anteriormente *Personal Jarvis* ([nota sobre a mudança de nome](https://dodaios.ai/renamed/)).
