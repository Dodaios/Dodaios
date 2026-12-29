<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Dodaios লোগো">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">আপনার কোডিং এজেন্টগুলো হাতে ধরে পরিচালনা করা বন্ধ করুন।</h3>

<p align="center">
  <strong>Dodaios</strong> একটি ওপেন-সোর্স ডেস্কটপ অ্যাপ (Windows, macOS, Linux), যা আপনার কোডিং এজেন্টগুলোর ওপরে একজন ব্যক্তিগত অ্যাসিস্ট্যান্ট দেয়।<br>
  টেক্সট বা ভয়েসে কী প্রয়োজন তা বলুন। অ্যাসিস্ট্যান্ট প্রকল্পের আগের সিদ্ধান্তগুলো খুঁজে আনে, আপনার নিজস্ব প্ল্যান, কী বা লোকাল মডেলে Claude Code, Codex, Cursor CLI ও OpenCode-এর জন্য রিপোজিটরি-ভিত্তিক ব্রিফ তৈরি করে, সেগুলো সমান্তরালে চালায় এবং ফলাফলগুলো এক চ্যাটে ফিরিয়ে আনে।
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="সর্বশেষ রিলিজ"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Apache 2.0 লাইসেন্স"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows, macOS এবং Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Discord কমিউনিটি"></a>
</p>

<p align="center">
  <a href="#ইনস্টল"><strong>ইনস্টল</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">ডাউনলোড</a> · <a href="#কেন-dodaios">কেন Dodaios</a> · <a href="#ডকুমেন্টেশন">ডকুমেন্টেশন</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">ওয়েবসাইট</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <strong>বাংলা</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![Dodaios ডেস্কটপ অ্যাপে স্ক্রিপ্টেড ওয়াকথ্রু: অ্যাসিস্ট্যান্ট দশটি রানারে স্পিড মোড যাচাই করতে নিজস্ব ব্রাঞ্চে থাকা GPT-6.3 Astra কোডিং থ্রেডে রিপোজিটরি-ভিত্তিক ব্রিফ পাঠায়, ইনলাইন রিপ্লাই কোটের জন্য সমান্তরালে Gemini 4 Neon এজেন্ট চালু করে এবং উভয় সারসংক্ষেপ মূল চ্যাটে ফিরিয়ে আনে।](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Dodaios ডেস্কটপ অ্যাপে স্ক্রিপ্টেড ওয়াকথ্রু: একজন অ্যাসিস্ট্যান্ট সমান্তরাল দুটি কোডিং এজেন্টকে (এখানে GPT-6.3 Astra ও Gemini 4 Neon) আলাদা দুটি কাজের নির্দেশ দেয়, তৈরি হওয়া ব্রিফ ও টেস্ট রান দেখতে একটি লাইভ কোডিং থ্রেড খোলে এবং উভয় ফলাফল মূল চ্যাটে রিপোর্ট করে।</sub>
</p>

## ইনস্টল

