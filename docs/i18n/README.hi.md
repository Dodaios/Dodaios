<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Dodaios लोगो">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">अपने कोडिंग एजेंट्स को हाथ से संभालना बंद करें।</h3>

<p align="center">
  <strong>Dodaios</strong> एक ओपन-सोर्स डेस्कटॉप ऐप (Windows, macOS, Linux) है जो आपके कोडिंग एजेंट्स के ऊपर एक पर्सनल असिस्टेंट देता है।<br>
  टेक्स्ट या वॉइस से बताएं कि आपको क्या चाहिए। असिस्टेंट प्रोजेक्ट के पुराने निर्णय निकालता है, आपके अपने प्लान, API कीज़ या लोकल मॉडल पर Claude Code, Codex, Cursor CLI और OpenCode के लिए रिपॉज़िटरी-आधारित ब्रीफ़ लिखता है, उन्हें समानांतर चलाता है और नतीजे एक ही चैट में वापस लाता है।
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="नवीनतम रिलीज़"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Apache 2.0 लाइसेंस"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows, macOS और Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Discord समुदाय"></a>
</p>

<p align="center">
  <a href="#इंस्टॉल"><strong>इंस्टॉल</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">डाउनलोड</a> · <a href="#dodaios-क्यों">Dodaios क्यों</a> · <a href="#डॉक्यूमेंटेशन">डॉक्यूमेंटेशन</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">वेबसाइट</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <strong>हिन्दी</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![Dodaios डेस्कटॉप ऐप में स्क्रिप्टेड वॉकथ्रू: असिस्टेंट दस रनर्स में स्पीड मोड की जांच के लिए अलग ब्रांच पर GPT-6.3 Astra कोडिंग थ्रेड को रिपॉज़िटरी-आधारित ब्रीफ़ भेजता है, इनलाइन रिप्लाई कोट्स के लिए समानांतर Gemini 4 Neon एजेंट शुरू करता है और दोनों सारांश मुख्य चैट में वापस लाता है।](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Dodaios डेस्कटॉप ऐप में स्क्रिप्टेड वॉकथ्रू: एक असिस्टेंट दो समानांतर कोडिंग एजेंट्स (यहाँ GPT-6.3 Astra और Gemini 4 Neon) को अलग-अलग कार्य सौंपता है, तैयार ब्रीफ़ और टेस्ट रन देखने के लिए लाइव कोडिंग थ्रेड खोलता है और दोनों परिणाम मुख्य चैट में रिपोर्ट करता है।</sub>
</p>

## इंस्टॉल

