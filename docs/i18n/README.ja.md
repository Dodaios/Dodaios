<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Dodaios ロゴ">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">コーディングエージェントの手動管理をやめよう。</h3>

<p align="center">
  <strong>Dodaios</strong> は、あなたのコーディングエージェントの上にひとりのパーソナルアシスタントを備えた、オープンソースのデスクトップアプリ（Windows、macOS、Linux）です。<br>
  テキストや音声でやりたいことを伝えるだけ。アシスタントが過去のプロジェクト判断を引き出し、あなたのプラン・API キー・ローカルモデルを使って Claude Code、Codex、Cursor CLI、OpenCode 向けにリポジトリに根ざした指示書を作成し、並列で実行して結果をひとつのチャットにまとめます。
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="最新リリース"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Apache 2.0 ライセンス"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows、macOS、Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Discord コミュニティ"></a>
</p>

<p align="center">
  <a href="#インストール"><strong>インストール</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">ダウンロード</a> · <a href="#dodaios-を選ぶ理由">Dodaios を選ぶ理由</a> · <a href="#ドキュメント">ドキュメント</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">Web サイト</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.id.md">Bahasa Indonesia</a> · <strong>日本語</strong></sub>
</p>

![Dodaios デスクトップアプリでのスクリプトデモ：アシスタントが独自ブランチ上の GPT-6.3 Astra コーディングスレッドにリポジトリ根拠の指示書を送って 10 個のランナーの速度モードを調査し、並列で Gemini 4 Neon エージェントにインライン返信引用を任せ、両方の結果をメインチャットに持ち帰る様子。](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Dodaios デスクトップアプリでのスクリプトデモ：1 人のアシスタントが並列する 2 体のコーディングエージェント（ここでは GPT-6.3 Astra と Gemini 4 Neon）に別々のタスクを指示し、ライブのコーディングスレッドで生成された指示書とテスト実行を確認したうえで、両方の結果をメインチャットに報告します。</sub>
</p>

## インストール

公式配布元のみ：github.com/Dodaios/Dodaios および dodaios.ai — Apache 2.0、無料、有料プランなし、トークン販売なし。

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**直接インストーラー：** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[インストーラーのソース](https://github.com/Dodaios/Dodaios/tree/main/install) · [手動セットアップ](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [ダウンロードを検証（`SHA256SUMS` と `gh attestation verify`）](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [ヘッドレス Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

アプリケーションメニューから Dodaios を開くか、ターミナルからデスクトップアプリを起動します。

```sh
dodaios
```

64 ビットの [Windows、macOS、または glibc ベースの Linux](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) に対応しています。インストールスクリプトは、未導入の場合に独立した Python 3.11–3.14（Windows では MinGit も）を自動で取得します。macOS のデスクトップランチャーには Xcode Command Line Tools が必要です。Windows インストーラーはまだコード署名されていません（[コード署名ポリシー](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)）。

## Dodaios を選ぶ理由

コーディングエージェントのタブを 5 つ並べて動かしていても、結局あなたが専任のプロジェクトマネージャーになってしまいます。昨日の決定を繰り返し伝え、手作業でプロンプトを書き、ウィンドウを切り替え、各ツールが変更箇所を本当にテストしたか確認し続けることになります。

Dodaios はコーディングツールのひとつ上の層に立ち、完全な Agentic IDE をチャットのすぐ隣に備えています。

- **記憶し、確認し、委任するひとつのアシスタント。** 変更内容をテキストや音声で伝えます。アシスタントは[会話ログ](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md)から過去のプロジェクト判断を参照し、要件が曖昧なときは的確に質問し、実在するファイルパスとテストコマンドを含む[リポジトリに根ざした指示書](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md)を作成してコーディングツールに実行を任せ、同じスレッドに結果を報告します。
- **同じウィンドウに統合された Agentic IDE。** 委任したタスクをクリックするだけでライブの[コーディングスレッド](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md)を確認でき、最大 4 つのスレッドを並べて比較したり、差分を読んだり、ターミナルグリッドでテストを実行したり、Git worktree で編集を分離したり、[Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md) でプルリクエストをレビューしたりできます。画面を切り替えても実行中のツールは止まりません。
- **マルチモデルの Team Threads。** [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) で、異なるモデルファミリーの 2–8 体のコーディングエージェントにひとつのプロンプトを渡せます。アプリ層のコーディネーターが独立した計画立案、相互批評、共通マスタープラン、実装、そして全レビュアーが明示的に承認するまでのクロスモデルレビューを自動進行するため、モデル間で手動コピー＆ペーストする必要はありません。
- **自分のサブスクリプション、API キー、ローカルモデルをそのまま活用。** Dodaios は各コーディング CLI の公式バイナリを直接駆動するため、ネイティブのツール、スキル、MCP サーバー、ログイン状態がそのまま維持されます。スレッドの途中でコンテキストを自動引き継ぎしながらプロバイダーを切り替えたり（レート制限時のオプションフェイルオーバーにも対応）、ローカルとクラウドが明確に区別された [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) モデルでローカル実行したりできます。
- **「全テスト通過」だけで終わらせない差分検証。** アシスタントが委任した実行では、[コーディング実行検証](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md)がコミット、CLI バージョン、差分を記録し、弱体化または削除されたチェックがないかをスキャンし、マージ前にそのコミットの GitHub チェック状況を取得します。
- **音声、スマートフォン、リモートマシンに対応。** オプションのオフラインローカル音声認識（NVIDIA Parakeet）で[音声入力](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md)ができ、QR コードでスマートフォンを[モバイル Web アプリ](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md)にペアリングして外出先からコマンド承認や進捗確認ができ、[セッション引き継ぎ](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md)により未コミットの作業を SSH 経由で別マシンに引き渡せます。

## 対応ツールとプロバイダー

| カテゴリ | 標準対応 |
| --- | --- |
| **コーディング CLI（10）** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *（Claude Code を実行）*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **モデルプロバイダー（11）** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *（ローカル＆クラウド）*, ローカルの OpenAI 互換サーバー |

同じワークスペースには、ドキュメント・スライド・スプレッドシート・ホワイトボード（[ノード / nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)）、ブラウザ自動化、そして計測に基づくプロンプトおよびルーティングの調整（[学習](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)）も含まれています。詳しくは[機能ツアー](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md)をご覧ください。

## クイックスタート

1. アプリケーションメニューから **Dodaios を起動**するか、ターミナルで `dodaios` を実行します。
2. [初回セットアップ](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md)で**モデルとコーディング CLI を接続**します。API キーを追加するか、既存の CLI（`claude`、`codex` など）にサインインするか、ローカルの Ollama モデルを選択してください。
3. **信頼できるリポジトリを開き、実際のタスクを渡します** — 自分のコードを接続せずにリスクなく試したい場合は、**Try safe playground repo** をクリックして **Dodaios Playground** を開きます。失敗するテストが 1 つ入ったオフラインのサンプルリポジトリをワンクリックで起動できます。既存リポジトリを読み取り専用で試したい場合は、**Plan** モードを選んでファイルを編集せずにバグの原因追跡やオープンブランチのレビューを依頼してください。

## 知っておきたいこと

**トークンの転売やアカウント登録はありますか？**  
ありません。Dodaios は Apache 2.0 ライセンスの無料オープンソースソフトウェアで、Dodaios アカウントも有料プランもありません。すでにお持ちのプラン、API キー、またはローカルモデルを使い、各コーディング CLI の公式バイナリを実行します。各プロバイダーの利用はそのプロバイダーの利用規約に従います。

**ローカルに残るものと、PC の外に出るものは何ですか？**  
チャット、メモリ、ドキュメント／スライド／スプレッドシート／ホワイトボード（ノード）、実行記録、設定はすべてあなたの PC 上にファイルとして保存されます（[ローカルデータとプライバシー](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)）。クラウドモデル、リモート音声文字起こし、接続された CLI には、それぞれの処理に必要なコンテキストのみが送信されます。オプションの Google・Slack・Figma サインインには本プロジェクトの OAuth トークンサービスを使用します。ダウンロード済みの Ollama モデルとローカル音声認識を使えば、完全オフライン推論も可能です。

**アシスタントやコーディング CLI による破壊的な操作はどう防ぎますか？**  
新しい対話チャットは [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) で開始され（編集、シェルコマンド、金銭・認証情報・完全削除・初回連絡といった高リスク操作は承認待ちになります）、あなたが新しく開くコーディングスレッドもデフォルトで安全な承認モードまたはサンドボックスモードで開始されます（確認モードを持たない CLI は独自ポリシーを維持）。**Auto** や **Bypass permissions** へはワンクリックで切り替えられます。音声、バックグラウンド／Society の自動化、および 7.4.0 以前のチャットは **Bypass permissions** を使用し、ほとんど一時停止しません（支払い、管理者操作、ファイル消去や保存済みパスワード読み取りのコマンド、新しい相手への初回メッセージでは確認を求めます）。また、アシスタントが委任して開くコーディングスレッドも、スレッド内で権限を下げるまでフルアクセスで開きます。ブロック対象の操作はどのモードでも拒否され、各コーディング CLI は独自の[権限設定](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md)を保持します。

**まだ荒削りな部分はどこですか？**  
Dodaios は活発なベータ版です。Windows インストーラーは未署名のため初回起動時に SmartScreen の警告が表示され、macOS と Linux は実機確認の記録が Windows 11 より少なく、長い会話の記憶呼び出しは要約に依存するため古い言い回しを見落とすことがあり、差分検証の対象はアシスタントが委任した実行のみです。

## ドキュメント

| やりたいこと | ガイド |
| --- | --- |
| サブスクリプション、キー、Ollama を接続する | [プロバイダーと API キー](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [ローカルモデル](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| 並列またはマルチモデルのコーディングスレッドを実行する | [スレッドとワークスペース](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| 指示書、会話リコール、検証を確認する | [エージェント指示書](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [会話リコール](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [実行検証](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| 音声、スマートフォン、SSH 引き継ぎを使う | [音声](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [モバイルコンパニオン](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [セッション引き継ぎ](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| CLI コマンド、セキュリティ、トラブル解決を見る | [CLI リファレンス](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [トラブルシューティング](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [セキュリティ](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## 開発

ソースからテストスイートを実行するには、Git、Python 3.11–3.14、[uv](https://docs.astral.sh/uv/) をインストールしてください。

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[コントリビューションガイド](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [バグを報告](https://github.com/Dodaios/Dodaios/issues/new/choose) · [ディスカッション](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## コントリビューター

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## ライセンス

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · 旧称 *Personal Jarvis*（[改名について](https://dodaios.ai/renamed/)）。
