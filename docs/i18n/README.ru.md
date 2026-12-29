<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Логотип Dodaios">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">Хватит управлять агентами программирования вручную.</h3>

<p align="center">
  <strong>Dodaios</strong> — десктопное приложение с открытым исходным кодом (Windows, macOS, Linux) с одним персональным ассистентом над вашими агентами программирования.<br>
  Опишите задачу текстом или голосом. Ассистент поднимает прежние проектные решения, составляет привязанные к репозиторию брифы для Claude Code, Codex, Cursor CLI и OpenCode на ваших собственных подписках, ключах или локальных моделях, запускает их параллельно и возвращает результаты в один чат.
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="Последний релиз"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Лицензия Apache 2.0"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows, macOS и Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Сообщество Discord"></a>
</p>

<p align="center">
  <a href="#установка"><strong>Установка</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">Скачать</a> · <a href="#почему-dodaios">Почему Dodaios</a> · <a href="#документация">Документация</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">Сайт</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <strong>Русский</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![Сценарная демонстрация в десктопном приложении Dodaios: ассистент отправляет привязанный к репозиторию бриф в ветку программирования GPT-6.3 Astra на отдельной git-ветке для проверки режимов скорости в десяти раннерах, параллельно запускает агента Gemini 4 Neon для встроенных цитат в ответах и возвращает обе сводки в главный чат.](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Сценарная демонстрация в десктопном приложении Dodaios: один ассистент поручает двум параллельным агентам программирования (здесь показаны GPT-6.3 Astra и Gemini 4 Neon) разные задачи, открывает живую ветку программирования для просмотра созданного брифа и запуска тестов и отчитывается о результатах в главном чате.</sub>
</p>

## Установка

