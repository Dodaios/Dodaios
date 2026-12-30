<p align="center">
  <a href="https://dodaios.ai/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-dark.svg">
      <img src="https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/brand/dodaios-logo-on-light.svg" width="72" height="72" alt="Logo Dodaios">
    </picture>
  </a>
</p>

<h1 align="center">Dodaios</h1>

<h3 align="center">Berhenti mengelola agen coding Anda secara manual.</h3>

<p align="center">
  <strong>Dodaios</strong> adalah aplikasi desktop sumber terbuka (Windows, macOS, Linux) dengan satu asisten pribadi di atas agen coding Anda.<br>
  Jelaskan kebutuhan Anda lewat teks atau suara. Asisten menarik keputusan proyek sebelumnya, menyusun brief berbasis repositori untuk Claude Code, Codex, Cursor CLI, dan OpenCode menggunakan paket, kunci API, atau model lokal Anda sendiri, menjalankannya secara paralel, dan membawa hasilnya kembali ke satu chat.
</p>

<p align="center">
  <a href="https://github.com/Dodaios/Dodaios/releases/latest"><img src="https://img.shields.io/github/v/release/Dodaios/Dodaios?style=flat-square&label=release&labelColor=0A0A0A&color=FAFAFA" alt="Rilis terbaru"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Dodaios/Dodaios?style=flat-square&label=license&labelColor=0A0A0A&color=FAFAFA" alt="Lisensi Apache 2.0"></a>
  <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md"><img src="https://img.shields.io/badge/platform-Windows_%7C_macOS_%7C_Linux-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Windows, macOS, dan Linux"></a>
  <a href="https://discord.gg/x7USduHxbc"><img src="https://img.shields.io/badge/Discord-community-FAFAFA?style=flat-square&labelColor=0A0A0A&color=FAFAFA" alt="Komunitas Discord"></a>
</p>

<p align="center">
  <a href="#instalasi"><strong>Instalasi</strong></a> · <a href="https://github.com/Dodaios/Dodaios/releases/latest">Unduh</a> · <a href="#mengapa-dodaios">Mengapa Dodaios</a> · <a href="#dokumentasi">Dokumentasi</a> · <a href="https://discord.gg/x7USduHxbc">Discord</a> · <a href="https://dodaios.ai/">Situs web</a>
</p>

<p align="center">
  <sub><a href="https://github.com/Dodaios/Dodaios/blob/main/README.md">English</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.zh-CN.md">简体中文</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.es.md">Español</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.hi.md">हिन्दी</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ar.md">العربية</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.fr.md">Français</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.bn.md">বাংলা</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.pt-BR.md">Português (Brasil)</a> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ru.md">Русский</a> · <strong>Bahasa Indonesia</strong> · <a href="https://github.com/Dodaios/Dodaios/blob/main/docs/i18n/README.ja.md">日本語</a></sub>
</p>

