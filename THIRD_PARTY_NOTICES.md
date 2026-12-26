# Üçüncü taraf bildirimleri

Artemis'in kendi kaynak kodu Apache License 2.0 ile lisanslıdır ([LICENSE](LICENSE)). Bu dosya,
Artemis'in kullandığı ya da Windows kurucusuna dahil edilen üçüncü taraf bileşenleri ve lisans
şartlarını belirtir. Artemis'in lisansı bu bileşenleri **kapsamaz**; her biri kendi lisansıyla
dağıtılır. Lisans metinleri [`LICENSES/`](LICENSES) klasöründedir ve kurucuya da girer.

## Windows kurucusuna dahil copyleft bileşenler

Kurucu (`Artemis-Setup-*.exe`) aşağıdaki bileşenleri değiştirilmemiş hâlleriyle,
`_internal\` altında ayrı dosyalar olarak içerir. Kaynak kodlarına bağlantılar aşağıdadır; Artemis'in
kendi kaynağı <https://github.com/UmutErayAltay/artemis> adresindedir.

- **Piper TTS 1.9.2** (`piper-tts`) — **GPL-3.0-or-later**
  ([LICENSES/GPL-3.0.txt](LICENSES/GPL-3.0.txt)) — kaynak: <https://github.com/OHF-Voice/piper1-gpl>.
  Kurucu bu bileşeni içerdiği için **ikili paketin bütünü GPL-3.0 şartlarıyla dağıtılır**;
  Apache-2.0 GPL-3.0 ile uyumludur. Kaynaktan kurulumda Piper `[voice]` ekstrasıyla gelir.
  Piper ses modelleri pakette yoktur; indirilen her sesin kendi model kartındaki lisansı geçerlidir.
- **PySide6 / shiboken6 6.12.0** (Qt for Python) — **LGPL-3.0**
  ([LICENSES/LGPL-3.0.txt](LICENSES/LGPL-3.0.txt), [GPL-3.0](LICENSES/GPL-3.0.txt)) —
  kaynak: <https://code.qt.io/cgit/pyside/pyside-setup.git/>. Kütüphaneler `_internal\PySide6\`
  altında ayrı DLL'lerdir; kullanıcı bunları uyumlu bir sürümle değiştirebilir.
- **edge-tts 7.3.0** — **LGPL-3.0** (`srt_composer.py` MIT) — kaynak: <https://github.com/rany2/edge-tts>.
- **PyAV** (`av`, faster-whisper bağımlılığı; Edge sesi ffmpeg yokken bununla çözülür) —
  **BSD-3-Clause** — kaynak: <https://github.com/PyAV-Org/PyAV>. PyAV tekerleği **FFmpeg**
  kütüphanelerini ayrı DLL'ler olarak içerir — **LGPL-2.1-or-later** — kaynak: <https://ffmpeg.org/download.html>.
- **certifi** — **MPL-2.0** ([LICENSES/MPL-2.0.txt](LICENSES/MPL-2.0.txt)) — kaynak:
  <https://github.com/certifi/python-certifi>.

Kurucudaki diğer Python paketleri (ör. numpy, pydantic, httpx, faster-whisper, onnxruntime, PyYAML)
MIT, BSD veya Apache-2.0 gibi serbest lisanslıdır.

## mihu turkish-stt-66m-v2 (isteğe bağlı canlı yazı) — Powered by mihu

- Model: [`mihuai/turkish-stt-66m-v2`](https://huggingface.co/mihuai/turkish-stt-66m-v2)
  (Hunters AI, mihu adıyla; destek: support@mihu.ai)
- Lisans: **mihu Community License v1.0**
  ([LICENSE](https://huggingface.co/mihuai/turkish-stt-66m-v2/blob/main/LICENSE))
- Kullanım: yalnız `voice.live_transcript: true` iken, konuşurken pet balonunda akan
  **gösterim metni** için (ADR 0047). Komut, uyandırma, yankı ve söz kesme kararlarına girmez.
  Özellik varsayılan olarak **kapalıdır**.

**Ağırlıklar bu depoda yoktur ve Artemis ile dağıtılmaz.** Özelliği açan kullanıcının makinesine,
`config/config.example.yaml`'da gösterilen sabit revision'dan
(`bc2f77287cfc3ec2568cf5ba9f9181e1a43bfff4`) çalışma sırasında doğrudan Hugging Face'ten
indirilir. Modelin pip paketi (`turkish-stt`) ve kodu kullanılmaz; Artemis modeli kendi yazdığı
ince bir sarmalayıcıyla Apache-2.0 lisanslı sherpa-onnx üzerinden çalıştırır.

Lisansın özeti (bağlayıcı olan lisans metnidir, asıl metni okuyun):

- Bütün ücretsiz kullanım (araştırma, kişisel, ticari olmayan ve ticari) modeli kullanan kişinin
  (lisans alanın) bağlı kuruluşlarıyla birlikte yıllık geliri **500.000 USD'nin altındayken**
  geçerlidir. Ticari kullanım ayrıca mihu'nun istediği kaydın yapılmasını gerektirir. Eşikte ve
  üstünde ayrı anlaşma gerekir (support@mihu.ai).
- Modeli veya çıktılarını rakip bir konuşma/temel model eğitmek için kullanmak yasaktır.
- Modeli yeniden dağıtmak veya alt lisanslamak yasaktır.
- Modele dayanan her ürün, arayüz veya belgede **"Powered by mihu"** gösterilmelidir (bu dosya, README
  ve ayarlar paneli). Lisans, modelle ya da türevleriyle birlikte dağıtılan bir NOTICE dosyasında
  lisans metninin ve bildirimlerin korunmasını ister; Artemis modeli dağıtmadığı için asıl metin
  modelin kendi deposundaki LICENSE dosyasıdır. Modeli kendiniz dağıtırsanız bu yükümlülük size düşer.
- Lisans şu durumlarda kendiliğinden sona erer: gelir eşiğine anlaşmasız ulaşmak, herhangi bir
  şartın ihlali veya mihu'ya model nedeniyle dava açmak. Sona erince kullanım durdurulmalı ve
  bütün kopyalar silinmelidir.

Özelliği etkinleştiren kişi lisansın tarafı olur ve bu şartlara uymakla yükümlüdür. Artemis'i
ticari olarak dağıtacaksanız `[stream]` ekstrasını ve canlı yazı özelliğini çıkarın ya da mihu ile
şartları ayrıca belirleyin.

## sherpa-onnx

- Lisans: Apache-2.0 — <https://github.com/k2-fsa/sherpa-onnx>
- Windows kurucusunda gelir, kaynaktan `[stream]` ekstrasıyla kurulur; canlı yazı için model
  çalıştırıcıdır. Model ağırlıkları kurucuda yoktur.

## huggingface-hub

- Lisans: Apache-2.0 — <https://github.com/huggingface/huggingface_hub>
- Yalnız `[stream]` ekstrasında, model dosyalarını sabit revision'dan indirmek için.

## 3D-Speaker CAM++ konuşmacı gömme modeli (isteğe bağlı "Sesimi tanı")

- Model: [`csukuangfj/speaker-embedding-models`](https://huggingface.co/csukuangfj/speaker-embedding-models)
  — `3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx` (sabit revision
  `7829dca2f727a909e19d85983779c16db91a8f98`, SHA-256 doğrulamalı; kaynak proje:
  [3D-Speaker](https://github.com/modelscope/3D-Speaker))
- Model lisansı: **Apache-2.0**
- Eğitim verisi: **VoxCeleb** (**CC BY 4.0**)
- Kullanım: yalnız `voice.speaker_print: true` iken bilgisayar kipinde başka sesleri yok saymak
  için (ADR 0107). Ağırlıklar bu depoda yoktur; özellik açılınca bir kez indirilir ve Apache-2.0
  lisanslı `sherpa-onnx` üzerinden yerelde, işlemcide çalışır.

## Silero VAD (konuşma algılama)

Pakete dahil model (MIT) ve lisans bildirimi için
[`artemis/channels/voice/models/silero/NOTICE`](artemis/channels/voice/models/silero/NOTICE) dosyasına bakın.

## Smart Turn v3.2 (konuşma sonu tahmini)

Pakete dahil model (BSD-2-Clause) ve lisans bildirimi için
[`artemis/channels/voice/models/smart_turn/NOTICE`](artemis/channels/voice/models/smart_turn/NOTICE) dosyasına bakın.

## DeepFilterNet3 (gürültü engelleme)

Pakete dahil model ve lisans bildirimi için
[`artemis/channels/voice/models/dfn3/NOTICE`](artemis/channels/voice/models/dfn3/NOTICE) dosyasına bakın.

## İsteğe bağlı EMA ses motoru eklentisi (`Artemis-EMA-*.zip`)

Ana Windows kurucusuna dahil değildir; kullanıcı *Ayarlar > Ses > Modeller ve ölçüm* içinden
**Kur** düğmesine bastığında ayrı yan süreç arşivi olarak indirilir ve lisans metinlerini eklenti
klasöründeki `licenses/` altında taşır (`ADR 0091`):

- **EMA Lightning 1.2.0** (`ema-lightning`, kod ve model ağırlıkları) — **Apache-2.0**
  (<https://huggingface.co/canberkkkkkk/ema-lightning>). Modelin sesi VoxCPM2 ile üretilmiş
  sentetik bir sestir (Apache-2.0); yapay zekâ tarafından üretilen konuşma olduğu dinleyicilere
  açıkça bildirilmelidir.
- **normalizer-tr** — **Apache-2.0** (Türkçe metin normalleştirme).
- **PyTorch (CPU sürümü)** (`torch`) — **BSD-3-Clause** (<https://pytorch.org/>); yalnızca
  isteğe bağlı EMA yan süreç eklentisinde bulunur.