Только официальные источники: github.com/Dodaios/Dodaios и dodaios.ai — Apache 2.0, бесплатно, без платного тарифа и без токена.

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**Прямые установщики:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[Исходники установщика](https://github.com/Dodaios/Dodaios/tree/main/install) · [Ручная установка](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [Проверить загрузку (`SHA256SUMS` и `gh attestation verify`)](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [Linux без экрана](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

Откройте Dodaios из меню приложений или запустите десктопное приложение из терминала:

```sh
dodaios
```

Поддерживаются 64-разрядные [Windows, macOS и Linux на базе glibc](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md). Скрипты установки автоматически загружают изолированный Python 3.11–3.14 (а в Windows и MinGit), если их нет; для запуска десктопного лаунчера на macOS требуются Xcode Command Line Tools. Установщики для Windows пока не подписаны цифровой подписью ([политика подписи кода](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

## Почему Dodaios

Пять открытых рядом вкладок с агентами программирования всё равно оставляют вас менеджером проекта на полную ставку: повторять вчерашние решения, вручную писать промпты, переключаться между окнами и проверять, действительно ли каждый инструмент протестировал свои изменения.

Dodaios располагается на уровень выше ваших инструментов программирования и держит полноценную Agentic IDE прямо рядом с чатом.

- **Один ассистент, который помнит, уточняет и делегирует.** Опишите изменение текстом или голосом. Ассистент находит прошлые решения по проекту в [журнале разговоров](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md), задаёт точный вопрос при неоднозначных требованиях, составляет [брифы с опорой на репозиторий](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) с реальными путями к файлам и командами тестов, запускает ваши инструменты программирования и отчитывается в той же ветке чата.
- **Полноценная Agentic IDE в том же окне.** Нажмите на любую делегированную задачу, чтобы в реальном времени открыть её [ветку программирования](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md), сравнить до четырёх веток рядом, просмотреть диффы, запустить тесты в сетке терминалов, изолировать правки в Git worktree или проверить pull request в [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md). Переключение вкладок никогда не останавливает работающий инструмент.
- **Мультимодельные Team Threads.** Передайте один промпт сразу 2–8 агентам программирования из разных семейств моделей в [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md). Координатор на уровне приложения проводит независимое планирование, взаимную критику, общий мастер-план, реализацию и кросс-модельное ревью до явного одобрения каждым ревьюером — без ручного копирования между моделями.
- **Ваши подписки, API-ключи или локальные модели.** Dodaios запускает каждый CLI программирования через его официальный бинарный файл, сохраняя встроенные инструменты, навыки, MCP-серверы и авторизацию. Переключайте провайдеров прямо посреди ветки с автоматической передачей контекста (включая опциональный резервный переход при лимитах запросов) или работайте локально с моделями [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) с чёткой пометкой «локальная» или «облачная».
- **Проверка диффов, а не просто «все тесты прошли».** Для запусков, делегированных ассистентом, [верификация запусков программирования](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) фиксирует коммит, версию CLI и дифф, ищет ослабленные или удалённые проверки и получает статус проверок GitHub для этого коммита до слияния.
- **Голос, телефон и удалённые машины.** Используйте [диктовку](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md) с опциональным офлайн-распознаванием речи (NVIDIA Parakeet), подключите телефон по QR-коду к [мобильному веб-приложению](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md), чтобы одобрять команды и следить за прогрессом в дороге, или передавайте незакоммиченную работу по SSH через [передачу сессии](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md).

## С чем работает

| Категория | Поддерживается из коробки |
| --- | --- |
| **CLI программирования (10)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(запускает Claude Code)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **Провайдеры моделей (11)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(локально и в облаке)*, Локальные серверы, совместимые с OpenAI |

В том же рабочем пространстве есть документы, презентации, таблицы и доски ([узлы / nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)), автоматизация браузера, а также измеримая настройка промптов и маршрутизации ([обучение](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)). Смотрите полный [обзор возможностей](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md).

## Быстрый старт

1. **Запустите Dodaios** из меню приложений или выполните `dodaios` в терминале.
2. **Подключите модель и CLI программирования** в [первичной настройке](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md). Добавьте API-ключ, войдите в установленный CLI (`claude`, `codex` и др.) или выберите локальную модель Ollama.
3. **Откройте доверенный репозиторий и дайте реальную задачу** — или нажмите **Try safe playground repo**, чтобы запустить **Dodaios Playground**: офлайн-репозиторий для пробы в один клик с одним падающим тестом для безопасного первого запуска без подключения собственного кода. Для запуска только на чтение в существующем репозитории выберите режим **Plan** и попросите ассистента разобрать ошибку или проверить открытую ветку без изменения файлов.

## Полезно знать

**Вы перепродаёте токены или требуете аккаунт?**  
Нет. Dodaios бесплатен и открыт под лицензией Apache 2.0, без аккаунта Dodaios и без платного тарифа. Он запускает официальный бинарный файл каждого CLI программирования с использованием подписок, API-ключей или локальных моделей, которые у вас уже есть. Использование каждого провайдера регулируется условиями этого провайдера.

**Что остаётся локально, а что уходит с компьютера?**  
Чаты, память, документы/презентации/таблицы/доски (узлы), записи запусков и настройки хранятся в виде файлов на вашем компьютере ([локальные данные и конфиденциальность](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)). Облачные модели, удалённая транскрибация и подключённые CLI получают только контекст, необходимый для их части запроса. Опциональный вход в Google, Slack и Figma проходит через OAuth-сервис токенов проекта. Полностью офлайн-инференс работает со скачанной моделью Ollama и локальным распознаванием речи.

**Что мешает ассистенту или CLI программирования сделать что-то разрушительное?**  
Новые интерактивные чаты начинаются в режиме [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) (правки, команды оболочки и действия повышенного риска — деньги, учётные данные, безвозвратное удаление, первый контакт — ждут вашего подтверждения), а новые ветки программирования, которые открываете вы, по умолчанию запускаются в безопасном режиме подтверждения или в песочнице (CLI без режима запроса сохраняют собственную политику) с переключением в один клик на **Auto** или **Bypass permissions**. Голос, фоновая автоматизация и Society, а также чаты из версии 7.4.0 и более ранних используют **Bypass permissions**, где почти ничто не останавливает работу (подтверждение по-прежнему нужно для платежей, действий администратора, команд, которые сотрут ваши файлы или прочитают сохранённые пароли, и первого сообщения новому адресату); ветки программирования, делегированные ассистентом, также открываются с полным доступом, пока вы не ограничите его в самой ветке. Заблокированные действия отклоняются в любом режиме, а каждый CLI программирования сохраняет собственные [настройки разрешений](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md).

**Что ещё остаётся сырым?**  
Dodaios находится в активной бете. Установщики для Windows пока не подписаны, поэтому при первом запуске SmartScreen показывает предупреждение; для macOS и Linux записано меньше проверок вживую, чем для Windows 11; поиск по длинным разговорам опирается на сводки и может упускать ранние формулировки; а проверку диффов проходят только запуски, делегированные ассистентом.

## Документация

| Я хочу… | Руководство |
| --- | --- |
| Подключить подписки, ключи или Ollama | [Провайдеры и API-ключи](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [Локальные модели](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| Запускать параллельные или мультимодельные ветки | [Ветки и рабочие пространства](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| Изучить брифы, память и верификацию | [Брифы агентов](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [Память разговоров](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [Верификация](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| Использовать голос, телефон или передачу по SSH | [Голос](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [Мобильный компаньон](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [Передача сессии](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| Посмотреть команды CLI, безопасность или решения проблем | [Справочник CLI](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [Устранение неполадок](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [Безопасность](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## Разработка

Чтобы запустить набор тестов из исходников, установите Git, Python 3.11–3.14 и [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[Руководство по участию](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [Сообщить об ошибке](https://github.com/Dodaios/Dodaios/issues/new/choose) · [Обсуждения](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## Участники

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## Лицензия

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · Ранее *Personal Jarvis* ([заметка о переименовании](https://dodaios.ai/renamed/)).
