<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Logotipo de Dodaios">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">Deja de gestionar tus agentes de programación a mano.</h3>

<p align="center">
  <strong>Dodaios</strong> es una aplicación de escritorio de código abierto (Windows, macOS, Linux) con un asistente personal por encima de tus agentes de programación.<br>
  Describe lo que necesitas por texto o por voz. El asistente recupera decisiones anteriores del proyecto, redacta instrucciones basadas en tu repositorio para Claude Code, Codex, Cursor CLI y OpenCode usando tus propios planes, claves o modelos locales, los ejecuta en paralelo y reúne los resultados en un solo chat.
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="Última versión"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Licencia Apache 2.0"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows, macOS y Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Comunidad en Discord"></a>
</p>

<p align="center">
  <a href="#instalación"><strong>Instalar</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">Descargar</a> · <a href="#por-qué-dodaios">Por qué Dodaios</a> · <a href="#documentación">Docs</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">Sitio web</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <strong>Español</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![Recorrido guionizado en la aplicación de escritorio de Dodaios: el asistente envía unas instrucciones basadas en el repositorio a un hilo de programación con GPT-6.3 Astra en su propia rama para auditar los modos de velocidad en diez ejecutores, inicia en paralelo un agente Gemini 4 Neon para citas de respuesta en línea y devuelve ambos resúmenes al chat principal.](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Recorrido guionizado en la aplicación de escritorio de Dodaios: un asistente orienta a dos agentes de programación en paralelo (aquí con GPT-6.3 Astra y Gemini 4 Neon) en tareas distintas, abre un hilo en directo para inspeccionar las instrucciones generadas y la ejecución de pruebas, y reúne ambos resultados en el chat principal.</sub>
</p>

## Instalación

