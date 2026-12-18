<div align="center">

<h1>Dodaios</h1>

<p><b>Hepsini yöneten kendini geliştiren bir yapay zekâ ajanı.</b></p>

<p>
  <a href="https://github.com/Dodaios/Dodaios/releases/latest">Son sürüm</a> ·
  <a href="https://dodaios.ai">Web sitesi</a> ·
  <a href="https://discord.gg/x7USduHxbc">Discord</a>
</p>

<p>
  <a href="#kurulum">Kurulum</a> ·
  <a href="#planlarınız-ve-api-anahtarları">Planlarınız ve anahtarlarınız</a> ·
  <a href="#belgelendirme">Belgelendirme</a>
</p>

</div>

## Kurulum

macOS ve Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

Windows için PowerShell:

```powershell
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

Kurulum programı kendine ait Python ortamını oluşturur, bir başlatıcı ekler ve uygulamayı açar. İlk açılışta asistana bir ad verilir, bir yapay zekâ modeli bağlanır ve konuşma yöntemi seçilir. Kodlama işlemleri için Claude Code veya Codex gibi en az bir kodlama ajanı kurulmalı ve oturum açılmalıdır.

```bash
dodaios            # Masaüstü uygulamasını başlatır
dodaios update     # En yeni sürümü yükler
```

## Planlarınız ve API anahtarları

Dodaios kendi bilgisayarınızda çalışır. ChatGPT, Claude veya yerel modeller gibi kendi planlarınızı ve API anahtarlarınızı kullanabilirsiniz. Anahtarlarlarınız uygulamaya ait yerel saklama alanında tutulur.

## Belgelendirme

- Ayrıntılı kurulum: `install/README.md`
- Geliştirici talimatları: `AGENTS.md`
- Yapılandırma örnekleri: `docs/`
- Destek: [Dodaios Discord](https://discord.gg/x7USduHxbc)

## Türkçe dil desteği

Türkçe sistem dili için `dodaios/i18n/locales/tr.json` kataloğu eklenmiştir. Dil uygulaması `tr` dil kodunu desteklemektedir. Bu dokümanda eksik kalan metinler İngilizce ana katalogdan okunmaya devam eder.

## Lisans

Bu proje Apache-2.0 lisansıyla yayımlanmaktadır. Ayrıntılar için `LICENSE` dosyasına bakın.
