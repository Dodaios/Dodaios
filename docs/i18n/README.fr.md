<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Logo Dodaios">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">Arrêtez de piloter vos agents de code à la main.</h3>

<p align="center">
  <strong>Dodaios</strong> est votre agent IA personnel et open source pour le développement logiciel.<br>
  Décrivez votre besoin par texte ou à la voix. Il retrouve les décisions passées du projet, rédige des briefs ancrés dans votre dépôt pour Claude Code, Codex, Cursor CLI et OpenCode avec vos propres abonnements, clés ou modèles locaux, les exécute en parallèle et rassemble les résultats dans un seul chat.
</p>

<p align="center">
  <a href="#installation"><strong>Installer</strong></a> ·
  <a href="https://github.com/Dodaios/Dodaios/releases/latest">Télécharger</a> ·
  <a href="#pourquoi-dodaios">Pourquoi Dodaios</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="https://discord.gg/x7USduHxbc">Discord</a> ·
  <a href="https://dodaios.ai/">Site web</a>
</p>

![Démo desktop de Dodaios : l'assistant charge Codex de vérifier les réglages de vitesse sur dix runners et Antigravity d'ajouter des citations de réponse en ligne, puis rassemble les deux résultats dans le même chat.](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Démonstration scénarisée dans l'application de bureau Dodaios : un seul assistant confie deux tâches distinctes à deux outils de code (vérification du mode rapide sur dix runners et citations de réponse en ligne) puis ramène les deux résultats dans le même chat.</sub>
</p>

## Installation

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**Installateurs directs :** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage)

