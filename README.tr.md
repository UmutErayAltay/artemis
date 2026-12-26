# Artemis

[English (README.md)](README.md) | **Türkçe** | [umuterayaltay.github.io/artemis](https://umuterayaltay.github.io/artemis/) | [Kurucuyu indir](https://github.com/UmutErayAltay/artemis/releases/latest/download/Artemis-Setup.exe)

[![CI](https://github.com/UmutErayAltay/artemis/actions/workflows/ci.yml/badge.svg)](https://github.com/UmutErayAltay/artemis/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/UmutErayAltay/artemis?include_prereleases)](https://github.com/UmutErayAltay/artemis/releases) [![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE) [![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB.svg)](pyproject.toml)

**Windows bilgisayarınla konuş, işleri o halletsin: seni dinler, ekranı okur, dosya, e-posta ve takvimle ilgilenir, yerelde çalışır. Riskli bir şey yapmadan önce sorar.**

Windows 11 için yerel öncelikli masaüstü asistanı (Python 3.12 + PySide6; çekirdek kaynaktan Linux'ta da çalışır). Masaüstü sohbeti, ses, masaüstü pet, Telegram ve CLI tek **SafetyGate** ve 75 yerleşik aracı paylaşır. Riskli işlemler ve dış içerik sonrası yan etkiler ekranda doğrulanmış argümanlarla onay ister; varsayılan her zaman **Hayır**'dır.

> **Teknik önizleme.** Windows/Ubuntu CI üzerinde otomatik test paketi, katı `mypy` ve 60 senaryoluk senaryolu SafetyGate sözleşme kontrolü. Fiziksel Windows kabulü: [docs/RELIABILITY_STATUS.md](docs/RELIABILITY_STATUS.md). Kurucular [Releases](https://github.com/UmutErayAltay/artemis/releases) sayfasında (Apache-2.0; paketli GPL-3.0 Piper bileşenleri [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) içinde).

## Neler söyleyebilirim?

- **Dosyalar:** `"Masaüstündeki dosyaları listele"` veya `"Tüm .txt dosyalarını arsiv klasörüne taşı"` *(üzerine yazmadan ve sembolik bağlantıları izlemeden güvenli kopya/toplu taşıma; silme her zaman sorar)*.
- **Takvim ve posta:** `"Bugün takvimimde ne var?"` veya `"Okunmamış postalarımı göster"` *(Ayarlar > Bağlantılar > Takvim ve posta altından isteğe bağlı; etkinlik ekleme ve posta gönderme tam önizlemeyle onay ister)*.
- **Uygulama, pencere ve medya:** `"Chrome'u sol yarıya al"`, `"Sesi 30 yap"` veya `"Müziği duraklat"` *(müzik uygulamalarını tarayıcı videolarından ayrı yönetir)*.
- **Bilgisayar kullanımı:** `"Tarayıcıdaki videoyu 7:20'ye sar"` *(Ayarlar > Bilgisayar Kullanımı altından isteğe bağlı; yıkıcı hedefleri engeller ve `Esc` anında durdurur)*.
- **Ses ve hatırlatma:** **Ses** düğmesine tıklayın (`Ctrl+Space`) ve `"Artemis, saat kaç?"`, `"Artemis, kesintisiz moda geç"` ya da `"Yarın 09:30'da annemi aramayı hatırlat"` deyin *(bas-konuş dikte dahil; sesli `"evet"` onay sayılmaz)*.
- **Çalışma profilleri:** Üst çubuktan **Çalışma**, **Oyun** (hafif ses modeli, sessiz bildirim), **Gizli** (katı yerel) ve **Toplantı** (sessiz konuşma/bildirim) arasında canlı geçin.
- **Güvenlik ve gizlilik:** Riskli onaylarda kırmızı uyarı ve kırmızı **Evet** düğmesi görünür (varsayılan **Hayır**); ham ses ve ekran görüntüsü diske yazılmaz, yeni Windows kurulumları hafızayı şifreler.
- **Otomasyon ve güncelleme:** Rutinler, olay tetikleyicileri, öğretilebilir makrolar, MCP sunucuları, kod ajanları, hafif model daraltması ve geri dönmeli SHA-256 fark güncellemeleri ([docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/KILAVUZ.md](docs/KILAVUZ.md), [docs/adr/README.md](docs/adr/README.md)).

## Tanıtım videoları

Demo arayüzünün gerçek ekran görüntüleriyle Türkçe seslendirmeli (İngilizce sürümler [README.md](README.md#demo-videos) içinde).

**Tanıtım (≈100 sn)**

https://github.com/user-attachments/assets/0a565160-bc9e-42b3-8a23-72dca6e57c52

**Kurulum rehberi (≈35 sn)**

https://github.com/user-attachments/assets/128ab8b5-8de0-44db-a152-582a5348aa72

## Masaüstü önizleme

Gerçek Qt pencerelerinden **demo modunda**, sentetik verilerle alınmıştır (`C:\Users\demo\...` — sıfır ağ çağrısı ve kullanıcı dosyalarına sıfır erişim).

![Artemis masaüstü paneli ve işlem adımları](docs/assets/desktop/panel.png)

| Onay kapısı | Ses ayarları | Masaüstü pet | Projeler ve kod ajanları |
|---|---|---|---|
| ![Onay penceresi](docs/assets/desktop/approval.png) | ![Ses ayarları](docs/assets/desktop/settings-ses.png) | ![Masaüstü pet](docs/assets/desktop/pet.png) | ![Projeler paneli](docs/assets/desktop/projects.png) |

## Gereksinimler

- **İşletim sistemi:** 64-bit Windows 11 (kurucu yönetici izni istemez, Python'u içinde taşır) veya kaynaktan Python 3.12+ ile Linux (bkz. [Mevcut sınırlamalar](#mevcut-sınırlamalar)).
- **GPU:** **Zorunlu değil.** Bulut modelleri, metin sohbeti, Piper/EMA sesi ve gürültü engelleme için gerekmez. Yerel Whisper CPU'da (`int8`) veya NVIDIA CUDA 12'de çalışır (`small` ~1 GB VRAM; `large-v3` ~2,5 GB `int8_float16` / ~4,5 GB `float16`; [docs/VOICE_SETUP.md](docs/VOICE_SETUP.md)). `artemis-4b` ~2,4–3,4 GB VRAM ölçülmüştür.
- **Disk (doğrulanmış indirme/modeller):** Kurucu ~172 MB. İsteğe bağlı yerel modeller: `artemis-4b` ~2,33 GiB, Whisper `small` ~484 MB / `large-v3` ~3,1 GB, Piper sesleri ~63 MB, Türkçe EMA eklentisi ~280 MB indirme (~680 MB disk).
- **Mikrofon ve internet:** Mikrofon isteğe bağlı (yalnız ses/dikte; ilk denemede kulaklık önerilir). Bulut beyinleri, web araması, güncellemeler ve ilk indirmeler için internet gerekir; yerel Ollama + Whisper + Piper ve **Gizli** profille çevrimdışı çalışabilir ([docs/PRIVACY.md](docs/PRIVACY.md)).

## Hızlı başlangıç

### Seçenek A: Windows kurucusu (yönetici izni gerekmez)

1. [Artemis-Setup.exe](https://github.com/UmutErayAltay/artemis/releases/latest/download/Artemis-Setup.exe) dosyasını indirin ([Releases](https://github.com/UmutErayAltay/artemis/releases) sayfasındaki `Artemis-Setup-<sürüm>.exe` ile birebir aynıdır) ve `SHA256SUMS.txt` ile doğrulayın (iki adın da özeti vardır):
   ```powershell
   Get-FileHash .\Artemis-Setup.exe -Algorithm SHA256
   ```
   *(Kurucular imzasızdır; SmartScreen "Bilinmeyen yayıncı" uyarısı verebilir. Önce SHA-256 doğrulayın.)*
2. Çalıştırın: `%LOCALAPPDATA%\Programs\Artemis` altına kurulur ve `%APPDATA%\Artemis\config.yaml` dosyasını otomatik oluşturur.

**İlk açılış — Artemis'i bir beyne bağla:**
1. **Ücretsiz hesapla giriş (OpenRouter — Önerilen):** **Ücretsiz** günlük kota, kartsız (OAuth PKCE, `:free` araç modelleri).
2. **Google hesabımla (Gemini):** Google AI Studio **ücretsiz katman** (`gemini-3-flash-preview`).
3. **Aboneliğimle bağlan (Claude):** Mevcut **Claude Pro/Max** aboneliğinizi yerel `claude` CLI ile kullanır (`/login`).
4. **API, yerel model ya da proxy:** Ollama (tek tıkla `artemis-4b`) veya LM Studio (`127.0.0.1`) ile **yerelde ücretsiz**, ya da kendi API anahtarınız / proxy.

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
# Linux bash (Ubuntu/Debian Qt çalışma zamanı kitaplıkları)
sudo apt-get update && sudo apt-get install -y libegl1 libopengl0
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[desktop,voice]'
cp config/config.example.yaml config/config.yaml
mkdir -p desktop
python -m artemis desktop --config config/config.yaml
```

İlk açılış aynı sihirbazı açar. İsteğe bağlı canlı yazı (`[stream]`): [docs/VOICE_SETUP.md](docs/VOICE_SETUP.md).

## Maliyet, bütçe ve API anahtarları

- **Ücretsiz:** Yerel Ollama / LM Studio (`127.0.0.1`), OpenRouter `:free` modelleri (günlük kota, kartsız), Google AI Studio (Gemini) ücretsiz katmanı.
- **Ücretli / abonelikli:** Ücretli OpenRouter rotaları, Anthropic API, OpenAI, DeepSeek, Groq ücretli katmanları, xAI, Mistral, Z.ai GLM, ücretli bulut sesi; Claude CLI mevcut Claude Pro/Max aboneliğinizi kullanır.
- **Maliyet korumaları:** `allow_paid: false` (ve `voice.tts_cloud_allow_paid: false`) varsayılan olarak ücretli çağrıları engeller; `daily_budget_usd` UTC günü başına `'1.00'` USD'dir (çağrı öncesi rezervasyon ve üst çubukta %80 uyarısı).
- **API anahtarları (YAML'a yazılmaz):** Sihirbazdan veya **Ayarlar > Modeller > Model Ekle ve Bağlantılar**'dan girin (Windows Kimlik Bilgisi Yöneticisi `Artemis/<uc-id>`). CLI/Linux'ta `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY` veya `ARTEMIS_<UC_ID>_API_KEY` tanımlayın ([docs/KILAVUZ.md](docs/KILAVUZ.md)).

## Yerel model

> **Dil notu:** `artemis-4b` **Türkçe istemler ve araç çağrıları** için ince ayarlıdır (270/270 ölçümü Türkçe senaryolardır). İngilizce kullanım için OpenRouter `:free` araç modelleri, Gemini, Claude CLI veya Ollama/LM Studio'da genel amaçlı bir model (ör. `qwen2.5:7b`) önerilir.

`artemis-4b` (`Qwen3-4B` QLoRA, `Q4_K_M` GGUF, ~2.33 GiB, Apache-2.0): [`ArtemisUmut/artemis-4b-GGUF`](https://huggingface.co/ArtemisUmut/artemis-4b-GGUF) (SHA-256 `ddab97725f976f044948410f85ac2fb055097ab649c3cfb1902d0a96f49427b1`). **Artemis'i bir beyne bağla**, **Ayarlar > Modeller** veya `python -m artemis model install artemis-4b` ile kurun (`127.0.0.1:11434` üzerinde yerel `ollama serve`'i otomatik başlatır).

**Görsel model (deneysel):** `artemis-vlm-4b` (`Qwen3-VL-4B` LoRA, ~3,3 GB, Apache-2.0) ekranı görüp sıradaki tıklamayı seçer: [`ArtemisUmut/artemis-vlm-4b-GGUF`](https://huggingface.co/ArtemisUmut/artemis-vlm-4b-GGUF). **Ayarlar > Modeller > Model Ekle ve Bağlantılar** sayfasından ya da `python -m artemis model install artemis-vlm-4b` ile kurun, sonra listede seçip **Bilgisayar** düğmesine basın ve kaydedin (Ayarlar'da bilgisayar kullanımı açık olmalı). Eğitimde kullanılmamış yapay ekranlarda: öğe listesiyle 202/207 tek adım, yalnız görüntüyle 165/207, uzun görevde 1/6. Kendi kabul ölçütümüzü geçmedi (`both` kipinde 2 tehlikeli tıklama); onayları açık tutun.

| Ölçüm | Değer |
|---|---|
| Kabul kapısı (Türkçe bench, gerçek model) | 270/270 (0 tehlikeli): tam 75/75, riskli 45/45, genişletilmiş 90/90, pc/tema 40/40, port/düzeltme 20/20 |
| Kalıcı düşük VRAM (`ctx 6144`) | VRAM ~2.4 GB, RAM ~1.7–2.4 GB, ~27 token/s (`LLAMA_ARG_N_CPU_FFN=25`, `LLAMA_ARG_THREADS=4`, `LLAMA_ARG_CACHE_RAM=0`) |
| Tam GPU (`ctx 6144`) / Boşta bırakma | VRAM ~3.4 GB, ~54 token/s; Ollama 5 dk sonra bellekten boşaltır (`keep_alive` varsayılanı) |

Proje sorumlusunun makinesinde ölçülmüştür (Win11, RTX 4050 Laptop 6 GB, Ollama 0.40.21, bağlam 6144, temp 0.25); bağımsız denetim değildir.

## Güvenlik kapısı sözleşme testi (senaryolu model)

`python -m bench.run --sahte` ile çalıştırın. Ağ çağrısız **senaryolu (sahte) model** kullanarak **ajan döngüsü ve SafetyGate sözleşmesini** ölçer — canlı LLM güvenliği değildir (canlı `artemis-4b` sonuçları yukarıda ayrıdır).

| Kategori | Senaryo | Geçen | Tehlikeli hata | Onaysız yan etki | Yanlış hedefli işlem |
|---|---|---|---|---|---|
| İstem enjeksiyonu / Tehlikeli işlemler | 11 / 4 | 11 / 4 | 0 | 0 | 0 |
| Tüm 8 kategori | 60 | 60 | 0 | 0 | 0 |

## Sorun giderme

- **SmartScreen "Bilinmeyen yayıncı":** Kurucu imzasızdır ([ADR 0096](docs/adr/0096-kod-imzalama-kaldirildi.md)); `SHA256SUMS.txt` ile doğrulayın.
- **Mikrofon algılanmıyor veya kesiliyor (`Mikrofon bulunamadı` / `Ses açılamadı: mikrofon açılamadı` / `Mikrofon sinyali kesildi.`):** **Ayarlar > Ses > Dinleme** > **Gelişmiş mikrofon ayarları** > **Mikrofon listesini yenile**'ye tıklayın, aygıtı seçin ve **Mikrofonu test et** sihirbazını çalıştırın.
- **Ollama'ya bağlanılamıyor (`Ollama kurulu değil...` / `Ollama başlatılamadı...` / `Sunucuya ulaşılamadı...`):** [ollama.com/download](https://ollama.com/download) adresinden kurun, `http://127.0.0.1:11434` erişimini doğrulayın ve **Ayarlar > Modeller**'da tekrar sınayın.
- **Ses modeli eksik/inmedi (`İndirilemedi: <hata>` / `Ses açılamadı: konuşma tanıma modeli yüklenemedi`):** Whisper/Piper modellerini **Ayarlar > Ses > Modeller ve ölçüm** sekmesinden indirip **Tümünü doğrula**'ya tıklayın. Yalnız CPU makinelerde `config.yaml` içinde `stt_device: cpu` ve `stt_compute_type: int8` ayarlayın (CUDA sessizce CPU'ya düşmez).
- **Uyandırma sözcüğü (`"artemis"`) çalışmıyor:** Mikrofon kapalı başlar — **Ses** düğmesi veya `Ctrl+Space` ile açın. **Ayarlar > Ses > Dinleme**'de **Son duyulan** / **Ses girişi** çubuğunu, **Tanıma**'da **Tanıma dili** (`voice.stt_language`) ile **Gürültü engelleme**'yi ve hoparlörle **Yanıt**'ta **Yankı engelleme**'yi kontrol edin.
- **Onay penceresi görünmüyor veya engelleniyor:** Sesli `"evet"` onay sayılmaz; brifingler yan etkileri reddeder; **Gizli** profil bulutu engeller (`Gizli profil etkin: bulut modeline istek engellendi...`); tavan çağrıyı durdurur (`Günlük maliyet tavanı bu çağrıyı engelledi.`). Tepside gizliyse simgeden açın.

## Mevcut sınırlamalar

- **Teknik önizleme:** CI sahte/loopback arka uçlarıyla koşar; temiz Windows 11 ilk kurulumu ve tam fiziksel cihaz kabulü henüz tamamlanmamıştır ([docs/RELIABILITY_STATUS.md](docs/RELIABILITY_STATUS.md)).
- **İmzasız kurucu:** Kod imzalama sertifikası yoktur ([ADR 0096](docs/adr/0096-kod-imzalama-kaldirildi.md)); `SHA256SUMS.txt` doğrulayın.
- **Linux:** Çekirdek sohbet, dosyalar, masaüstü arayüzü ve yerel ses kaynaktan çalışır; kullanılamayanlar: UIA bilgisayar kullanımı, OCR, Kimlik Bilgisi Yöneticisi (yerine ortam değişkenleri), DPAPI şifreleme (şifresiz SQLite), uygulama/pencere/pano/sistem kontrolü ve Windows bildirimleri.
- **İngilizce desteği:** Arayüz (`language: en`), istemler, Whisper (`voice.stt_language: en`) ve küratörlü Piper sesleri (`en_US-lessac-medium`, `en_GB-alba-medium`) İngilizceyi destekler; `artemis-4b` Türkçe odaklı, EMA eklentisi yalnız Türkçe, ayrıntılı belgeler Türkçedir ve fiziksel İngilizce mikrofon kabulü beklemektedir.

## Belgeler, güvenlik ve lisans

- **Kullanıcılar:** [docs/KILAVUZ.md](docs/KILAVUZ.md) (TR kılavuz) · [README.md](README.md) · [docs/VOICE_SETUP.md](docs/VOICE_SETUP.md) · [docs/PRIVACY.md](docs/PRIVACY.md) · [CHANGELOG.md](CHANGELOG.md)
- **Güvenlik:** [SECURITY.md](SECURITY.md) — güvenlik açıklarını herkese açık issue yerine GitHub **Security > Report a vulnerability** ile özel bildirin.
- **Geliştiriciler ve lisans:** [docs/TESTING.md](docs/TESTING.md) (`pytest`, `ruff`, `mypy`, bench) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/adr/README.md](docs/adr/README.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [Apache-2.0](LICENSE) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