Solo fuentes oficiales: github.com/Dodaios/Dodaios y dodaios.ai — Apache 2.0, gratuito, sin plan de pago ni tokens.

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**Instaladores directos:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[Código del instalador](https://github.com/Dodaios/Dodaios/tree/main/install) · [Instalación manual](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [Verificar descarga (`SHA256SUMS` y `gh attestation verify`)](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [Linux sin pantalla](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

Abre Dodaios desde el menú de aplicaciones o inicia la aplicación de escritorio desde una terminal:

```sh
dodaios
```

Compatible con [Windows, macOS o Linux basado en glibc](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) de 64 bits. Los scripts de instalación descargan automáticamente una copia aislada de Python 3.11–3.14 (y MinGit en Windows) si falta; el lanzador de escritorio de macOS requiere Xcode Command Line Tools. Los instaladores de Windows todavía no están firmados ([política de firma de código](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

## Por qué Dodaios

Ejecutar cinco pestañas de agentes de programación en paralelo te sigue dejando como gestor de proyecto a tiempo completo: repetir las decisiones de ayer, escribir prompts a mano, cambiar de ventana y comprobar si cada herramienta probó realmente lo que modificó.

Dodaios se sitúa una capa por encima de tus herramientas de programación y mantiene el Agentic IDE completo justo al lado del chat.

- **Un asistente que recuerda, aclara y delega.** Describe un cambio por texto o por voz. El asistente busca decisiones anteriores del proyecto en su [registro de conversación](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md), hace una pregunta concreta cuando los requisitos son ambiguos, redacta [instrucciones basadas en el repositorio](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) con rutas de archivo y comandos de prueba reales, lanza tus herramientas de programación e informa de vuelta en el mismo hilo.
- **Agentic IDE completo en la misma ventana.** Haz clic en cualquier tarea delegada para inspeccionar su [hilo de programación](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) en vivo, comparar hasta cuatro hilos en paralelo, leer diffs, ejecutar pruebas en la cuadrícula de terminales, aislar cambios en worktrees de Git o revisar pull requests en [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md). Cambiar de vista nunca detiene una herramienta en ejecución.
- **Team Threads multimodelo.** Envía un mismo prompt a entre 2 y 8 agentes de programación de distintas familias de modelos en un [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md). Un coordinador a nivel de aplicación dirige planes independientes, críticas mutuas, un plan maestro compartido, la implementación y una revisión entre modelos hasta que todos los revisores aprueben explícitamente, sin copiar y pegar a mano entre modelos.
- **Tus suscripciones, claves de API o modelos locales.** Dodaios ejecuta cada CLI de programación mediante su binario oficial, conservando sus herramientas nativas, skills, servidores MCP e inicios de sesión. Cambia de proveedor a mitad de un hilo con traspaso automático de contexto (incluida la conmutación opcional ante límites de uso), o trabaja en local con modelos de [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) claramente etiquetados como locales o en la nube.
- **Comprobación de diffs, no solo «todas las pruebas pasaron».** En las ejecuciones que delega el asistente, la [verificación de ejecuciones de programación](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) registra el commit, la versión del CLI y el diff, busca comprobaciones debilitadas o eliminadas y consulta el estado de los checks de GitHub para ese commit antes de fusionar.
- **Voz, teléfono y equipos remotos.** [Dicta](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md) con reconocimiento de voz local sin conexión opcional (NVIDIA Parakeet), vincula tu teléfono mediante código QR con la [aplicación web móvil](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) para aprobar comandos y seguir el progreso sobre la marcha, o transfiere trabajo sin confirmar por SSH con el [traspaso de sesión](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md).

## Funciona con

| Categoría | Compatible de serie |
| --- | --- |
| **CLIs de programación (10)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(ejecuta Claude Code)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **Proveedores de modelos (11)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(local y en la nube)*, Servidores locales compatibles con OpenAI |

El mismo espacio de trabajo también incluye documentos, presentaciones, hojas de cálculo y pizarras ([nodos](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)), automatización de navegador y ajuste medido de prompts y enrutamiento ([aprendizaje](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)). Consulta el [recorrido completo de funciones](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md).

## Inicio rápido

1. **Inicia Dodaios** desde el menú de aplicaciones o ejecuta `dodaios` en una terminal.
2. **Conecta un modelo y un CLI de programación** en la [configuración inicial](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md). Añade una clave de API, inicia sesión en un CLI existente (`claude`, `codex`, etc.) o elige un modelo local de Ollama.
3. **Abre un repositorio de confianza y dale una tarea real** — o haz clic en **Try safe playground repo** para iniciar **Dodaios Playground**, un repositorio de ejemplo sin conexión en un clic con una prueba que falla para probar sin riesgo y sin conectar tu propio código. Para una prueba de solo lectura en un repositorio existente, elige el modo **Plan** y pide al asistente que rastree un fallo o revise una rama abierta sin editar archivos.

## Conviene saber

**¿Revenden tokens o exigen una cuenta?**  
No. Dodaios es gratuito y de código abierto bajo Apache 2.0, sin cuenta de Dodaios ni plan de pago. Ejecuta el binario oficial de cada CLI de programación usando los planes, claves de API o modelos locales que ya tienes. El uso de cada proveedor se rige por las condiciones de ese proveedor.

**¿Qué permanece en local y qué sale de mi equipo?**  
Los chats, la memoria, los documentos/presentaciones/hojas de cálculo/pizarras (nodos), los registros de ejecución y los ajustes permanecen como archivos en tu equipo ([datos locales y privacidad](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)). Los modelos en la nube, la transcripción remota y los CLIs conectados reciben el contexto necesario para su parte de la solicitud. Los inicios de sesión opcionales en Google, Slack y Figma pasan por el servicio de tokens OAuth del proyecto. La inferencia totalmente sin conexión funciona con un modelo descargado de Ollama y reconocimiento de voz local.

**¿Qué impide que el asistente o un CLI de programación haga algo destructivo?**  
Los chats interactivos nuevos empiezan en [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) (las ediciones, los comandos de shell y las acciones de alto riesgo como dinero, credenciales, borrado permanente y primer contacto esperan tu aprobación), y los nuevos hilos de programación que abres comienzan por defecto en un modo seguro de aprobación o en sandbox (los CLIs sin modo de consulta mantienen su propia política), con cambio en un clic a **Auto** o **Bypass permissions**. La voz, la automatización en segundo plano/Society y los chats de la versión 7.4.0 o anteriores usan **Bypass permissions**, donde casi nada se detiene (aun así piden permiso los pagos, las acciones de administrador, los comandos que borrarían tus archivos o leerían contraseñas guardadas y el primer mensaje a alguien nuevo); los hilos de programación delegados por el asistente también se abren con acceso completo hasta que lo reduzcas en el propio hilo. Las acciones bloqueadas se rechazan en todos los modos y cada CLI de programación conserva sus propios [ajustes de permisos](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md).

**¿Qué sigue estando verde?**  
Dodaios está en beta activa. Los instaladores de Windows todavía no están firmados, por lo que SmartScreen muestra una advertencia en el primer inicio; macOS y Linux tienen menos comprobaciones en vivo registradas que Windows 11; la recuperación en conversaciones largas depende de resúmenes y puede pasar por alto formulaciones antiguas; y solo las ejecuciones delegadas por el asistente pasan por la verificación de diffs.

## Documentación

| Quiero… | Guía |
| --- | --- |
| Conectar suscripciones, claves u Ollama | [Proveedores y claves de API](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [Modelos locales](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| Ejecutar hilos de programación en paralelo o multimodelo | [Hilos y espacios de trabajo](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| Inspeccionar instrucciones, memoria y verificación | [Instrucciones de agentes](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [Recuperación de conversaciones](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [Verificación](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| Usar voz, teléfono o traspaso por SSH | [Voz](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [Compañero móvil](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [Traspaso de sesión](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| Consultar comandos CLI, seguridad o soluciones | [Referencia CLI](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [Solución de problemas](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [Seguridad](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## Desarrollo

Para ejecutar la suite de pruebas desde el código fuente, instala Git, Python 3.11–3.14 y [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[Guía para contribuir](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [Informar de un error](https://github.com/Dodaios/Dodaios/issues/new/choose) · [Debates](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## Colaboradores

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## Licencia

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · Anteriormente *Personal Jarvis* ([nota sobre el cambio de nombre](https://dodaios.ai/renamed/)).
