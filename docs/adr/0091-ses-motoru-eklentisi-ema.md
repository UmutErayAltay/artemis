# ADR 0091: İsteğe bağlı EMA ses motoru eklentisi ve kullanıcı Piper sesleri

- Tarih: 2026-11-27
- Durum: Kabul edildi
- İlgili: ADR 0075 (ürünleştirme), ADR 0081 (uygulama içi güncelleme), ADR 0088 (ses modeli sağlık yöneticisi ve Windows dağıtım hattı)

**Bağlam:** `voice.tts_backend: ema` kaynaktan kurulumda (`pip install .[ema]`, `ema-lightning==1.1.2` + `torch`) yerel Türkçe ses üretir. Paketli Windows kurucusu (`packaging/artemis.spec`) ise `torch` ve `ema_lightning` paketlerini bilinçli olarak dışlar; bu yüzden kurulu uygulamada *Ayarlar > Ses > Yanıt* altında EMA `"kurulu değil"` olarak devre dışı görünür ve kullanıcılar kullanamaz.

İki ek gereksinim vardır:

1. Ana kurucuya `torch` gömülmemelidir: CPU-only PyTorch dahi kurucuyu tüm kullanıcılar için ~250 MB'tan fazla büyütür; oysa EMA yalnızca Türkçe konuşma sentezi isteyenler için isteğe bağlıdır.
2. Kullanıcıların dondurulmuş (PyInstaller) uygulamada ayrı bir süreç dışında haricî `torch` yüklemesi güvenilir değildir: PyInstaller yalnız Artemis'in kendisinin kullandığı standart kütüphane modüllerini paketler; ayrıca dondurulmuş sürecin içine sonradan başka bir Python ortamından `torch` çekmek eksik stdlib modülü, DLL çakışması ve ABI uyumsuzluğu nedeniyle açılış/çalışma hatalarına yol açar.
3. Kullanıcılar ayrıca kendi `.onnx` / `.onnx.json` Piper ses dosyalarını veya resmi Piper ses kimliklerini uygulama içinden ekleyebilmelidir.

**Karar:**