[Code source de l'installateur](https://github.com/Dodaios/Dodaios/tree/main/install) · [Installation manuelle](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [Linux sans écran](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

Ouvrez Dodaios depuis votre menu d'applications ou lancez l'application de bureau depuis un terminal :

```sh
dodaios
```

Nécessite un système 64 bits sous [Windows, macOS (avec Xcode Command Line Tools) ou Linux basé sur glibc](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md), Python 3.11–3.14 et Git. Les installateurs Windows ne sont pas encore signés ([politique de signature de code](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

## Pourquoi Dodaios

Faire tourner cinq onglets d'agents de code côte à côte vous oblige quand même à jouer au chef de projet à plein temps : répéter les décisions de la veille, rédiger des prompts à la main, jongler entre les fenêtres et vérifier si chaque outil a réellement testé ce qu'il a modifié.

Dodaios se place une couche au-dessus de vos outils de code et garde l'Agentic IDE complet juste à côté du chat.

- **Un assistant qui se souvient, clarifie et délègue.** Décrivez une modification par texte ou à la voix. L'assistant recherche les décisions antérieures du projet dans son [journal de conversation](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md), pose une question ciblée lorsque les exigences sont ambiguës, rédige des [briefs ancrés dans le dépôt](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) avec de vrais chemins de fichiers et commandes de test, lance vos outils de code et vous rend compte dans le même fil.
- **Un Agentic IDE complet dans la même fenêtre.** Cliquez sur n'importe quelle tâche déléguée pour inspecter son [fil de code](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) en direct, comparer jusqu'à quatre fils côte à côte, lire les diffs, lancer des tests dans la grille de terminaux, isoler les modifications dans des worktrees Git ou relire des pull requests dans [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md). Changer de vue n'arrête jamais un outil en cours.
- **Team Threads multi-modèles.** Donnez un seul prompt à 2 à 8 agents de code issus de différentes familles de modèles dans un [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md). Un coordinateur applicatif orchestre des plans indépendants, des critiques mutuelles, un plan directeur commun, l'implémentation et une revue croisée entre modèles jusqu'à l'approbation explicite de chaque relecteur, sans aucun copier-coller manuel entre modèles.
- **Vos abonnements, clés API ou modèles locaux.** Dodaios pilote chaque CLI de code via son binaire officiel, en conservant ses outils natifs, skills, serveurs MCP et connexions. Changez de fournisseur en plein fil avec transfert automatique du contexte (y compris bascule optionnelle en cas de limite de débit), ou exécutez en local avec des modèles [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) clairement indiqués comme locaux ou cloud.
- **Vérification des diffs, pas seulement « tous les tests passent ».** Pour les exécutions déléguées par l'assistant, la [vérification des exécutions de code](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) enregistre le commit, la version du CLI et le diff, recherche les vérifications affaiblies ou supprimées et récupère le statut des checks GitHub de ce commit avant la fusion.
- **Voix, téléphone et machines distantes.** [Dictez](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md) avec la reconnaissance vocale locale hors ligne en option (NVIDIA Parakeet), associez votre téléphone par QR code avec l'[application web mobile](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) pour approuver des commandes et suivre l'avancement en déplacement, ou transférez du travail non commité via SSH avec le [transfert de session](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md).

## Compatible avec

| Catégorie | Pris en charge d'origine |
| --- | --- |
| **CLIs de code (10)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(exécute Claude Code)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **Fournisseurs de modèles (11)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(local et cloud)*, Serveurs locaux compatibles OpenAI |

Le même espace de travail inclut aussi des documents, présentations, feuilles de calcul et tableaux blancs ([nœuds / nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)), l'automatisation du navigateur ainsi que l'ajustement mesuré des prompts et du routage ([apprentissage](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)). Voir le [tour complet des fonctionnalités](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md).

## Démarrage rapide

1. **Lancez Dodaios** depuis votre menu d'applications ou exécutez `dodaios` dans un terminal.
2. **Connectez un modèle et un CLI de code** lors de la [configuration initiale](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md). Ajoutez une clé API, connectez-vous à un CLI existant (`claude`, `codex`, etc.) ou choisissez un modèle Ollama local.
3. **Ouvrez un dépôt de confiance et confiez-lui une vraie tâche.** Pour un premier essai en lecture seule, sélectionnez le mode **Plan** et demandez à l'assistant de remonter un bug ou d'examiner une branche ouverte sans modifier de fichiers.

## Bon à savoir

**Revendez-vous des tokens ou faut-il un compte ?**  
Non. Dodaios est gratuit et open source sous licence Apache 2.0, sans compte Dodaios ni offre payante. Il exécute le binaire officiel de chaque CLI de code en utilisant les abonnements, clés API ou modèles locaux que vous possédez déjà. Votre utilisation de chaque fournisseur reste soumise aux conditions de ce fournisseur.

**Qu'est-ce qui reste en local et qu'est-ce qui quitte mon ordinateur ?**  
Les chats, la mémoire, les documents/présentations/feuilles/tableaux blancs (nœuds), les historiques d'exécution et les réglages restent sous forme de fichiers sur votre ordinateur ([données locales et confidentialité](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)). Les modèles cloud, la transcription distante et les CLIs connectés reçoivent uniquement le contexte nécessaire à leur part de la requête. Les connexions facultatives à Google, Slack et Figma passent par le service de jetons OAuth du projet. L'inférence entièrement hors ligne fonctionne avec un modèle Ollama téléchargé et la reconnaissance vocale locale.

**Qu'est-ce qui empêche l'assistant ou un CLI de code de faire quelque chose de destructeur ?**  
Les nouveaux chats démarrent en mode [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) : les modifications, les commandes shell et les actions à haut risque (argent, identifiants, suppression définitive, premier contact) attendent votre accord. Dans la version 7.4.0 et les précédentes, ils démarraient en mode **Bypass permissions**, que la voix et le travail en arrière-plan utilisent toujours. Dans ce mode, presque rien ne s'interrompt : une confirmation reste demandée notamment pour les paiements, les actions d'administrateur, les commandes qui effaceraient vos fichiers ou liraient des mots de passe enregistrés, et le premier message à un nouveau contact. Les actions bloquées sont refusées dans tous les modes. Les fils de code que l'assistant ouvre pour vous s'exécutent avec un accès complet et ne demandent rien ; vous pouvez réduire cet accès dans le fil. Chaque CLI de code conserve ses propres [paramètres de permissions](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md).

**Qu'est-ce qui reste encore perfectible ?**  
Dodaios est en bêta active. Les installateurs Windows ne sont pas encore signés, donc SmartScreen affiche un avertissement au premier lancement ; macOS et Linux comptent moins de vérifications réelles consignées que Windows 11 ; le rappel dans les longues conversations s'appuie sur des résumés et peut manquer des formulations anciennes ; et seules les exécutions déléguées par l'assistant passent par la vérification des diffs.

## Documentation

| Je veux… | Guide |
| --- | --- |
| Connecter des abonnements, des clés ou Ollama | [Fournisseurs et clés API](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [Modèles locaux](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| Exécuter des fils de code parallèles ou multi-modèles | [Fils et espaces de travail](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| Inspecter les briefs, le rappel et la vérification | [Briefs d'agents](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [Rappel de conversation](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [Vérification](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| Utiliser la voix, le téléphone ou le transfert SSH | [Voix](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [Compagnon mobile](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [Transfert de session](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| Consulter les commandes CLI, la sécurité ou le dépannage | [Référence CLI](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [Dépannage](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [Sécurité](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

<details>
<summary>Autres langues</summary>

[English](https://github.com/Dodaios/Dodaios/blob/main/README.md) · [简体中文](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md) · [Español](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md) · [हिन्दी](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md) · [العربية](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md) · [বাংলা](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md) · [Português (Brasil)](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md) · [Русский](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md) · [Bahasa Indonesia](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md) · [日本語](https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md)

</details>

## Développement

Pour exécuter la suite de tests depuis les sources, installez Git, Python 3.11–3.14 et [uv](https://docs.astral.sh/uv/) :

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[Guide de contribution](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [Signaler un bug](https://github.com/Dodaios/Dodaios/issues/new/choose) · [Discussions](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## Contributeurs

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## Licence

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · Anciennement *Personal Jarvis* ([note sur le changement de nom](https://dodaios.ai/renamed/)).
