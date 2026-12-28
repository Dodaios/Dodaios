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
  <strong>Dodaios</strong> — ваш персональный ИИ-агент с открытым исходным кодом для разработки ПО.<br>
  Опишите задачу текстом или голосом. Он поднимает прежние проектные решения, составляет привязанные к репозиторию брифы для Claude Code, Codex, Cursor CLI и OpenCode на ваших собственных подписках, ключах или локальных моделях, запускает их параллельно и возвращает результаты в один чат.
</p>

<p align="center">
  <a href="#установка"><strong>Установка</strong></a> ·
  <a href="https://github.com/Dodaios/Dodaios/releases/latest">Скачать</a> ·
  <a href="#почему-dodaios">Почему Dodaios</a> ·
  <a href="#документация">Документация</a> ·
  <a href="https://discord.gg/x7USduHxbc">Discord</a> ·
  <a href="https://dodaios.ai/">Сайт</a>
</p>

![Демо десктопного Dodaios: ассистент поручает Codex проверить настройки скорости в десяти раннерах, а Antigravity — добавить встроенные цитаты в ответах, после чего возвращает оба результата в тот же чат.](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Сценарная демонстрация в десктопном приложении Dodaios: один ассистент поручает двум инструментам программирования разные задачи (проверку режимов скорости в десяти раннерах и встроенные цитаты в ответах) и приносит оба результата в один и тот же чат.</sub>
</p>

## Установка

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**Прямые установщики:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage)

[Исходники установщика](https://github.com/Dodaios/Dodaios/tree/main/install) · [Ручная установка](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [Linux без экрана](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

Откройте Dodaios из меню приложений или запустите десктопное приложение из терминала:

```sh
dodaios
```

Требуется 64-разрядная система [Windows, macOS (с Xcode Command Line Tools) или Linux на базе glibc](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md), Python 3.11–3.14 и Git. Установщики для Windows пока не подписаны цифровой подписью ([политика подписи кода](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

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
3. **Откройте доверенный репозиторий и дайте реальную задачу.** Для первого запуска только на чтение выберите режим **Plan** и попросите ассистента разобрать ошибку или проверить открытую ветку без изменения файлов.

## Полезно знать

**Вы перепродаёте токены или требуете аккаунт?**  
Нет. Dodaios бесплатен и открыт под лицензией Apache 2.0, без аккаунта Dodaios и без платного тарифа. Он запускает официальный бинарный файл каждого CLI программирования с использованием подписок, API-ключей или локальных моделей, которые у вас уже есть. Использование каждого провайдера регулируется условиями этого провайдера.

**Что остаётся локально, а что уходит с компьютера?**  
Чаты, память, документы/презентации/таблицы/доски (узлы), записи запусков и настройки хранятся в виде файлов на вашем компьютере ([локальные данные и конфиденциальность](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)). Облачные модели, удалённая транскрибация и подключённые CLI получают только контекст, необходимый для их части запроса. Опциональный вход в Google, Slack и Figma проходит через OAuth-сервис токенов проекта. Полностью офлайн-инференс работает со скачанной моделью Ollama и локальным распознаванием речи.

**Что мешает ассистенту или CLI программирования сделать что-то разрушительное?**  
Новые чаты начинаются в режиме [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md): правки, команды оболочки и действия повышенного риска (деньги, учётные данные, безвозвратное удаление, первый контакт) ждут вашего подтверждения. В версии 7.4.0 и более ранних они начинались в режиме **Bypass permissions**; голос и фоновая работа используют его до сих пор. В нём почти ничто не останавливает работу: подтверждение по-прежнему нужно, в частности, для платежей, действий администратора, команд, которые сотрут ваши файлы или прочитают сохранённые пароли, и первого сообщения новому адресату. Заблокированные действия отклоняются в любом режиме. Ветки программирования, которые ассистент открывает за вас, работают с полным доступом и ничего не спрашивают; доступ можно ограничить в самой ветке. Каждый CLI программирования сохраняет собственные [настройки разрешений](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md).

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

<details>
<summary>Другие языки</summary>

[English](https://github.com/Dodaios/Dodaios/blob/main/README.md) · [简体中文](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md) · [Español](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md) · [हिन्दी](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md) · [العربية](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md) · [Français](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md) · [বাংলা](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md) · [Português (Brasil)](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md) · [Bahasa Indonesia](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md) · [日本語](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md)

</details>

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