केवल आधिकारिक स्रोत: github.com/Dodaios/Dodaios और dodaios.ai — Apache 2.0, मुफ़्त, कोई पेड टियर नहीं, कोई टोकन नहीं।

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**सीधे इंस्टॉलर:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[इंस्टॉलर सोर्स](https://github.com/Dodaios/Dodaios/tree/main/install) · [मैनुअल सेटअप](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [डाउनलोड सत्यापित करें (`SHA256SUMS` और `gh attestation verify`)](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [हेडलेस Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

अपने ऐप्लिकेशन मेनू से Dodaios खोलें या टर्मिनल से डेस्कटॉप ऐप लॉन्च करें:

```sh
dodaios
```

64-बिट [Windows, macOS, या glibc-आधारित Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) का समर्थन करता है। Python 3.11–3.14 (और Windows पर MinGit) न होने पर इंस्टॉल स्क्रिप्ट अपने आप एक अलग कॉपी डाउनलोड कर लेती हैं; macOS डेस्कटॉप लॉन्चर के लिए Xcode Command Line Tools आवश्यक हैं। Windows इंस्टॉलर अभी कोड-साइन नहीं हैं ([कोड-साइनिंग नीति](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md))।

## Dodaios क्यों

पांच कोडिंग-एजेंट टैब साथ-साथ चलाने पर भी आप ही फुल-टाइम प्रोजेक्ट मैनेजर बने रहते हैं: कल के फैसले दोहराना, हाथ से प्रॉम्प्ट लिखना, विंडो बदलना और यह जांचना कि हर टूल ने अपने बदलाव को सच में टेस्ट किया भी या नहीं।

Dodaios आपके कोडिंग टूल्स से एक स्तर ऊपर काम करता है और पूरा Agentic IDE चैट के ठीक साथ रखता है।

- **एक असिस्टेंट जो याद रखता है, स्पष्ट करता है और सौंपता है।** टेक्स्ट या वॉइस से बदलाव बताएं। असिस्टेंट अपने [बातचीत लॉग](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) से प्रोजेक्ट के पिछले निर्णय ढूंढता है, आवश्यकताएं अस्पष्ट होने पर सटीक सवाल पूछता है, वास्तविक फ़ाइल पाथ और टेस्ट कमांड के साथ [रिपॉज़िटरी-आधारित ब्रीफ़](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) लिखता है, आपके कोडिंग टूल्स को काम सौंपता है और उसी थ्रेड में नतीजे बताता है।
- **उसी विंडो में पूरा Agentic IDE।** किसी भी सौंपे गए कार्य पर क्लिक करके उसका लाइव [कोडिंग थ्रेड](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) देखें, एक साथ चार थ्रेड तक की तुलना करें, diff पढ़ें, टर्मिनल ग्रिड में टेस्ट चलाएं, Git worktrees में बदलाव अलग रखें, या [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md) में पुल रिक्वेस्ट रिव्यू करें। व्यू बदलने से चलता हुआ टूल कभी नहीं रुकता।
- **मल्टी-मॉडल Team Threads।** एक [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) में अलग-अलग मॉडल परिवारों के 2–8 कोडिंग एजेंट्स को एक ही प्रॉम्प्ट दें। ऐप-स्तरीय कोऑर्डिनेटर स्वतंत्र योजनाएं, आपसी समीक्षा, साझा मास्टर प्लान, कार्यान्वयन और क्रॉस-मॉडल रिव्यू तब तक चलाता है जब तक हर रिव्यूअर स्पष्ट मंज़ूरी न दे दे—मॉडल्स के बीच मैनुअल कॉपी-पेस्ट के बिना।
- **आपके सब्सक्रिप्शन, API कीज़ या लोकल मॉडल।** Dodaios हर कोडिंग CLI को उसकी आधिकारिक बाइनरी से चलाता है, जिससे उसके नेटिव टूल्स, स्किल्स, MCP सर्वर और लॉगिन सुरक्षित रहते हैं। ऑटोमैटिक कॉन्टेक्स्ट हैंडओवर के साथ थ्रेड के बीच में प्रोवाइडर बदलें (रेट लिमिट पर वैकल्पिक फ़ेलओवर सहित), या लोकल बनाम क्लाउड के स्पष्ट लेबल के साथ [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) मॉडल स्थानीय रूप से चलाएं।
- **सिर्फ़ "सभी टेस्ट पास हुए" नहीं, असली diff जांच।** असिस्टेंट द्वारा सौंपे गए रन के लिए, [कोडिंग-रन सत्यापन](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) कमिट, CLI वर्ज़न और diff रिकॉर्ड करता है, कमज़ोर या हटाई गई जांचों को स्कैन करता है, और मर्ज से पहले उस कमिट की GitHub चेक स्थिति लाता है।
- **वॉइस, फ़ोन और रिमोट मशीनें।** वैकल्पिक ऑफ़लाइन लोकल स्पीच रिकग्निशन (NVIDIA Parakeet) के साथ [डिक्टेट करें](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md), चलते-फिरते कमांड मंज़ूर करने और प्रगति देखने के लिए QR कोड से अपने फ़ोन को [मोबाइल वेब ऐप](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) से जोड़ें, या [सेशन हैंडऑफ़](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) से अनकमिटेड काम SSH के ज़रिए सौंपें।

## किसके साथ काम करता है

| श्रेणी | डिफ़ॉल्ट रूप से समर्थित |
| --- | --- |
| **कोडिंग CLIs (10)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(Claude Code चलाता है)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **मॉडल प्रोवाइडर (11)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(लोकल और क्लाउड)*, लोकल OpenAI-संगत सर्वर |

इसी वर्कस्पेस में दस्तावेज़, प्रेज़ेंटेशन, शीट्स और व्हाइटबोर्ड ([नोड्स / nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)), ब्राउज़र ऑटोमेशन, तथा मापन-आधारित प्रॉम्प्ट और राउटिंग ट्यूनिंग ([लर्निंग](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)) भी शामिल हैं। पूरा [फ़ीचर टूर](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md) देखें।

## त्वरित शुरुआत

1. अपने ऐप्लिकेशन मेनू से **Dodaios लॉन्च करें** या टर्मिनल में `dodaios` चलाएं।
2. [प्रथम-रन सेटअप](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md) में **एक मॉडल और एक कोडिंग CLI जोड़ें**। API की जोड़ें, किसी मौजूदा CLI (`claude`, `codex`, आदि) में साइन इन करें, या लोकल Ollama मॉडल चुनें।
3. **कोई विश्वसनीय रिपॉज़िटरी खोलें और उसे एक वास्तविक काम दें** — या अपना कोड जोड़े बिना जोखिम-मुक्त पहले अनुभव के लिए **Try safe playground repo** पर क्लिक करके **Dodaios Playground** लॉन्च करें, जो एक फ़ेल होने वाले टेस्ट के साथ वन-क्लिक ऑफ़लाइन सैंपल रिपॉज़िटरी है। किसी मौजूदा रिपॉज़िटरी पर केवल-पढ़ने वाले रन के लिए **Plan** मोड चुनें और असिस्टेंट से फ़ाइलें संपादित किए बिना किसी बग का पता लगाने या किसी ओपन ब्रांच की समीक्षा करने को कहें।

## जानने योग्य बातें

**क्या आप टोकन रीसेल करते हैं या अकाउंट अनिवार्य है?**  
नहीं। Dodaios Apache 2.0 के अंतर्गत मुफ़्त और ओपन सोर्स है—न कोई Dodaios अकाउंट है और न कोई पेड टियर। यह आपके पास पहले से मौजूद प्लान, API कीज़ या लोकल मॉडल का उपयोग करके हर कोडिंग CLI की आधिकारिक बाइनरी चलाता है। प्रत्येक प्रोवाइडर का उपयोग उसी प्रोवाइडर की शर्तों के अधीन होता है।

**क्या लोकल रहता है और क्या मेरे कंप्यूटर से बाहर जाता है?**  
चैट, मेमोरी, दस्तावेज़/प्रेज़ेंटेशन/शीट्स/व्हाइटबोर्ड (नोड्स), रन रिकॉर्ड और सेटिंग्स आपके कंप्यूटर पर फ़ाइलों के रूप में रहते हैं ([लोकल डेटा और गोपनीयता](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md))। क्लाउड मॉडल, रिमोट ट्रांसक्रिप्शन और जुड़े हुए CLIs को केवल अनुरोध के अपने हिस्से के लिए आवश्यक संदर्भ मिलता है। वैकल्पिक Google, Slack और Figma साइन-इन प्रोजेक्ट की OAuth टोकन सेवा का उपयोग करते हैं। डाउनलोड किए गए Ollama मॉडल और लोकल स्पीच रिकग्निशन के साथ पूरी तरह ऑफ़लाइन इंफ़रेंस चलता है।

**असिस्टेंट या कोडिंग CLI को कुछ नुकसानदेह करने से क्या रोकता है?**  
नई इंटरैक्टिव चैट [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) में शुरू होती हैं (संपादन, शेल कमांड और पैसे, क्रेडेंशियल, स्थायी विलोपन व पहले संपर्क जैसी उच्च-जोखिम वाली कार्रवाइयाँ आपकी मंज़ूरी का इंतज़ार करती हैं), और आपके द्वारा खोले गए नए कोडिंग थ्रेड भी डिफ़ॉल्ट रूप से सुरक्षित अनुमोदन या सैंडबॉक्स मोड में शुरू होते हैं (जिन CLIs में पूछने का मोड नहीं है, वे अपनी नीति पर चलते हैं), जहाँ एक क्लिक में **Auto** या **Bypass permissions** पर बदला जा सकता है। वॉइस, बैकग्राउंड/Society ऑटोमेशन और 7.4.0 या उससे पहले की चैट **Bypass permissions** का उपयोग करती हैं, जहाँ लगभग कुछ नहीं रुकता (भुगतान, एडमिनिस्ट्रेटर कार्रवाइयाँ, आपकी फ़ाइलें मिटाने या सहेजे गए पासवर्ड पढ़ने वाले कमांड और किसी नए व्यक्ति को पहला संदेश अब भी अनुमति माँगते हैं); असिस्टेंट द्वारा सौंपे गए कोडिंग थ्रेड भी तब तक पूर्ण एक्सेस के साथ खुलते हैं जब तक आप उन्हें थ्रेड में कम न करें। ब्लॉक की गई कार्रवाइयाँ हर मोड में अस्वीकार होती हैं, और प्रत्येक कोडिंग CLI अपनी स्वयं की [अनुमति सेटिंग्स](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md) बनाए रखता है।

**अभी क्या अधूरा या कच्चा है?**  
Dodaios सक्रिय बीटा में है। Windows इंस्टॉलर अभी कोड-साइन नहीं हैं इसलिए पहली बार चलाने पर SmartScreen चेतावनी दिखाता है, macOS और Linux पर Windows 11 की तुलना में दर्ज की गई लाइव जाँचें कम हैं, लंबी बातचीत की याददाश्त सारांश पर निर्भर करती है और पुरानी शब्दावली छूट सकती है, और केवल असिस्टेंट द्वारा सौंपे गए रन ही diff सत्यापन से गुज़रते हैं।

## डॉक्यूमेंटेशन

| मुझे चाहिए… | गाइड |
| --- | --- |
| सब्सक्रिप्शन, कीज़ या Ollama जोड़ना | [प्रोवाइडर और API कीज़](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [लोकल मॉडल](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| समानांतर या मल्टी-मॉडल कोडिंग थ्रेड चलाना | [थ्रेड्स और वर्कस्पेस](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| ब्रीफ़, रिकॉल और सत्यापन देखना | [एजेंट ब्रीफ़](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [बातचीत रिकॉल](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [सत्यापन](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| वॉइस, फ़ोन या SSH हैंडऑफ़ इस्तेमाल करना | [वॉइस](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [मोबाइल कंपैनियन](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [सेशन हैंडऑफ़](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| CLI कमांड, सुरक्षा या समाधान देखना | [CLI संदर्भ](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [समस्या निवारण](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [सुरक्षा](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## डेवलपमेंट

सोर्स से टेस्ट सूट चलाने के लिए Git, Python 3.11–3.14 और [uv](https://docs.astral.sh/uv/) इंस्टॉल करें:

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[योगदान गाइड](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [बग रिपोर्ट करें](https://github.com/Dodaios/Dodaios/issues/new/choose) · [चर्चाएं](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## योगदानकर्ता

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## लाइसेंस

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · पहले *Personal Jarvis* ([नाम बदलने का नोट](https://dodaios.ai/renamed/))।
