# ADR 0094 — Fark (delta) güncellemesi

- Tarih: 2026-12-06
- Durum: Kabul edildi; Faz 0 ve Faz 1 uygulandı (2026-12-09)
- İlgili: [ADR 0075](0075-urunlestirme-plani.md) (ürünleştirme), [ADR 0081](0081-uygulama-ici-guncelleme.md) (uygulama içi güncelleme), [ADR 0091](0091-ses-motoru-eklentisi-ema.md) (EMA eklentisi ve ağaç özeti), [Fark güncelleme araştırma notu](../FARK_GUNCELLEME_ARASTIRMA.md)

## Bağlam

Bugün paketlenmiş Windows kurulumu (`%LOCALAPPDATA%\Programs\Artemis`) yeni bir sürüm çıktığında
[artemis/update_check.py](../../artemis/update_check.py) üzerinden tüm Inno Setup kurucusunu
(`Artemis-Setup-<sürüm>.exe`, ~172 MB; yerel 0.2.8 derlemesi 172.394.078 B) indiriyor, GitHub API'sinden gelen SHA-256 özetiyle
doğruluyor ve kurulum sihirbazını açıyor (ADR 0081). Oysa tipik bir kod sürümünde `artemis/`
altındaki saf Python kaynaklarının tamamı yalnızca ~3,43 MB'tır; kurucunun büyük bölümü nadiren
değişen yerel kütüphaneler (`PySide6`, `onnxruntime`, `ctranslate2`, `livekit`, `numpy`, `av`) ve
19,60 MB'lık gömülü ONNX ses modelleridir.

Hedef, mobil uygulama güncellemesine benzer biçimde **yalnız değişen parçaları indirip sessizce
uygulamak**, buna karşın:

1. Mevcut tam kurucuyu (`Artemis-Setup-<sürüm>.exe`) yedek (fallback) olarak korumak,
2. `CLAUDE.md` güvenlik kurallarından ödün vermemek (özellikle Kural 5: doğrulanmadan başarı yok),
3. SHA-256 / SignPath Authenticode bütünlüğünü ve gömülü paket-ağacı özetlerini (`ema_pin.py` ve
   ana uygulama ağaç özeti) yama sonrasında geçerli tutmaktır.

Ayrıntılı teknik karşılaştırma, ölçüm yöntemi ve kaynak bağlantıları
[Fark güncelleme araştırma notunda](../FARK_GUNCELLEME_ARASTIRMA.md) yer alır.

## Değerlendirilen Seçenekler

### Seçenek A — Velopack (Squirrel.Windows halefi)
- **Artılar:** MIT lisanslı, olgun Rust güncelleyici (`Update.exe`), Zstandard/bsdiff tabanlı çok
  küçük fark paketleri (~1–5 MB tahmini; doğrulanmadı), çoklu sürüm atlamada ardışık delta ve
  otomatik tam paket yedeği.
- **Eksiler (Artemis açısından engelleyici):**
  - **SignPath Foundation uyumsuzluğu:** `vpk pack` paketleme sırasında `--signTemplate` ile senkron
    imzalama bekler; Artemis'in ücretsiz SignPath Foundation + GitHub Actions akışı ise manuel web
    onayıyla çalışır ve yerel anahtar vermez (bu akışın `vpk pack` ile uyumu doğrulanmadı).
  - **Dizin değişikliği ve göç:** Velopack `%LOCALAPPDATA%\<packId>\current` düzenini zorlar; mevcut
    Inno Setup kurulumu `%LOCALAPPDATA%\Programs\Artemis` altındadır. Inno Setup için yerleşik göç
    yoktur, HKCU `Run` açılış kaydı (`autostart.py`) etkilenir ve tam Inno Setup kurucusunun
    fallback olarak kalmasıyla çakışır.
  - **Ek araç zinciri:** CI'a .NET SDK + `vpk`, uygulamaya Rust/PyO3 `velopack` paketi ve
    `packaging/entry.py` en başına `velopack.App().run()` kancası (`-m` öykünmesiyle etkileşimli)
    eklenir.

