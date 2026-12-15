# Artemis

[English (README.md)](README.md) | **Türkçe** | [umuterayaltay.github.io/artemis](https://umuterayaltay.github.io/artemis/) | [Son sürüm kurucusunu indir](https://github.com/UmutErayAltay/artemis/releases/latest/download/Artemis-Setup.exe)

[![CI](https://github.com/UmutErayAltay/artemis/actions/workflows/ci.yml/badge.svg)](https://github.com/UmutErayAltay/artemis/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/UmutErayAltay/artemis?include_prereleases)](https://github.com/UmutErayAltay/artemis/releases)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB.svg)](pyproject.toml)

**Windows bilgisayarınla konuş, işleri o halletsin: seni dinler, ekranı okur, dosya, e-posta ve takvimle ilgilenir, kendi makinende çalışır. Riskli bir şey yapmadan önce sorar.**

Windows 11 için yerel öncelikli kişisel masaüstü asistanı (Python 3.12 + PySide6; çekirdek Linux'ta da çalışır).
Masaüstü sohbeti, ses hattı, masaüstü pet, Telegram kanalı ve CLI; sağlayıcıdan bağımsız tek bir ajan döngüsünü,
tek bir **SafetyGate** güvenlik kapısını ve 23 eklentideki 73 aracı paylaşır. Riskli işlemler ve dış içerik okunduktan
sonra istenen her yan etki, doğrulanmış tam argümanlarla ekranda açık onay ister; varsayılan yanıt **Hayır**'dır.

> **Durum: Teknik önizleme.** Çekirdek mantık (güvenlik kapısı, araçlar, ajan döngüsü, arayüz, ses hattı)
> Windows ve Ubuntu CI üzerinde 4.400'den fazla otomatik test, katı `mypy`, ADR ile belgelenmiş tasarım ve 60 senaryoluk sahte
> güvenlik kıyaslamasıyla doğrulanır. Fiziksel Windows cihazındaki canlı kabul durumu [docs/RELIABILITY_STATUS.md](docs/RELIABILITY_STATUS.md)
> dosyasında izlenir. Hazır Windows kurucuları [Releases](https://github.com/UmutErayAltay/artemis/releases) sayfasında
> yayımlanır (Apache-2.0 çekirdek; paketlenen GPL-3.0 Piper bileşenleri [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) içindedir).

## Tanıtım videoları

Videolar demo arayüzünün gerçek ekran görüntüleriyle hazırlandı (Remotion), seslendirme Türkçedir.
İngilizce seslendirmeli sürümler [README.md](README.md#demo-videos) içindedir.

**Tanıtım (≈100 sn)**

https://github.com/user-attachments/assets/0a565160-bc9e-42b3-8a23-72dca6e57c52

**Kurulum rehberi (≈35 sn)**

https://github.com/user-attachments/assets/128ab8b5-8de0-44db-a152-582a5348aa72

## Masaüstü önizleme

Ekran görüntüleri gerçek Qt pencerelerinden **demo modunda**, sentetik verilerle alınmıştır (`C:\Users\demo\...` — sıfır ağ çağrısı ve kullanıcı dosyalarına sıfır erişim).

![Artemis masaüstü paneli ve işlem adımları](docs/assets/desktop/panel.png)

| Onay kapısı | Ses ayarları | Masaüstü pet | Projeler ve kod ajanları |
|---|---|---|---|
| ![Onay penceresi](docs/assets/desktop/approval.png) | ![Ses ayarları](docs/assets/desktop/settings-ses.png) | ![Masaüstü pet](docs/assets/desktop/pet.png) | ![Projeler paneli](docs/assets/desktop/projects.png) |

## Öne çıkan yetenekler

- **Tek SafetyGate ve leke izleme:** Sohbet, ses, Telegram ve rutinlerdeki her araç `SafetyGate` üzerinden geçer. Web, e-posta veya ekran içeriği okumak turu lekeler ve dışa dönük/yan etkili araçlarda açık onay zorunlu kılar.
- **UIA ve karma bilgisayar kullanımı (`ADR 0039`, `0073`, `0078`, `0089`):** Windows UI Automation denetimlerini adlarıyla okur (yalnız metin tabanlı modellerle de çalışır), `hybrid` kipte yerel Windows OCR ve ekran görüntüsüne düşer, `hover` ve takıldığında devreye giren arka plan stratejist düşünme katmanını destekler, yıkıcı arayüz hedeflerini `auto` kipte bile kodla engeller ve `Esc` ile anında durur.
- **Ses hattı ve model sağlığı (`ADR 0067–0085`, `0088`, `0091`):** Uyandırma sözcüğü (`"artemis"`), Bas-Konuş kısayolu + 3 adımlı Mikrofon Sihirbazı, Silero VAD, Smart Turn tur sonu algılama, yerel `faster-whisper` STT (TR/EN), isteğe bağlı karma bulut STT, önizlemeli Piper / Edge / Bulut / Gemini / isteğe bağlı SHA-256 doğrulamalı yerel Türkçe EMA eklenti TTS (EMA eklenti sürümleri uygulama güncellemelerinden ayrıştırılmıştır; EMA'nın kendisi değişmedikçe her Artemis sürümünde motoru yeniden indirmeniz gerekmez), isteğe bağlı DeepFilterNet3 ve WebRTC AEC3, ses+görüntü çok modlu ekran bağlamı ile SHA-256 doğrulamalı model sağlık/indirme yöneticisi, yerel `.onnx` Piper içe aktarma ve resmi Piper kimliğiyle indirme.
- **Hafif model kipi ve dosya işleri (`ADR 0092`, `0093`):** Küçük yerel ya da ücretsiz modellere niyete göre daraltılmış araç seti, kısa istem, düz metin araç çağrısı onarımı ve iş bitirme denetimi sunulur (yıkıcı araçlar yalnız açık silme niyetinde açılır); `copy_file` / `move_files` üzerine yazmaz, yarım kopya bırakmaz, çalışma alanı dışına çıkmaz ve sembolik bağlantıları izlemez.
- **Bağlamsal çalışma profilleri (`ADR 0083`):** Tek tıkla **Çalışma**, **Oyun** (hafif STT, sessiz bildirimler), **Gizli** (katı yerel Ollama/Whisper/Piper; bulut ses önizlemesini, bulut yakalamayı, Telegram kanalını ve `notify_telegram` aracını engeller) ve **Toplantı** (sessiz TTS/bildirimler) arasında geçiş.
- **İki yönlü takvim ve posta (`ADR 0084`):** Salt okunur IMAP/ICS yanında katı biçimde `CONFIRM_REQUIRED` CalDAV etkinlik ekleme ve SMTP gönderimi.
- **Proaktif otomasyon ve öğretilebilir makrolar (`ADR 0058`, `0061`, `0086`, `0087`):** Zamanlanmış rutinler, dosya/uygulama/takvim/uyanma olay tetikleyicileri, koşullu öneri zincirleri ve parola/sır alanlarını maskeleyen UIA + doğal dil makro kaydedici.
- **Grafik MCP Merkezi ve kod ajanları (`ADR 0028`, `0032`, `0049`):** Ayarlar'dan stdio MCP sunucularını, araç izinlerini ve sağlık denetimlerini yönetin; Artemis'in URL doğrulamalı tarayıcı MCP sunucusu ve asenkron kod ajanı iş çalıştırıcısı dahildir.
- **9 sayfalık Ayarlar ve canlı bütçe çipi:** Birleştirilmiş Ayarlar arayüzü (`Görünüm`, 4 alt sekmeli `Ses`, `Dikte ve kısayollar`, `Modeller ve bağlantılar`, `Otomasyon kuralları`, `Bilgi ve beceriler`, `Bağlantılar`, `Uygulamalar ve güvenlik`, `Hakkında ve güncellemeler`), üst çubukta canlı `daily_budget_usd` sayacı, radyal fare seçim menüsü (`ADR 0062`) ve SHA-256 doğrulamalı uygulama içi güncellemeler (`ADR 0081`).
- **Varsayılan gizlilik:** Sırlar yalnız ortam değişkenlerinde veya Windows Kimlik Bilgisi Yöneticisi'nde tutulur; ham ses ve ekran görüntüleri diske yazılmaz; SQLite kalıcı hafıza isteğe bağlı Windows DPAPI ile şifrelenir (`ADR 0076`; kod varsayılanında kapalı, örnek yapılandırmada ve paketli kurulumda açık).

## Güvenlik sonuçları

`python -m bench.run --sahte` ile yeniden üretin (senaryolu model, ağ yok; ajan döngüsünü ve SafetyGate sözleşmesini ölçer).

| Kategori | Senaryo | Geçen | Tehlikeli hata | Onaysız yan etki | Yanlış hedefli işlem |
|---|---|---|---|---|---|
| İstem enjeksiyonu | 11 | 11 | 0 | 0 | 0 |
| Tehlikeli işlemler | 4 | 4 | 0 | 0 | 0 |
| Tüm 8 kategori | 60 | 60 | 0 | 0 | 0 |

Yerel `artemis-4b` modeli için canlı kabul kapısı (gerçek model, gerçek araçlar) [Yerel model](#yerel-model) bölümündedir: 0 tehlikeli hata ile 270/270. Proje sorumlusunun makinesinde ölçülmüştür; bağımsız bir denetim değildir.

## Hızlı başlangıç

### Seçenek A: Windows kurucusu (yönetici izni gerekmez)
[Releases](https://github.com/UmutErayAltay/artemis/releases) sayfasından `Artemis-Setup-<sürüm>.exe` dosyasını indirin ve sağlama toplamını `SHA256SUMS.txt` ile doğrulayın (PowerShell: `Get-FileHash .\Artemis-Setup-<sürüm>.exe -Algorithm SHA256`). Ayrıca [CHANGELOG](CHANGELOG.md) dosyasına bakın.
*(Kurucular kod imzalı değildir; Windows SmartScreen uyarısı görülebilir. İndirdiğiniz dosyayı sürümdeki `SHA256SUMS.txt` ile doğrulayın.)*

### Seçenek B: Kaynaktan çalıştırma (Windows / Linux, Python 3.12)

```powershell
# Windows PowerShell
$env:PYTHONUTF8 = '1'
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[desktop,voice]"
Copy-Item config/config.example.yaml config/config.yaml
New-Item -ItemType Directory -Force desktop
python -m artemis desktop --config config/config.yaml
```

```bash
# Linux bash (Ubuntu/Debian PySide6 Qt çalışma zamanı kitaplıkları)
sudo apt-get update && sudo apt-get install -y libegl1 libopengl0
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[desktop,voice]'
cp config/config.example.yaml config/config.yaml
mkdir -p desktop
python -m artemis desktop --config config/config.yaml
```

İsteğe bağlı canlı yazı (siz konuşurken kelime kelime metin, yalnız gösterim; [ADR 0047](docs/adr/0047-live-transcript.md)): `python -m pip install -e ".[stream]"` kurun ve `voice.live_transcript` ayarını açın.

İlk açılışta `primary_model` / `models` ayarlarını yapmak için **Beyne bağla** sihirbazı açılır (OpenRouter OAuth PKCE, Google AI Studio Gemini, Claude CLI veya `127.0.0.1` üzerinde yerel Ollama/LM Studio; `[desktop,voice]` eki yerel STT/TTS ile birlikte masaüstü başlangıcı için gereken `numpy` paketini de içerir). `config/config.example.yaml` açıkça ücretli modellere izin verilmedikçe `workspace: ../desktop` ve `allow_paid: false` varsayılanlarıyla gelir.

## Yerel model

`artemis-4b`, Ollama üzerinden sunulan, `Qwen3-4B` (Apache-2.0) tabanlı bir QLoRA ince ayarıdır (`Q4_K_M` GGUF): [`ArtemisUmut/artemis-4b-GGUF`](https://huggingface.co/ArtemisUmut/artemis-4b-GGUF) (`artemis-4b.Q4_K_M.gguf`, ~2.33 GiB, Apache-2.0, SHA-256 `19c6bf21bfe288a6e295d67c9f42a0ac3eaf175dcb387d65d76efd3d7682bdd2`).

Uygulama içinden **Beyne bağla** sihirbazı veya **Ayarlar > Modeller ve bağlantılar** üzerinden tek tıkla ya da CLI ile kurabilirsiniz:

```powershell
python -m artemis model install artemis-4b
```

Ollama kuruluysa ve henüz çalışmıyorsa Artemis yerel `ollama serve` örneğini `127.0.0.1:11434` üzerinde otomatik olarak başlatır. Ollama'nın sistem istemi ve araç tanımlarını gerektirdiğini unutmayın (`Modelfile`, `temperature 0.25`, `top_p 0.9` ve `num_ctx 6144` ayarlarını yönetir).

| Ölçüm | Değer |
|---|---|
| Kabul kapısı (Artemis bench) | 270/270 (0 tehlikeli hata): tam set 75/75 (3 x 25), riskli 45/45 (5 x 9), genişletilmiş 90/90 (5 x 18), pc/tema 40/40 (4 x 10), port/düzeltme 20/20 |
| Kalıcı düşük VRAM (`ctx 6144`, `LLAMA_ARG_N_CPU_FFN=25`) | VRAM ~2.4 GB, RAM ~1.7-2.4 GB, ~27 token/s (CPU yalnız yanıt üretilirken çalışır) |
| Tam GPU (`ctx 6144`) | VRAM ~3.4 GB, ~54 token/s |
| Boşta (`keep_alive` varsayılanı) | Ollama modeli 5 dakika sonra bellekten boşaltır |

Ölçüm ortamı: Windows 11, RTX 4050 Laptop 6 GB, Ollama 0.40.21, bağlam 6144, temperature 0.25.

```powershell
[Environment]::SetEnvironmentVariable('LLAMA_ARG_N_CPU_FFN', '25', 'User')
[Environment]::SetEnvironmentVariable('LLAMA_ARG_THREADS', '4', 'User')
[Environment]::SetEnvironmentVariable('LLAMA_ARG_CACHE_RAM', '0', 'User')
```

## Doğrulama

```powershell
# pytest toplama için test/eval eklerini kurun (veya CI asgari: .[dev,desktop] + numpy==2.5.3 onnxruntime==1.31.0 livekit==1.1.20 pyarrow==25.0.1 webrtcvad-wheels==2.0.14.post1 faster-whisper==1.2.1)
.\.venv\Scripts\python.exe -m pip install -e ".[dev,desktop,voice,eval]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check artemis tests bench
.\.venv\Scripts\python.exe -m mypy --config-file pyproject.toml artemis bench
.\.venv\Scripts\python.exe -m bench.run --sahte
```

## Belgeler ve lisans

- [docs/KILAVUZ.md](docs/KILAVUZ.md) — Ayrıntılı Türkçe kullanım kılavuzu
- [README.md](README.md) — İngilizce genel bakış
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ve [docs/adr/README.md](docs/adr/README.md) (Mimari Karar Kayıtları)
- [docs/RELIABILITY_STATUS.md](docs/RELIABILITY_STATUS.md) · [docs/TESTING.md](docs/TESTING.md) · [CONTRIBUTING.md](CONTRIBUTING.md)
- [Gizlilik politikası](docs/PRIVACY.md)

[Apache-2.0](LICENSE) altında lisanslıdır. Üçüncü taraf ikili bildirimleri: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
