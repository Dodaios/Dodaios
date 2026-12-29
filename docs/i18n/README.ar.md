<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="شعار Dodaios">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">توقّف عن إدارة وكلاء البرمجة لديك يدويًا.</h3>

<p align="center">
  <strong>Dodaios</strong> هو تطبيق سطح مكتب مفتوح المصدر (Windows وmacOS وLinux) يضع مساعدًا شخصيًا واحدًا فوق وكلاء البرمجة لديك.<br>
  صِف ما تحتاجه نصًا أو صوتًا. يستدعي المساعد قرارات المشروع السابقة، ويكتب تكليفات مستندة إلى مستودعك لكل من Claude Code وCodex وCursor CLI وOpenCode على خططك أو مفاتيحك أو نماذجك المحلية، ويشغّلها بالتوازي، ثم يعيد النتائج إلى محادثة واحدة.
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="أحدث إصدار"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="رخصة Apache 2.0"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows وmacOS وLinux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="مجتمع Discord"></a>
</p>

<p align="center">
  <a href="#التثبيت"><strong>التثبيت</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">التنزيل</a> · <a href="#لماذا-dodaios">لماذا Dodaios</a> · <a href="#التوثيق">التوثيق</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">الموقع</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <strong>العربية</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![جولة مُعدّة مسبقًا في تطبيق سطح المكتب Dodaios: يرسل المساعد تكليفًا مستندًا إلى المستودع إلى سلسلة برمجة GPT-6.3 Astra على فرعها الخاص لتدقيق أوضاع السرعة عبر عشرة مشغّلات، ويبدأ بالتوازي وكيل Gemini 4 Neon لاقتباسات الرد المضمّنة، ثم يعيد الملخصين إلى المحادثة الرئيسية.](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>جولة مُعدّة مسبقًا في تطبيق سطح المكتب Dodaios: يكلّف مساعد واحد وكيلَي برمجة متوازيَين (هنا GPT-6.3 Astra وGemini 4 Neon) بمهمتين منفصلتين، ويفتح سلسلة برمجة مباشرة لمعاينة التكليف المُنشأ وتشغيل الاختبارات، ثم يعيد النتيجتين إلى المحادثة الرئيسية.</sub>
</p>

## التثبيت