### Seçenek B — Kendi çözümümüz: dosya bazlı SHA-256 manifest + hafif güncelleyici süreç (iki fazlı)
- **Faz 1 (B1 — dosya bazlı manifest + ön-üretilmiş fark zip'i):** CI her sürümde imzalama sonrası
  `Artemis-Manifest-<sürüm>.json` (dosya başına SHA-256 + `tree_sha256`) ve son `K` sürüm (ör. 3)
  için yalnız değişen dosyaları + silinen yol listesini içeren `Artemis-Delta-<eski>-to-<yeni>.zip`
  üretir. Kod-odaklı sürümde indirme tahmini **~15–35 MB**'a (%80–90 azalma; doğrulanmadı) iner.
- **Faz 2 (B2 — büyük `.exe`'ler için `zstd` dosya-içi ikili fark hibriti):** `Artemis.exe` ve
  `artemis-cli.exe` içindeki `PYZ` her sürümde değiştiği için bu iki dosya delta zip'inde
  `zstd --patch-from` yamasıyla taşınır; imzalı baytlar birebir yeniden kurulur. Kod-odaklı sürümde
  indirme tahmini **~2–6 MB**'a (%96–98 azalma; doğrulanmadı) iner.
- **Artılar:** Kurulum dizini (`%LOCALAPPDATA%\Programs\Artemis`), HKCU `Run` açılış kaydı, Inno
  Setup tam kurucu fallback'i ve SignPath `<zip-file>` derin imzalama akışı hiç bozulmaz; mevcut
  `ema_addon.py` (`safe_extract_zip`, HTTPS-only alan adı kilidi, atomik dizin değişimi) ve
  `ema_pin.py` (`tree_digest`) güvenlik kodları doğrudan yeniden kullanılır; çalışma zamanına ilk
  fazda sıfır yeni dış bağımlılık eklenir.
- **Eksiler:** Küçük güncelleyici yardımcı sürecin (`artemis-updater.exe`) ve atomik swap/rollback
  durum makinesinin tarafımızdan yazılıp Windows'ta test edilmesi gerekir.

### Seçenek C — Tam kurucu veya tam arşiv üzerinde ikili fark (`bsdiff` / `zstd --patch-from`)
- Inno Setup kurucusu `Compression=lzma2` + `SolidCompression=yes` kullandığından `.exe` kurucusu
  üzerinde ikili fark pratikte **işe yaramaz** (~%0 tasarruf; doğrulanmadı).
- Sıkıştırılmamış `.tar` üzerinde alınırsa indirme ~2–6 MB'a (doğrulanmadı) inebilir; ancak kurulu
  dosyalardan birebir deterministik `old.tar` kurma kırılganlığı taşır (tek eksik/değişmiş dosya
  tüm yamayı kırar), aradan sürüm atlamada zayıftır ve yine Seçenek B'deki yardımcı güncelleyici +
  atomik swap mekanizmasını gerektirir.

## Karar (Öneri)

**Seçenek B (iki fazlı kendi fark güncelleme hattımız)** önerilir; mevcut tam Inno Setup kurucusu
(`Artemis-Setup-<sürüm>.exe`) her koşulda yedek (fallback) olarak korunur.

Temel gerekçeler:
1. **SignPath Foundation ve SmartScreen uyumu:** Mevcut GitHub Actions + manuel onaylı SignPath
   akışına ek imzalama katmanı veya yerel sertifika anahtarı gerekmeden tek `<zip-file>` derin
   imzalamayla oturur; `Artemis.exe` ve `artemis-cli.exe` imzaları delta sonrası birebir korunur.
2. **Sıfır dizin göçü ve doğal fallback:** `%LOCALAPPDATA%\Programs\Artemis` değişmediği için eski
   kullanıcılar kesintisiz güncellenir, HKCU `Run` açılış kaydı bozulmaz ve delta başarısız olursa
   aynı dizine kurulan `Artemis-Setup-<sürüm>.exe` (istenirse `/VERYSILENT /SUPPRESSMSGBOXES
   /CLOSEAPPLICATIONS /NORESTART` ile) sorunsuz devreye girer.
3. **Bütünlük ve gömülü ağaç özeti güvencesi:** Güncelleme önce ayrı bir staging klasöründe
   kurulur; swap öncesinde tüm hedef ağaç `ema_pin.tree_digest()` ile aynı algoritmayla doğrulanır
   (`tree_digest(staging) == manifest.tree_sha256`). Artık dosya (ör. eski `.dist-info`) kalması
   yapısal olarak imkânsızdır; yeni süreç sağlıklı açılmadan yedek silinmez ve başarı raporlanmaz.

## Güvenlik ve Bütünlük Kuralları

1. **Kaynak ve özet doğrulaması:** Tüm indirmeler yalnız `https://github.com/UmutErayAltay/artemis/releases/download/`
   önekli, HTTPS yönlendirmeli (`github.com` / `githubusercontent.com` izin listeli), boyut sınırlı
   ve GitHub API `asset.digest` (`sha256:...`) ile birebir doğrulanmış varlıklardan yapılır.
2. **Sürüm düşürme ve karışık paket reddi:** `parse_version(to_version) > parse_version(current_version)`
   ve `delta.from_version == current_version` şartı zorunludur.
3. **Sıkı arşiv açma:** `ema_addon.py`'deki `safe_extract_zip` kuralları (zip-slip, ADS, ayrılmış
   Windows aygıt adları, sondaki nokta/boşluk, symlink, dosya/bayt sınırı) ortak güvenli arşiv
   modülüne taşınır ve fark paketlerinde zorunlu uygulanır.
4. **Atomik değişim, geri alma ve doğrulanmış başarı:**
   - Staging klasörü tam doğrulanmadan (`tree_digest`) çalışan kurulum klasörüne dokunulmaz.
   - Güncelleyici yardımcı süreç, ana `Artemis.exe` ve tüm alt süreçlerin kapanmasını sınırlı zaman
     aşımıyla bekler; kilit kalkmazsa kurulumu değiştirmeden çıkar.
   - Değişim `Artemis` → `.Artemis-backup-<eski>` ve `.Artemis-staging-<yeni>` → `Artemis` olarak
     yapılır; hata veya yeni sürümün açılış sağlık denetiminden geçememesi hâlinde yedek geri
     yüklenir (`CLAUDE.md` Kural 5).
5. **Kullanıcı onayı ve gizlilik:** Varsayılan davranış ADR 0081'deki gibi kullanıcının açık
   onayıyla indirme/uygulamadır; arka planda otomatik indirme eklenecekse yalnızca varsayılanı
   kapalı (opt-in) bir ayar olarak sunulur (`docs/PRIVACY.md` ile uyumlu).
6. **EMA pin tutarlılığı:** EMA yan süreç kodu ve model sabiti değişmediği sürümlerde CI'ın EMA'yı
   yeniden derleyip `ema_pin.py` özetlerini gereksiz değiştirmemesi gerekir; EMA gerçekten
   güncellendiğinde kullanıcıya açık *"EMA eklentisi güncellenmeli"* bildirimi sunulur.

## Uygulama Planı (Adım Adım, Kod Yok)

1. **Faz 0 — Deterministik derleme ve gerçek boyut ölçümü:**
   - `packaging/artemis.spec` içinde `upx=False` (`ema_sidecar.spec` ile tutarlı) yapılır;
     `.github/workflows/release-windows.yml` ve `scripts/build_windows.ps1` içinde
     `PYTHONHASHSEED=0` ile `SOURCE_DATE_EPOCH` sabitlenir.
   - Aynı commit'in iki derlemesinde 0 bayt fark üretildiği doğrulanır; ardından iki gerçek sürüm
     derlemesi üzerinde B1 (dosya bazlı) ve B2 (`zstd` hibrit) fark boyutları ölçülür.
   - SignPath derin imzalama (`<zip-file>` XML ile `Artemis.exe`, `artemis-cli.exe`,
     `artemis-updater.exe`) politikası ve EMA pin sürüm ayrıştırması netleştirilir.
2. **Faz 1 — Manifest, ön-üretilmiş dosya-bazlı fark paketi ve atomik güncelleyici (B1):**
   - Ortak ağaç özeti ve güvenli zip açma yardımcıları (`ema_pin.tree_digest`, `ema_addon.safe_extract_zip`)
     paylaşılan dahili bir modüle çıkarılır.
   - CI'da imzalama sonrası `Artemis-Manifest-<sürüm>.json` ve son 3 sürüm için
     `Artemis-Delta-<eski>-to-<yeni>.zip` üreten betik eklenir; `SHA256SUMS.txt` ve GitHub Release
     varlıkları güncellenir.
   - Küçük, bağımsız güncelleyici yardımcı (`artemis-updater.exe`) ve staging → `tree_digest` →
     PID bekleme → atomik swap → sağlık kontrolü → rollback/temizlik akışı yazılır.
   - `artemis/update_check.py` ve Ayarlar > Güncelleme arayüzü, uygun delta varlığını otomatik seçip
     uyumsuzluk/hata durumunda tam `Artemis-Setup-<sürüm>.exe` kurucusuna (sessiz kurulum
     seçeneğiyle) düşecek şekilde genişletilir.
   - `HKCU\...\Uninstall\{8D6D4A7E-...}_is1\DisplayVersion` değerinin fark yamasında güncellenmesi
     veya belgeyle sınırlandırılması karara bağlanır.
   - İzole birim testleri (`tmp_path` üzerinde gerçek dosya ağaçları, kilitli dosya, bozuk özet,
     zip-slip, rollback, fallback senaryoları; sıfır gerçek ağ) ve gerçek Windows kabul testi yapılır.
3. **Faz 2 — Yürütülebilir dosya-içi ikili fark optimizasyonu (B2):**
   - Faz 0/1 ölçümlerine göre B1 boyutu (~15–35 MB tahmin) hâlâ yüksek bulunursa, delta paketinde
     `Artemis.exe` ve `artemis-cli.exe` için `zstd` sözlük tabanlı yama (`zstandard`, `max_window_size`
     sınırlı) eklenir; yeniden kurulan imzalı ikililerin SHA-256 ve Authenticode geçerliliği
     doğrulanır.
4. **Faz 3 — İsteğe bağlı mobil benzeri arka plan deneyimi (opt-in):**
   - Varsayılan kapalı "Güncellemeyi arka planda hazırla" ayarı; hazır olduğunda tepsi/ayarlar
     bildirimiyle tek tıkla "Yeniden başlat ve uygula" (tamamen sessiz, sihirbazsız).

## Değişmeyenler

- `SafetyGate`, taint/gizlilik kuralları ve araç kayıt sistemi değişmez; güncelleme LLM aracı
  değildir.
- Kullanıcı verileri `%APPDATA%\Artemis` altında, EMA eklentisi `%LOCALAPPDATA%\Artemis\engines\ema`
  altında kalır; kurulum klasörüne kullanıcı verisi yazılmaz.
- Tam Inno Setup kurucusu (`Artemis-Setup-<sürüm>.exe`) her sürümde yayımlanmaya devam eder.

## Açık Kararlar (Proje Sahibi İçin)

1. **Arka plan indirme varsayılanı:** Güncelleme indirimi varsayılan olarak yalnızca kullanıcının
   açık tıklamasıyla mı başlasın (mevcut `PRIVACY.md` / ADR 0081 ilkesi), yoksa opt-in arka plan
   hazırlama Faz 1'de mi yoksa Faz 3'te mi gelsin?
2. **Faz 1 → Faz 2 eşiği:** Faz 0 gerçek ölçümünde B1 boyutu örneğin 20–25 MB çıkarsa yeterli mi,
   yoksa doğrudan Faz 2 (`zstd` hibriti, ~2–6 MB hedefi) planlansın mı?
3. **EMA yan süreç yeniden derleme politikası:** EMA kodu/modeli değişmeyen sürümlerde önceki EMA
   paketi ve pin özetinin korunması (böylece kurulu EMA'nın ana uygulama güncellemesinde bozulmaması)
   onaylanıyor mu?
4. **Geriye dönük delta penceresi (`K`):** CI her sürümde kaç önceki sürümden (`K = 3` önerilir)
   fark paketi üretsin?
5. **SignPath derin imzalama zamanlaması:** SignPath Foundation onayı gelene dek fark güncellemesi
   imzasız + SHA-256 doğrulamalı mı açılacak, yoksa onay sonrası derin imzalamayla birlikte mi
   yayına alınacak?

## Uygulama notu (2026-12-09)

- Faz 0: UPX kapalı, `PYTHONHASHSEED=0` ve `SOURCE_DATE_EPOCH` (commit zamanı) sabit. Aynı ağacın iki
  yerel derlemesinde 2650 dosyanın tümü birebir aynı çıktı.
- Faz 1: `artemis/safe_archive.py` (ortak güvenli zip), `artemis/update_delta.py` (manifest, fark
  paketi, hazırlık klasörü, değişim ve geri alma), `artemis/updater_main.py` (tek dosyalık
  `artemis-updater.exe`), `artemis/delta_update_client.py` (varlık seçimi, indirme, kurucuya geri
  düşme), `scripts/make_update_assets.py` ve release iş akışı adımları.
- Manifest kurulum klasörünün tamamını değil PyInstaller ağacını kapsar; Inno'nun `unins000.*`
  dosyaları yönetilmez ve korunur. `_internal` altındaki manifest dışı dosyalar kurucudaki
  `[InstallDelete]` kuralı gibi temizlenir; kaldırıcı da `_internal`'i tümüyle siler.
- İlk fark paketi, manifest yayımlayan ilk sürümden (0.2.14) sonraki sürümde oluşur; daha eski
  kurulumlar tam kurucuyla güncellenir. Kurucu imzalanırken iç exe'ler imzalanmıyor; derin imzalama
  gelirse manifest imzalamadan sonra üretilmelidir.
- Sağlık denetimi: yeni `Artemis.exe` 20 sn içinde sıfır dışı kodla çıkarsa eski sürüme dönülür.
- Uninstall kaydındaki `DisplayVersion` güncelleyici tarafından (yalnız anahtar varsa) yazılır.