শুধুমাত্র অফিসিয়াল উৎস: github.com/Dodaios/Dodaios এবং dodaios.ai — Apache 2.0, বিনামূল্যে, কোনো পেইড টিয়ার নেই, কোনো টোকেন নেই।

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**সরাসরি ইনস্টলার:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[ইনস্টলার সোর্স](https://github.com/Dodaios/Dodaios/tree/main/install) · [ম্যানুয়াল সেটআপ](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [ডাউনলোড যাচাই (`SHA256SUMS` ও `gh attestation verify`)](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [হেডলেস Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

আপনার অ্যাপ্লিকেশন মেনু থেকে Dodaios খুলুন অথবা টার্মিনাল থেকে ডেস্কটপ অ্যাপ চালু করুন:

```sh
dodaios
```

৬৪-বিট [Windows, macOS বা glibc-ভিত্তিক Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) সমর্থন করে। Python 3.11–3.14 (এবং Windows-এ MinGit) না থাকলে ইনস্টল স্ক্রিপ্টগুলো স্বয়ংক্রিয়ভাবে আলাদা কপি ডাউনলোড করে নেয়; macOS ডেস্কটপ লঞ্চারের জন্য Xcode Command Line Tools প্রয়োজন। Windows ইনস্টলারগুলো এখনো কোড-সাইন করা নয় ([কোড-সাইনিং নীতি](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md))।

## কেন Dodaios

পাশাপাশি পাঁচটি কোডিং-এজেন্ট ট্যাব চালালেও আপনাকেই পূর্ণ-সময়ের প্রজেক্ট ম্যানেজার হয়ে থাকতে হয়: গতকালের সিদ্ধান্ত আবার বলা, হাতে প্রম্পট লেখা, উইন্ডো বদলানো, আর প্রতিটি টুল আসলেই নিজের পরিবর্তন পরীক্ষা করেছে কি না তা যাচাই করা।

Dodaios আপনার কোডিং টুলগুলোর এক স্তর ওপরে বসে এবং সম্পূর্ণ Agentic IDE-কে চ্যাটের ঠিক পাশেই রাখে।

- **একজন অ্যাসিস্ট্যান্ট যে মনে রাখে, স্পষ্ট করে এবং দায়িত্ব ভাগ করে দেয়।** টেক্সট বা ভয়েসে পরিবর্তনটি বর্ণনা করুন। অ্যাসিস্ট্যান্ট তার [কথোপকথন লগ](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) থেকে প্রকল্পের আগের সিদ্ধান্ত খুঁজে আনে, চাহিদা অস্পষ্ট হলে সুনির্দিষ্ট প্রশ্ন করে, প্রকৃত ফাইল পাথ ও টেস্ট কমান্ডসহ [রিপোজিটরি-ভিত্তিক ব্রিফ](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) লিখে আপনার কোডিং টুলগুলোকে কাজ দেয় এবং একই থ্রেডে ফলাফল জানায়।
- **একই উইন্ডোতে সম্পূর্ণ Agentic IDE।** যেকোনো অর্পিত কাজে ক্লিক করে এর লাইভ [কোডিং থ্রেড](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) দেখুন, পাশাপাশি চারটি পর্যন্ত থ্রেড তুলনা করুন, diff পড়ুন, টার্মিনাল গ্রিডে টেস্ট চালান, Git worktrees-এ পরিবর্তন আলাদা রাখুন, অথবা [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md)-এ পুল রিকোয়েস্ট রিভিউ করুন। ভিউ বদলালেও চলমান কোনো টুল থামে না।
- **মাল্টি-মডেল Team Threads।** একটি [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md)-এ বিভিন্ন মডেল পরিবারের ২–৮টি কোডিং এজেন্টকে একটি প্রম্পট দিন। অ্যাপ-স্তরের সমন্বয়কারী স্বতন্ত্র পরিকল্পনা, পারস্পরিক পর্যালোচনা, যৌথ মাস্টার প্ল্যান, বাস্তবায়ন এবং প্রতিটি রিভিউয়ারের স্পষ্ট অনুমোদন না মেলা পর্যন্ত ক্রস-মডেল রিভিউ পরিচালনা করে—মডেলগুলোর মধ্যে হাতে কপি-পেস্ট ছাড়াই।
- **আপনার সাবস্ক্রিপশন, API কী বা লোকাল মডেল।** Dodaios প্রতিটি কোডিং CLI-কে তার নিজস্ব অফিসিয়াল বাইনারি দিয়ে চালায়, ফলে এর নেটিভ টুল, স্কিল, MCP সার্ভার এবং লগইন অটুট থাকে। স্বয়ংক্রিয় কনটেক্সট হ্যান্ডওভারসহ থ্রেডের মাঝেই প্রোভাইডার বদলান (রেট লিমিটে ঐচ্ছিক ফেইলওভারসহ), অথবা লোকাল বনাম ক্লাউডের স্পষ্ট লেবেলসহ [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) মডেল স্থানীয়ভাবে চালান।
- **শুধু "সব টেস্ট পাস করেছে" নয়, প্রকৃত diff যাচাই।** অ্যাসিস্ট্যান্টের অর্পিত রানের জন্য, [কোডিং-রান যাচাইকরণ](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) কমিট, CLI সংস্করণ ও diff নথিভুক্ত করে, দুর্বল করা বা মুছে ফেলা চেক স্ক্যান করে এবং মার্জ করার আগে সেই কমিটের GitHub চেক স্ট্যাটাস সংগ্রহ করে।
- **ভয়েস, ফোন এবং দূরবর্তী মেশিন।** ঐচ্ছিক অফলাইন লোকাল স্পিচ রিকগনিশন (NVIDIA Parakeet) দিয়ে [ডিক্টেট করুন](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md), চলার পথে কমান্ড অনুমোদন ও অগ্রগতি দেখতে QR কোড দিয়ে আপনার ফোনকে [মোবাইল ওয়েব অ্যাপের](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) সাথে যুক্ত করুন, অথবা [সেশন হ্যান্ডঅফ](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) দিয়ে আনকমিটেড কাজ SSH-এর মাধ্যমে স্থানান্তর করুন।

## যাদের সাথে কাজ করে

| বিভাগ | সরাসরি সমর্থিত |
| --- | --- |
| **কোডিং CLIs (১০)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(Claude Code চালায়)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **মডেল প্রোভাইডার (১১)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(লোকাল ও ক্লাউড)*, লোকাল OpenAI-সামঞ্জস্যপূর্ণ সার্ভার |

একই ওয়ার্কস্পেসে ডকুমেন্ট, স্লাইড, শিট ও হোয়াইটবোর্ড ([নোড / nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)), ব্রাউজার অটোমেশন এবং পরিমাপভিত্তিক প্রম্পট ও রাউটিং টিউনিং ([লার্নিং](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)) অন্তর্ভুক্ত রয়েছে। সম্পূর্ণ [ফিচার ট্যুর](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md) দেখুন।

## দ্রুত শুরু

1. আপনার অ্যাপ্লিকেশন মেনু থেকে **Dodaios চালু করুন** অথবা টার্মিনালে `dodaios` রান করুন।
2. [প্রথমবারের সেটআপে](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md) **একটি মডেল ও একটি কোডিং CLI সংযুক্ত করুন**। API কী যোগ করুন, বিদ্যমান কোনো CLI-এ (`claude`, `codex`, ইত্যাদি) সাইন ইন করুন, অথবা লোকাল Ollama মডেল বেছে নিন।
3. **একটি বিশ্বস্ত রিপোজিটরি খুলুন এবং বাস্তব একটি কাজ দিন** — অথবা নিজের কোড যুক্ত না করেই ঝুঁকিমুক্ত প্রথম পরীক্ষার জন্য **Try safe playground repo**-এ ক্লিক করে **Dodaios Playground** চালু করুন; এটি একটি ব্যর্থ টেস্টসহ এক-ক্লিক অফলাইন নমুনা রিপোজিটরি। বিদ্যমান কোনো রিপোজিটরিতে শুধু-পড়ার পরীক্ষার জন্য **Plan** মোড বেছে নিন এবং ফাইল সম্পাদনা না করেই কোনো বাগ খুঁজে বের করতে বা খোলা ব্রাঞ্চ রিভিউ করতে বলুন।

## জেনে রাখা ভালো

**আপনারা কি টোকেন রিসেল করেন বা অ্যাকাউন্ট লাগে?**  
না। Dodaios Apache 2.0 লাইসেন্সের অধীনে বিনামূল্যে ও ওপেন সোর্স; কোনো Dodaios অ্যাকাউন্ট বা পেইড টিয়ার নেই। এটি আপনার আগে থেকেই থাকা প্ল্যান, API কী বা লোকাল মডেল ব্যবহার করে প্রতিটি কোডিং CLI-এর অফিসিয়াল বাইনারি চালায়। প্রতিটি প্রোভাইডারের ব্যবহার সেই প্রোভাইডারের শর্তাবলি মেনে চলে।

**কী লোকাল থাকে আর কী আমার কম্পিউটারের বাইরে যায়?**  
চ্যাট, মেমরি, ডকুমেন্ট/স্লাইড/শিট/হোয়াইটবোর্ড (নোড), রান রেকর্ড এবং সেটিংস আপনার কম্পিউটারেই ফাইল হিসেবে থাকে ([লোকাল ডেটা ও গোপনীয়তা](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md))। ক্লাউড মডেল, রিমোট ট্রান্সক্রিপশন এবং সংযুক্ত CLI-গুলো অনুরোধের নিজস্ব অংশের জন্য প্রয়োজনীয় কনটেক্সট পায়। ঐচ্ছিক Google, Slack এবং Figma সাইন-ইন প্রকল্পের OAuth টোকেন পরিষেবা ব্যবহার করে। ডাউনলোড করা Ollama মডেল ও লোকাল স্পিচ রিকগনিশন থাকলে সম্পূর্ণ অফলাইন ইনফারেন্স চলে।

**অ্যাসিস্ট্যান্ট বা কোডিং CLI-কে ক্ষতিকর কিছু করা থেকে কী আটকায়?**  
নতুন ইন্টারঅ্যাক্টিভ চ্যাট [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) মোডে শুরু হয় (সম্পাদনা, শেল কমান্ড এবং অর্থ, ক্রেডেনশিয়াল, স্থায়ী মুছে ফেলা ও প্রথম যোগাযোগের মতো উচ্চ-ঝুঁকির কাজ আপনার অনুমোদনের জন্য অপেক্ষা করে), আর আপনি নিজে যে নতুন কোডিং থ্রেড খোলেন সেগুলোও ডিফল্টভাবে নিরাপদ অনুমোদন বা স্যান্ডবক্স মোডে শুরু হয় (যেসব CLI-তে জিজ্ঞাসার মোড নেই সেগুলো নিজস্ব নীতি বজায় রাখে), যেখানে এক ক্লিকে **Auto** বা **Bypass permissions**-এ যাওয়া যায়। ভয়েস, ব্যাকগ্রাউন্ড/Society অটোমেশন এবং 7.4.0 বা তার আগের চ্যাটগুলো **Bypass permissions** ব্যবহার করে, যেখানে প্রায় কিছুই থামে না (পেমেন্ট, অ্যাডমিনিস্ট্রেটর কাজ, আপনার ফাইল মুছে ফেলতে বা সংরক্ষিত পাসওয়ার্ড পড়তে পারে এমন কমান্ড এবং নতুন কাউকে প্রথম বার্তা তখনও অনুমতি চায়); অ্যাসিস্ট্যান্টের অর্পিত কোডিং থ্রেডগুলোও থ্রেডের ভেতরে কমানো না পর্যন্ত পূর্ণ অ্যাক্সেসে খোলে। ব্লক করা কাজ সব মোডেই প্রত্যাখ্যাত হয় এবং প্রতিটি কোডিং CLI নিজস্ব [অনুমতি সেটিংস](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md) বজায় রাখে।

**এখনো কোন দিকগুলো অসম্পূর্ণ?**  
Dodaios সক্রিয় বিটা পর্যায়ে আছে। Windows ইনস্টলারগুলো এখনো কোড-সাইন করা নয় বলে প্রথম চালুর সময় SmartScreen সতর্কতা দেখায়, macOS ও Linux-এ Windows 11-এর তুলনায় নথিভুক্ত সরাসরি যাচাই কম, দীর্ঘ কথোপকথনের স্মৃতিচারণ সারাংশের ওপর নির্ভর করে ফলে পুরোনো শব্দচয়ন বাদ পড়তে পারে, এবং শুধু অ্যাসিস্ট্যান্টের অর্পিত রানগুলোই diff যাচাইয়ের মধ্য দিয়ে যায়।

## ডকুমেন্টেশন

| আমি চাই… | গাইড |
| --- | --- |
| সাবস্ক্রিপশন, কী বা Ollama সংযুক্ত করতে | [প্রোভাইডার ও API কী](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [লোকাল মডেল](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| সমান্তরাল বা মাল্টি-মডেল কোডিং থ্রেড চালাতে | [থ্রেড ও ওয়ার্কস্পেস](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| ব্রিফ, রিকল ও যাচাইকরণ দেখতে | [এজেন্ট ব্রিফ](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [কথোপকথন রিকল](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [যাচাইকরণ](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| ভয়েস, ফোন বা SSH হ্যান্ডঅফ ব্যবহার করতে | [ভয়েস](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [মোবাইল কম্প্যানিয়ন](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [সেশন হ্যান্ডঅফ](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| CLI কমান্ড, নিরাপত্তা বা সমাধান দেখতে | [CLI রেফারেন্স](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [সমস্যা সমাধান](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [নিরাপত্তা](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## ডেভেলপমেন্ট

সোর্স থেকে টেস্ট স্যুট চালাতে Git, Python 3.11–3.14 এবং [uv](https://docs.astral.sh/uv/) ইনস্টল করুন:

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[অবদান নির্দেশিকা](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [বাগ রিপোর্ট করুন](https://github.com/Dodaios/Dodaios/issues/new/choose) · [আলোচনা](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## অবদানকারী

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## লাইসেন্স

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · পূর্বে *Personal Jarvis* ([নাম পরিবর্তনের নোট](https://dodaios.ai/renamed/))।