المصادر الرسمية فقط: github.com/Dodaios/Dodaios وdodaios.ai — رخصة Apache 2.0، مجاني، بلا فئة مدفوعة، وبلا رموز (tokens).

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**مثبّتات مباشرة:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[مصدر المثبّت](https://github.com/Dodaios/Dodaios/tree/main/install) · [التثبيت اليدوي](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [التحقق من التنزيل (`SHA256SUMS` و`gh attestation verify`)](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [Linux بلا شاشة](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

افتح Dodaios من قائمة التطبيقات أو شغّل تطبيق سطح المكتب من الطرفية:

```sh
dodaios
```

يدعم أنظمة 64 بت على [Windows أو macOS أو Linux المبني على glibc](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md). تجلب نصوص التثبيت تلقائيًا نسخة معزولة من Python 3.11–3.14 (وكذلك MinGit على Windows) عند غيابها؛ ويتطلب مشغّل سطح المكتب على macOS أدوات Xcode Command Line Tools. مثبّتات Windows غير موقّعة رقميًا بعد ([سياسة توقيع الشيفرة](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

## لماذا Dodaios

تشغيل خمس تبويبات لوكلاء البرمجة جنبًا إلى جنب لا يزال يتركك مدير مشروع بدوام كامل: تكرر قرارات الأمس، وتكتب التعليمات يدويًا، وتتنقل بين النوافذ، وتتحقق مما إذا كانت كل أداة قد اختبرت فعليًا ما غيّرته.

يقف Dodaios طبقةً واحدةً فوق أدوات البرمجة لديك، ويبقي بيئة Agentic IDE الكاملة بجانب المحادثة مباشرة.

- **مساعد واحد يتذكّر ويستوضح ويفوّض.** صِف التعديل نصًا أو صوتًا. يبحث المساعد عن قرارات المشروع السابقة في [سجل المحادثة](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md)، ويطرح سؤالًا محددًا عند غموض المتطلبات، ويكتب [تكليفات مستندة إلى المستودع](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) تتضمن مسارات ملفات وأوامر اختبار حقيقية، ثم يوزّع العمل على أدوات البرمجة ويعود بالنتائج في السلسلة نفسها.
- **بيئة Agentic IDE كاملة في النافذة نفسها.** انقر على أي مهمة مفوّضة لمعاينة [سلسلة البرمجة](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) مباشرة، أو مقارنة ما يصل إلى أربع سلاسل جنبًا إلى جنب، أو قراءة الفروقات (diffs)، أو تشغيل الاختبارات في شبكة الطرفيات، أو عزل التعديلات في Git worktrees، أو مراجعة طلبات الدمج في [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md). تبديل العروض لا يوقف أي أداة قيد التشغيل.
- **سلاسل الفريق متعددة النماذج (Team Threads).** أعطِ موجهًا واحدًا إلى 2–8 وكلاء برمجة من عائلات نماذج مختلفة داخل [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md). يدير منسّق على مستوى التطبيق خططًا مستقلة، ونقدًا متبادلًا، وخطة رئيسية مشتركة، والتنفيذ، ومراجعة عبر النماذج حتى يوافق كل مراجع صراحةً، دون نسخ ولصق يدوي بين النماذج.
- **اشتراكاتك أو مفاتيح API أو نماذجك المحلية.** يشغّل Dodaios كل أداة CLI برمجية عبر ملفها التنفيذي الرسمي، محافظًا على أدواتها الأصلية ومهاراتها وخوادم MCP وجلسات تسجيل الدخول فيها. بدّل المزوّدين في منتصف السلسلة مع تسليم تلقائي للسياق (بما في ذلك التحويل الاحتياطي الاختياري عند حدود الاستخدام)، أو شغّل محليًا عبر نماذج [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) بوسم واضح يميّز المحلي عن السحابي.
- **فحص الفروقات، لا مجرد «نجحت جميع الاختبارات».** في المهام التي يفوّضها المساعد، يسجّل [التحقق من تشغيلات البرمجة](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) الإيداع (commit) وإصدار الـ CLI والفرق (diff)، ويفحص ما إذا كانت هناك فحوصات أُضعِفت أو حُذفت، ويجلب حالة فحوصات GitHub لذلك الإيداع قبل الدمج.
- **الصوت والهاتف والأجهزة البعيدة.** استخدم [الإملاء الصوتي](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md) مع التعرف المحلي الاختياري على الكلام دون اتصال (NVIDIA Parakeet)، أو أقرن هاتفك برمز QR مع [تطبيق الويب للهاتف](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) للموافقة على الأوامر ومتابعة التقدم أثناء التنقل، أو انقل العمل غير المودَع عبر SSH باستخدام [تسليم الجلسة](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md).

## يعمل مع

| الفئة | مدعوم مباشرة |
| --- | --- |
| **أدوات CLI للبرمجة (10)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(يشغّل Claude Code)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **مزوّدو النماذج (11)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(محلي وسحابي)*, خوادم محلية متوافقة مع OpenAI |

تضم مساحة العمل نفسها أيضًا المستندات والعروض التقديمية والجداول والألواح البيضاء ([العُقد / nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md))، وأتمتة المتصفح، وضبط الموجهات والتوجيه القائم على القياس ([التعلّم](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)). راجع [جولة الميزات](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md) الكاملة.

## البدء السريع

1. **شغّل Dodaios** من قائمة التطبيقات أو نفّذ `dodaios` في الطرفية.
2. **صِل نموذجًا وأداة CLI للبرمجة** في [الإعداد عند التشغيل الأول](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md). أضف مفتاح API، أو سجّل الدخول في أداة CLI موجودة (`claude`، `codex`، إلخ)، أو اختر نموذج Ollama محليًا.
3. **افتح مستودعًا موثوقًا وأعطه مهمة حقيقية** — أو انقر على **Try safe playground repo** لتشغيل **Dodaios Playground**، وهو مستودع تجريبي محلي دون اتصال بنقرة واحدة يتضمّن اختبارًا فاشلًا لتجربة أولى خالية من المخاطر دون ربط شيفرتك الخاصة. ولتجربة للقراءة فقط على مستودع قائم، اختر وضع **Plan** واطلب من المساعد تتبّع خطأ أو مراجعة فرع مفتوح دون تعديل أي ملفات.

## معلومات مفيدة

**هل تعيدون بيع الرموز (tokens) أو تطلبون إنشاء حساب؟**  
لا. Dodaios مجاني ومفتوح المصدر بموجب رخصة Apache 2.0، دون حساب Dodaios ودون فئة مدفوعة. يشغّل الملف التنفيذي الرسمي لكل أداة CLI باستخدام الخطط أو مفاتيح API أو النماذج المحلية التي تملكها أصلًا. يخضع استخدامك لكل مزوّد لشروط ذلك المزوّد.

**ما الذي يبقى محليًا وما الذي يغادر حاسوبي؟**  
تبقى المحادثات والذاكرة والمستندات/العروض/الجداول/الألواح البيضاء (العُقد) وسجلات التشغيل والإعدادات كملفات على حاسوبك ([البيانات المحلية والخصوصية](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)). تتلقى النماذج السحابية والنسخ الصوتي البعيد وأدوات CLI المتصلة السياق اللازم لدورها في الطلب فقط. وتستخدم تسجيلات الدخول الاختيارية إلى Google وSlack وFigma خدمة رموز OAuth الخاصة بالمشروع. ويعمل الاستدلال بالكامل دون اتصال مع نموذج Ollama مُنزّل والتعرف المحلي على الكلام.

**ما الذي يمنع المساعد أو أداة CLI من تنفيذ إجراء مدمّر؟**  
تبدأ المحادثات التفاعلية الجديدة في وضع [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) (تنتظر التعديلات وأوامر الصدفة والإجراءات عالية الخطورة مثل المال وبيانات الاعتماد والحذف الدائم والتواصل الأول موافقتك)، كما تبدأ سلاسل البرمجة الجديدة التي تفتحها افتراضيًا في وضع موافقة آمن أو ضمن بيئة معزولة (وتحتفظ أدوات CLI التي لا تملك وضع سؤال بسياستها الخاصة)، مع التبديل بنقرة واحدة إلى **Auto** أو **Bypass permissions**. أما الصوت وأتمتة الخلفية/Society والمحادثات المنشأة في الإصدار 7.4.0 أو ما قبله فتستخدم **Bypass permissions**، حيث لا يتوقف شيء تقريبًا (تظل المدفوعات وإجراءات المسؤول والأوامر التي قد تمحو ملفاتك أو تقرأ كلمات المرور المحفوظة وأول رسالة إلى شخص جديد تطلب الموافقة)؛ كما تُفتح سلاسل البرمجة التي يفوّضها المساعد بصلاحيات كاملة حتى تقوم بتقييدها من داخل السلسلة. وتُرفض الإجراءات المحظورة في كل الأوضاع، وتحتفظ كل أداة CLI بـ[إعدادات الأذونات](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md) الخاصة بها.

**ما الذي لا يزال قيد التطوير؟**  
Dodaios في مرحلة بيتا نشطة. مثبّتات Windows غير موقّعة رقميًا بعد لذا يعرض SmartScreen تحذيرًا عند التشغيل الأول، ولدى macOS وLinux عمليات تحقق حية موثقة أقل من Windows 11، ويعتمد استدعاء المحادثات الطويلة على التلخيص وقد يفوّت صياغات قديمة، ولا تخضع للتحقق من الفروقات إلا التشغيلات التي يفوّضها المساعد.

## التوثيق

| أريد أن… | الدليل |
| --- | --- |
| أوصّل الاشتراكات أو المفاتيح أو Ollama | [المزوّدون ومفاتيح API](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [النماذج المحلية](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| أشغّل سلاسل برمجة متوازية أو متعددة النماذج | [السلاسل ومساحات العمل](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| أتفحّص التكليفات والاستدعاء والتحقق | [تكليفات الوكلاء](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [استدعاء المحادثة](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [التحقق](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| أستخدم الصوت أو الهاتف أو التسليم عبر SSH | [الصوت](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [رفيق الهاتف](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [تسليم الجلسة](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| أراجع أوامر CLI أو الأمان أو الحلول | [مرجع CLI](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [استكشاف الأخطاء وإصلاحها](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [الأمان](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## التطوير

لتشغيل حزمة الاختبارات من المصدر، ثبّت Git وPython 3.11–3.14 و[uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[دليل المساهمة](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [الإبلاغ عن خطأ](https://github.com/Dodaios/Dodaios/issues/new/choose) · [المناقشات](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## المساهمون

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## الترخيص

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · سابقًا *Personal Jarvis* ([ملاحظة تغيير الاسم](https://dodaios.ai/renamed/)).