![Panduan terskrip di aplikasi desktop Dodaios: asisten mengirim brief berbasis repositori ke utas coding GPT-6.3 Astra di branch tersendiri untuk memeriksa mode kecepatan di sepuluh runner, memulai agen Gemini 4 Neon secara paralel untuk kutipan balasan sebaris, lalu membawa kedua ringkasan kembali ke chat utama.](https://raw.githubusercontent.com/Dodaios/Dodaios/main/assets/demo/readme/hero.webp)

<p align="center">
  <sub>Panduan terskrip di aplikasi desktop Dodaios: satu asisten menugaskan dua agen coding paralel (ditampilkan di sini dengan GPT-6.3 Astra dan Gemini 4 Neon) pada tugas terpisah, membuka utas coding langsung untuk memeriksa brief yang dibuat dan hasil tes, lalu melaporkan kedua hasilnya di chat utama.</sub>
</p>

## Instalasi

Hanya sumber resmi: github.com/Dodaios/Dodaios dan dodaios.ai — Apache 2.0, gratis, tanpa paket berbayar, tanpa token.

**macOS / Linux**

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

**Windows (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

**Pemasang langsung:** [Windows x64](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Setup-x64.exe) · [macOS Apple Silicon](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-arm64.dmg) · [macOS Intel](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-macOS-x64.dmg) · [Linux AppImage](https://github.com/Dodaios/Dodaios/releases/latest/download/Dodaios-Linux-x86_64.AppImage) · [Linux .deb (Releases)](https://github.com/Dodaios/Dodaios/releases/latest)

[Kode sumber pemasang](https://github.com/Dodaios/Dodaios/tree/main/install) · [Pemasangan manual](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md) · [Verifikasi unduhan (`SHA256SUMS` & `gh attestation verify`)](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/install-dodaios.md#verify-a-download) · [Linux tanpa layar](https://github.com/Dodaios/Dodaios/blob/main/docs/headless-vps-deployment.md)

Buka Dodaios dari menu aplikasi atau jalankan aplikasi desktop dari terminal:

```sh
dodaios
```

Mendukung [Windows, macOS, atau Linux berbasis glibc](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/platform-support.md) 64-bit. Skrip pemasangan otomatis mengunduh salinan terisolasi Python 3.11–3.14 (serta MinGit di Windows) jika belum ada; peluncur desktop macOS memerlukan Xcode Command Line Tools. Pemasang Windows belum ditandatangani secara digital ([kebijakan penandatanganan kode](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)).

## Mengapa Dodaios

Menjalankan lima tab agen coding berdampingan tetap membuat Anda menjadi manajer proyek penuh waktu: mengulang keputusan kemarin, menulis prompt secara manual, berpindah-pindah jendela, dan memeriksa apakah tiap alat benar-benar menguji perubahan yang dibuatnya.

Dodaios berada satu lapisan di atas alat coding Anda dan menempatkan Agentic IDE lengkap tepat di sebelah chat.

- **Satu asisten yang mengingat, mengklarifikasi, dan mendelegasikan.** Jelaskan perubahan lewat teks atau suara. Asisten menelusuri keputusan proyek sebelumnya di [log percakapan](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md), mengajukan pertanyaan terarah saat kebutuhan masih ambigu, menulis [brief berbasis repositori](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) dengan jalur file dan perintah tes yang nyata, menjalankan alat coding Anda, lalu melapor kembali di utas yang sama.
- **Agentic IDE lengkap dalam satu jendela.** Klik tugas terdelegasi mana pun untuk memantau [utas coding](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) secara langsung, membandingkan hingga empat utas berdampingan, membaca diff, menjalankan tes di kisi terminal, mengisolasi perubahan dalam Git worktree, atau meninjau pull request di [Code Review](https://github.com/Dodaios/Dodaios/blob/main/docs/code-review.md). Berpindah tampilan tidak pernah menghentikan alat yang sedang berjalan.
- **Team Threads multi-model.** Berikan satu prompt ke 2–8 agen coding dari berbagai keluarga model di dalam satu [Team Thread](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md). Koordinator tingkat aplikasi mengatur rencana independen, saling kritik, rencana induk bersama, implementasi, dan tinjauan lintas model hingga setiap peninjau menyetujui secara eksplisit, tanpa salin-tempel manual antarmodel.
- **Langganan, kunci API, atau model lokal Anda sendiri.** Dodaios menggerakkan tiap CLI coding lewat biner resminya sendiri, mempertahankan alat bawaan, skill, server MCP, dan sesi masuknya. Ganti penyedia di tengah utas dengan serah terima konteks otomatis (termasuk failover opsional saat terkena batas laju), atau jalankan secara lokal dengan model [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) yang ditandai jelas sebagai lokal atau cloud.
- **Pemeriksaan diff, bukan sekadar "semua tes lulus".** Untuk eksekusi yang didelegasikan asisten, [verifikasi eksekusi coding](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) mencatat commit, versi CLI, dan diff, memindai pemeriksaan yang dilemahkan atau dihapus, serta mengambil status pemeriksaan GitHub untuk commit tersebut sebelum Anda melakukan merge.
- **Suara, ponsel, dan mesin jarak jauh.** [Dikte](https://github.com/Dodaios/Dodaios/blob/main/docs/product/everyday-use/dictation.md) dengan pengenalan suara lokal offline opsional (NVIDIA Parakeet), pasangkan ponsel lewat kode QR dengan [aplikasi web seluler](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) untuk menyetujui perintah dan memantau progres saat bepergian, atau serahkan pekerjaan yang belum di-commit lewat SSH dengan [serah terima sesi](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md).

## Bekerja dengan

| Kategori | Didukung langsung |
| --- | --- |
| **CLI coding (10)** | Claude Code, OpenAI Codex, Cursor CLI, OpenCode, Kimi Code, GLM Coding Plan *(menjalankan Claude Code)*, Grok Build, Antigravity, DeepSeek Harness, Devin |
| **Penyedia model (11)** | OpenAI, Anthropic, Google Gemini, Vertex AI, xAI, DeepSeek, OpenRouter, NVIDIA NIM, LiteLLM, [Ollama](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) *(lokal & cloud)*, Server lokal yang kompatibel dengan OpenAI |

Ruang kerja yang sama juga mencakup dokumen, presentasi, spreadsheet, dan papan tulis ([nodes](https://github.com/Dodaios/Dodaios/blob/main/docs/nodes.md)), otomatisasi browser, serta penyetelan prompt dan perutean berbasis pengukuran ([pembelajaran](https://github.com/Dodaios/Dodaios/blob/main/docs/dodaios-learning.md)). Lihat [tur fitur](https://github.com/Dodaios/Dodaios/blob/main/docs/feature-tour.md) selengkapnya.

## Mulai cepat

1. **Jalankan Dodaios** dari menu aplikasi atau jalankan `dodaios` di terminal.
2. **Hubungkan model dan CLI coding** pada [pengaturan pertama kali](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/first-run-setup.md). Tambahkan kunci API, masuk ke CLI yang sudah ada (`claude`, `codex`, dll.), atau pilih model Ollama lokal.
3. **Buka repositori tepercaya dan berikan tugas nyata** — atau klik **Try safe playground repo** untuk meluncurkan **Dodaios Playground**, repositori contoh offline sekali klik dengan satu tes yang gagal untuk percobaan pertama tanpa risiko dan tanpa menghubungkan kode Anda sendiri. Untuk percobaan hanya-baca pada repositori yang sudah ada, pilih mode **Plan** dan minta asisten melacak sebuah bug atau meninjau branch terbuka tanpa mengedit file.

## Perlu diketahui

**Apakah kalian menjual kembali token atau mewajibkan akun?**  
Tidak. Dodaios gratis dan sumber terbuka di bawah lisensi Apache 2.0, tanpa akun Dodaios dan tanpa paket berbayar. Ia menjalankan biner resmi tiap CLI coding menggunakan paket, kunci API, atau model lokal yang sudah Anda miliki. Penggunaan tiap penyedia mengikuti ketentuan penyedia tersebut.

**Apa yang tetap lokal dan apa yang keluar dari komputer saya?**  
Chat, memori, dokumen/presentasi/spreadsheet/papan tulis (nodes), catatan eksekusi, dan pengaturan tetap tersimpan sebagai file di komputer Anda ([data lokal dan privasi](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/privacy-and-local-data.md)). Model cloud, transkripsi jarak jauh, dan CLI yang terhubung hanya menerima konteks yang diperlukan untuk bagian permintaannya. Login opsional Google, Slack, dan Figma menggunakan layanan token OAuth milik proyek ini. Inferensi sepenuhnya offline dapat berjalan dengan model Ollama yang diunduh dan pengenalan suara lokal.

**Apa yang mencegah asisten atau CLI coding melakukan tindakan destruktif?**  
Chat interaktif baru dimulai dalam mode [Ask before acting](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/safety-and-approvals.md) (pengeditan, perintah shell, dan tindakan berisiko tinggi seperti uang, kredensial, penghapusan permanen, serta kontak pertama menunggu persetujuan Anda), dan utas coding baru yang Anda buka secara default dimulai dalam mode persetujuan aman atau sandbox (CLI tanpa mode konfirmasi tetap mengikuti kebijakannya sendiri), dengan peralihan sekali klik ke **Auto** atau **Bypass permissions**. Suara, otomatisasi latar belakang/Society, dan chat dari versi 7.4.0 atau sebelumnya menggunakan **Bypass permissions**, di mana hampir tidak ada yang berhenti (pembayaran, tindakan administrator, perintah yang akan menghapus berkas Anda atau membaca kata sandi tersimpan, dan pesan pertama kepada orang baru tetap meminta izin); utas coding yang didelegasikan asisten juga dibuka dengan akses penuh hingga Anda menurunkannya di utas tersebut. Tindakan yang diblokir ditolak di semua mode, dan setiap CLI coding tetap menyimpan [pengaturan izinnya](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/permissions.md) sendiri.

**Apa yang masih perlu disempurnakan?**  
Dodaios masih dalam tahap beta aktif. Pemasang Windows belum ditandatangani sehingga SmartScreen menampilkan peringatan pada peluncuran pertama, macOS dan Linux memiliki lebih sedikit pemeriksaan langsung yang tercatat dibandingkan Windows 11, pemanggilan ulang percakapan panjang bergantung pada ringkasan sehingga bisa melewatkan redaksi lama, dan hanya eksekusi yang didelegasikan asisten yang melalui verifikasi diff.

## Dokumentasi

| Saya ingin… | Panduan |
| --- | --- |
| Menghubungkan langganan, kunci, atau Ollama | [Penyedia dan kunci API](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/providers-and-api-keys.md) · [Model lokal](https://github.com/Dodaios/Dodaios/blob/main/docs/product/personalize-and-connect/local-ai-providers.md) |
| Menjalankan utas coding paralel atau multi-model | [Utas dan ruang kerja](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-threads.md) · [Team Threads](https://github.com/Dodaios/Dodaios/blob/main/docs/agentic-ide-team-threads.md) |
| Memeriksa brief, memori, dan verifikasi | [Brief agen](https://github.com/Dodaios/Dodaios/blob/main/docs/agent-briefs.md) · [Pemanggilan ulang percakapan](https://github.com/Dodaios/Dodaios/blob/main/docs/lead-recall.md) · [Verifikasi](https://github.com/Dodaios/Dodaios/blob/main/docs/coding-run-verification.md) |
| Menggunakan suara, ponsel, atau serah terima SSH | [Suara](https://github.com/Dodaios/Dodaios/blob/main/docs/product/start-here/start-your-first-voice-conversation.md) · [Pendamping seluler](https://github.com/Dodaios/Dodaios/blob/main/docs/mobile-companion.md) · [Serah terima sesi](https://github.com/Dodaios/Dodaios/blob/main/docs/session-handoff.md) |
| Melihat perintah CLI, keamanan, atau perbaikan | [Referensi CLI](https://github.com/Dodaios/Dodaios/blob/main/docs/product/reference/cli-reference.md) · [Pemecahan masalah](https://github.com/Dodaios/Dodaios/blob/main/docs/product/privacy-safety-and-support/troubleshooting.md) · [Keamanan](https://github.com/Dodaios/Dodaios/blob/main/.github/SECURITY.md) |

## Pengembangan

Untuk menjalankan rangkaian tes dari kode sumber, pasang Git, Python 3.11–3.14, dan [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/Dodaios/Dodaios.git
cd Dodaios
uv sync --frozen --extra dev --no-editable
uv run --no-sync python -m pytest tests/contract/test_workspace_chat_threads.py
```

[Panduan kontribusi](https://github.com/Dodaios/Dodaios/blob/main/.github/CONTRIBUTING.md) · [Laporkan bug](https://github.com/Dodaios/Dodaios/issues/new/choose) · [Diskusi](https://github.com/Dodaios/Dodaios/discussions) · [Discord](https://discord.gg/x7USduHxbc)

## Kontributor

<!-- contributors:start -->

<a href="https://github.com/rubenluetke"><img src="https://avatars.githubusercontent.com/u/226271791?v=4&s=96" width="48" height="48" alt="rubenluetke" title="rubenluetke"></a> <a href="https://github.com/dannyward630"><img src="https://avatars.githubusercontent.com/u/71604164?v=4&s=96" width="48" height="48" alt="dannyward630" title="dannyward630"></a> <a href="https://github.com/dennisheidederamirez-coder"><img src="https://avatars.githubusercontent.com/u/338621144?v=4&s=96" width="48" height="48" alt="dennisheidederamirez-coder" title="dennisheidederamirez-coder"></a> <a href="https://github.com/ANO3457"><img src="https://avatars.githubusercontent.com/u/187025195?v=4&s=96" width="48" height="48" alt="ANO3457" title="ANO3457"></a> <a href="https://github.com/PilarJ"><img src="https://avatars.githubusercontent.com/u/2921746?v=4&s=96" width="48" height="48" alt="PilarJ" title="PilarJ"></a> <a href="https://github.com/Idee-Wird-App"><img src="https://avatars.githubusercontent.com/u/330157118?v=4&s=96" width="48" height="48" alt="Idee-Wird-App" title="Idee-Wird-App"></a> <a href="https://github.com/CodeByPeace"><img src="https://avatars.githubusercontent.com/u/228503734?v=4&s=96" width="48" height="48" alt="CodeByPeace" title="CodeByPeace"></a> <a href="https://github.com/jaydenhawkes123"><img src="https://avatars.githubusercontent.com/u/7899343?v=4&s=96" width="48" height="48" alt="jaydenhawkes123" title="jaydenhawkes123"></a> <a href="https://github.com/alibaba080290"><img src="https://avatars.githubusercontent.com/u/59247334?v=4&s=96" width="48" height="48" alt="alibaba080290" title="alibaba080290"></a> <a href="https://github.com/DevDominic1"><img src="https://avatars.githubusercontent.com/u/216425531?v=4&s=96" width="48" height="48" alt="DevDominic1" title="DevDominic1"></a> <!-- i18n-allow -->
<a href="https://github.com/dovellx"><img src="https://avatars.githubusercontent.com/u/109219673?u=fdc67e8b78b3aa9cd5fb58f3c5a55c3445585c9e&v=4&s=96" width="48" height="48" alt="dovellx" title="dovellx"></a> <a href="https://github.com/eljeffeg"><img src="https://avatars.githubusercontent.com/u/161904?u=38ce201214d8460536ec43ebb967955704d51345&v=4&s=96" width="48" height="48" alt="eljeffeg" title="eljeffeg"></a> <a href="https://github.com/eltociear"><img src="https://avatars.githubusercontent.com/u/22633385?v=4&s=96" width="48" height="48" alt="eltociear" title="eltociear"></a> <a href="https://github.com/martiroca06"><img src="https://avatars.githubusercontent.com/u/229811558?v=4&s=96" width="48" height="48" alt="martiroca06" title="martiroca06"></a> <a href="https://github.com/morfeus48235-glitch"><img src="https://avatars.githubusercontent.com/u/297425892?v=4&s=96" width="48" height="48" alt="morfeus48235-glitch" title="morfeus48235-glitch"></a> <a href="https://github.com/Oscar-Williams"><img src="https://avatars.githubusercontent.com/u/319719771?u=43c7bbf42a4f99b44a66bae0c1972b7ed72c44f2&v=4&s=96" width="48" height="48" alt="Oscar-Williams" title="Oscar-Williams"></a> <a href="https://github.com/Sgangalossa"><img src="https://avatars.githubusercontent.com/u/336517156?u=0a255499355232fbf86ae8f56c11ec59c43f76b9&v=4&s=96" width="48" height="48" alt="Sgangalossa" title="Sgangalossa"></a> <a href="https://github.com/tianxingjian2406"><img src="https://avatars.githubusercontent.com/u/247943876?v=4&s=96" width="48" height="48" alt="tianxingjian2406" title="tianxingjian2406"></a> <a href="https://github.com/Uddoo"><img src="https://avatars.githubusercontent.com/u/19704816?v=4&s=96" width="48" height="48" alt="Uddoo" title="Uddoo"></a> <a href="https://github.com/Virtuluso-azores"><img src="https://avatars.githubusercontent.com/u/263487091?v=4&s=96" width="48" height="48" alt="Virtuluso-azores" title="Virtuluso-azores"></a> <!-- i18n-allow -->
<a href="https://github.com/xiangnuans"><img src="https://avatars.githubusercontent.com/u/24558814?v=4&s=96" width="48" height="48" alt="xiangnuans" title="xiangnuans"></a> <a href="https://github.com/YannisG23"><img src="https://avatars.githubusercontent.com/u/132681092?u=f7c0391b17c8490513e6bf5571256291527c12ff&v=4&s=96" width="48" height="48" alt="YannisG23" title="YannisG23"></a> <!-- i18n-allow -->

<!-- contributors:end -->

## Lisensi

[Apache License 2.0](https://github.com/Dodaios/Dodaios/blob/main/LICENSE) · Sebelumnya *Personal Jarvis* ([catatan perubahan nama](https://dodaios.ai/renamed/)).