1. **Ayrı yan süreç (sidecar) ses motoru (`artemis/channels/voice/ema_sidecar.py`, `packaging/ema_sidecar.spec`):**
   - Eklenti ayrı bir PyInstaller `onedir` paketi (`artemis-ema/artemis-ema.exe`, `console=False`, `upx=False`) olarak derlenir. CPU-only PyTorch (`torch` CPU tekerleği), `ema-lightning==1.1.2` (8.6M parametre CPU'da hızlıdır), `normalizer-tr` ve üçüncü taraf lisans metinleri (`licenses/`) bu klasörde yer alır.
   - Çalışma anında ağ çağrısı olmaması için Hugging Face modeli (`canberkkkkkk/ema-lightning`: `config.json`, `ema.pt`, `decoder.pt`) derleme sırasında `<addon>/hf` önbellek düzeninde pakete önceden yerleştirilir ve yan süreç `HF_HUB_OFFLINE=1` + `HF_HOME=<addon>/hf` ile çalışır.
   - İletişim ikili çerçeveli stdio protokolüyle yürür:
     - `stdin`: UTF-8 JSON satırları (`{"id": n, "text": "..."}`; `{"cmd": "quit"}` temiz çıkış).
     - `stdout` (yalnız `sys.stdout.buffer`; tüm kitaplık çıktıları ve uyarılar `sys.stderr`'e yönlendirilir): 4 bayt little-endian uzunluk + `PCM s16le mono 24000 Hz` baytları; 0 uzunluklu çerçeve isteği sonlandırır.
     - `stderr`: hata durumunda `{"id": n, "error": "<TypeName>"}` JSON satırı ve ardından `stdout`'a 0 uzunluklu bitiş çerçevesi.
   - `EmaSynthesizer` (`artemis/channels/voice/adapters.py`) geliştirme ortamında `ema_lightning` süreç içi içe aktarılabiliyorsa mevcut yolu korur. Aksi hâlde kurulu yan süreç yürütücüsü varsa tembel (lazy) başlayan uzun ömürlü alt süreç olarak çalıştırır (kabuk yok, sabit `argv`, sınırlı `child_environment()`, Windows'ta `CREATE_NO_WINDOW`). İptalde süreç sonlandırılıp sonraki istekte yeniden başlatılır; `close()` önce `quit` gönderir, 2 sn içinde kapanmazsa süreci sonlandırır. İkisi de yoksa kullanıcıyı *Ayarlar > Ses > Modeller ve ölçüm*'e yönlendiren `RuntimeError` fırlatır.

2. **İsteğe bağlı indirme, doğrulama ve atomik kurulum (`artemis/channels/voice/ema_addon.py`, `artemis/channels/voice/model_health.py`, `artemis/channels/desktop/voice_model_manager.py`):**
   - Konum: Windows'ta `%LOCALAPPDATA%\Artemis\engines\ema\`, Linux/diğerlerinde `~/.local/share/artemis/engines/ema/` (`artemis/config/paths.py`).
   - Kaynak yalnızca sabit kodlu GitHub Releases adresidir: `https://github.com/UmutErayAltay/artemis/releases/download/v<sürüm>/Artemis-EMA-<sürüm>.zip` ve aynı sürümün `SHA256SUMS.txt` dosyası (yapılandırmadan URL alınmaz; yalnızca HTTPS yönlendirmeleri kabul edilir; üst indirme sınırı bu eklenti için 600 MB'tır).
   - Güvenlik sırası: geçici dosyaya indir → `SHA256SUMS.txt` içindeki beklenen SHA-256 özetiyle karşılaştır (eksik satır veya uyuşmazlıkta sil ve reddet) → zip-slip (`..`, mutlak yol, sürücü harfi, sembolik bağlantı) denetimli geçici klasöre aç → atomik yeniden adlandırma ile hedefe yerleştir. Doğrulama tamamlanmadan hiçbir dosya çalıştırılmaz.
   - *Ayarlar > Ses > Modeller ve ölçüm* altında `"EMA ses motoru (Türkçe, yerel)"` girişi Kur / Kaldır / Doğrula işlemleriyle yer alır; *Ayarlar > Ses > Yanıt* altındaki EMA seçeneği süreç içi paket veya eklenti yürütücüsü mevcut olduğunda otomatik etkinleşir.

3. **CI sürüm hattı (`.github/workflows/release-windows.yml`, `scripts/smoke_test_ema_sidecar.py`):**
   - Ana paket derlendikten sonra ayrı bir `.venv-ema` sanal ortamında CPU-only PyTorch ve `ema-lightning==1.1.2` ile `packaging/ema_sidecar.spec` derlenir, model dosyaları `hf/` altına indirilir, `smoke_test_ema_sidecar.py` ile canlı PCM üretimi ve `quit` çıkışı sınanır.
   - SignPath gizli anahtarları tanımlıysa `artemis-ema.exe` aynı imzalama adımından geçer; ardından `Artemis-EMA-<sürüm>.zip` paketlenir, SHA-256 özeti `SHA256SUMS.txt`'ye eklenir ve GitHub Release varlığı olarak yüklenir.

4. **Kullanıcı tarafından kurulan Piper sesleri (`artemis/channels/voice/model_health.py`, `artemis/channels/desktop/voice_model_manager.py`):**
   - *Dosyadan Piper sesi ekle…*: Kullanıcının seçtiği `.onnx` dosyası ve yanındaki `.onnx.json` dosyası doğrulanır (JSON sözdizimi ve `audio.sample_rate > 0`), onay olmadan üzerine yazılmaz ve `<config dir>/models/` altına atomik olarak kopyalanır.
   - *Piper ses kimliği ile indir*: `_PIPER_VOICE_RE` desenine uyan resmi herhangi bir Piper ses kimliği (ör. `de_DE-thorsten-medium`) mevcut Hugging Face indiricisiyle doğrulanıp `<config dir>/models/` altına indirilir; eklenen sesler Piper ses listesinde doğrudan görünür.

5. **Lisans ve şeffaflık:**
   - EMA Lightning kodu ve ağırlıkları **Apache-2.0** (sentetik VoxCPM2 sesi, Apache-2.0; yapay zekâ üretimi konuşma olduğunun dinleyicilere bildirilmesi gerektiği belirtilir), `normalizer-tr` **Apache-2.0**, PyTorch **BSD-3-Clause** lisanslıdır; lisans metinleri eklenti klasöründe taşınır ve `THIRD_PARTY_NOTICES.md` güncellenir.

**Güvenlik modeli:**
- Varsayılan kapalı ve ağsız: eklenti ve yeni Piper sesleri yalnızca kullanıcı açıkça **Kur** / **İndir** düğmesine bastığında ağa çıkar.
- Sabit sürüm ve kaynak: EMA eklentisi yalnızca uygulamanın kendi sürümüne bağlı GitHub Releases adresinden ve `SHA256SUMS.txt` doğrulamasıyla iner; çalışma anında `HF_HUB_OFFLINE=1` zorunludur.
- Yan sürece yalnızca `child_environment()` aktarılır; API anahtarları veya bot token'ları alt sürece geçmez.
- Arşiv açma ve dosya içe aktarma yol kaçışı (zip-slip, `..`, sembolik bağlantı) ve JSON şema denetimiyle korunur.

**Boyut tahmini:** Ana kurucu değişmez (~0 MB ek yük). İsteğe bağlı EMA eklenti arşivi CPU-only PyTorch + `ema-lightning` + `normalizer-tr` + model ağırlıklarıyla yaklaşık ~250–350 MB düzeyindedir.

**Test planı:**
- `tests/test_ema_sidecar.py`: geçici dizinde konuşan sahte yan süreç betiğiyle normal akış, hata çerçevesi, akış ortasında iptal (öldürüp tembel yeniden başlatma), süreç çökmesi (kilitlenmeden `RuntimeError`), `close()` ile `quit` ve zaman aşımı sonrası zorla sonlandırma, `serve()` birim testleri, platform yol yardımcıları.
- `tests/test_ema_addon.py`: sürüm URL doğrulama, `SHA256SUMS.txt` ayrıştırma, SHA uyuşmazlığı reddi, zip-slip / sembolik bağlantı reddi, boyut sınırı, başarılı kurulum / kaldırma düzeni ve *Ayarlar > Ses > Yanıt* EMA açılır liste durumları (sahte getirici ile sıfır gerçek ağ).
- `tests/test_piper_user_voices.py`: yerel `.onnx` + `.onnx.json` içe aktarma, eksik/bozuk JSON reddi, üzerine yazma koruması, kimlikle indirme URL ve `_PIPER_VOICE_RE` doğrulaması, arayüz entegrasyonu.
- `tests/test_release_workflow.py`: EMA yan süreç derleme, duman testi, SignPath kancası, zip ve `SHA256SUMS.txt` adımlarının doğrulanması.

**Windows elle doğrulama listesi (CI / yerel Windows makine):**
1. Gerçek Windows ortamında `packaging/ema_sidecar.spec` PyInstaller derlemesinin hatasız `dist/artemis-ema/artemis-ema.exe` üretmesi ve `smoke_test_ema_sidecar.py` testini geçmesi.
2. Yayımlanmış bir GitHub Release üzerinden *Ayarlar > Ses > Modeller ve ölçüm* içindeki **Kur** ve **Kaldır** düğmelerinin gerçek indirme, ilerleme ve SHA-256 doğrulamasını tamamlaması.
3. Kurulan yan süreçle *Sesi Test Et / Önizle* ve canlı sesli sohbette duyulabilir Türkçe konuşma üretimi ile barge-in iptal gecikmesinin doğrulanması.
4. Yerel dosya seçiciden (`.onnx` + `.onnx.json`) ve kimlikle gerçek Piper sesi eklemenin *Yanıt > Piper sesi* listesinde hemen seçilip ses vermesi.

**Sonuç:** Ana Artemis kurucusu küçük kalır; isteyen kullanıcılar tek tıkla SHA-256 doğrulamalı yerel Türkçe EMA ses motorunu ve özel/resmi Piper seslerini güvenle ekleyebilir.

**Ek karar 2026-12-07 (sürüm güncellemesi ve ağaç dışı sürüm işaretçisi):**
- Her yayında yan süreç yeniden derlendiğinden uygulamaya gömülü `EMA_ZIP_SHA256`, `EMA_EXE_SHA256` ve `EMA_TREE_SHA256` özetleri sürümden sürüme değişir; oysa kurucu kullanıcı verisindeki `%LOCALAPPDATA%\Artemis\engines\ema\` klasörüne dokunmaz. Uygulama güncellendiğinde eski sürümde kurulmuş EMA eklentisinin yeni gömülü özetlerle uyuşmaması kurcalama değil, beklenen sürüm uyumsuzluğudur.
- `install_ema_addon`, atomik klasör takasından sonra kurulan sürümü eklenti ağacının dışındaki kardeş dosyaya (`ema_addon_version_file()` → `<üst>/ema.version`) atomik olarak yazar; `remove_ema_addon` bu işaretçiyi de siler. İşaretçi `ema_addon_dir()` dışında kaldığı için ağaç özeti (`tree_digest`) işaretçiden etkilenmez.
- Doğrulama kesinlikle gevşetilmez: `verify_ema_executable` ve `verify_ema_tree` her zaman önce çalışır ve uyuşmazlıkta yürütülebilir dosya işaretçide ne yazdığına bakılmaksızın asla başlatılmaz. Yalnızca doğrulama başarısız olduğunda işaretçi eksikse (0.2.8 kurulumları) veya çalışan sürümden farklıysa hata kurcalama (`corrupt`) yerine sürüm uyumsuzluğu (`outdated` / `version_mismatch`, *Güncelleme gerekli*) olarak bildirilir ve kullanıcı *Ayarlar > Ses > Modeller ve ölçüm* altından tek tıkla **Güncelle** ile yeni sürümün imzalı/sabitlenmiş eklentisini atomik olarak kurar. İşaretçi çalışan sürümle eşleşirken özet uyuşmazsa mevcut `corrupt` / kurcalama yolu aynen korunur; özetler zaten eşleşiyorsa işaretçi farkı işlemi engellemez. Performans için `inventory_voice_models` ~300 MB eklenti ağacını özetlemez, yalnız sürüm işaretçisini okur; tam yürütücü+ağaç özet doğrulaması açık `verify_voice_model` çağrısında ve yan süreç başlatılırken çalışır.

**Ek karar 2026-12-07 (EMA eklenti sürümünün ana uygulama sürümünden ayrılması):**
- EMA yan süreç eklentisi (~280 MB sıkıştırılmış, CPU PyTorch + ağırlıklar) artık ana uygulama (`pyproject.toml` / `v*`) ile her sürümde yeniden derlenmez. `artemis/channels/voice/ema_pin.py` eklentinin kendi `EMA_ADDON_VERSION` ve `EMA_RELEASE_TAG` sabitlerini taşır; bağımsız eklenti yayınları `.github/workflows/release-ema-addon.yml` (`ema-v*` veya `workflow_dispatch`) ile derlenir, imzalanır ve `ema_addon_pin.json` manifesti üretir.
- Ana uygulama release hattı (`.github/workflows/release-windows.yml`) PyInstaller paketlemesinden önce `scripts/package_ema_addon.py --apply-pin packaging/ema_addon_pin.json artemis/channels/voice/ema_pin.py` ile sabitlenmiş sürümü ve SHA-256 özetlerini gömer; `ema_addon.py`, `ema_synthesizer.py`, `model_health.py` ve `model_inventory.py` çalışan Artemis sürümü yerine `EMA_ADDON_VERSION` / `EMA_RELEASE_TAG` hedefler. Böylece ana uygulama `0.2.12` -> `0.2.13` güncellendiğinde `EMA_ADDON_VERSION` değişmediyse kullanıcının kurulu `0.2.12` EMA eklentisi `ok` kalır ve ~280 MB gereksiz yeniden indirme tetiklenmez.
