# Fark (Delta) Güncelleme Araştırma Notu

> **Tarihsel not (K12):** Bu araştırma yazıldığında CI SignPath ile imzalıyordu; [ADR 0096](adr/0096-kod-imzalama-kaldirildi.md) imza yolunu kaldırdı. Aşağıdaki SignPath/imza ifadeleri o günkü planı anlatır, bugünkü CI'yı değil.

- **Tarih:** 2026-12-06
- **İlgili ADR:** [ADR 0094 — Fark (delta) güncellemesi](adr/0094-fark-guncellemesi.md) (Durum: Önerildi)
- **İlgili belgeler:** [PACKAGING.md](PACKAGING.md), [ADR 0096](adr/0096-kod-imzalama-kaldirildi.md), [ADR 0075](adr/0075-urunlestirme-plani.md), [ADR 0081](adr/0081-uygulama-ici-guncelleme.md), [ADR 0091](adr/0091-ses-motoru-eklentisi-ema.md)
- **Kapsam:** Bu belge yalnızca mimari araştırma ve ölçüm/karşılaştırma notudur; kod değişikliği içermez. Doğrudan doğrulanamayan dış iddialar ve yerel derleme olmadığı için ölçülemeyen boyutlar açıkça **"doğrulanmadı"** olarak işaretlenmiştir.

---

## 1. Mevcut Durum ve Kısıtlar (Depodan Doğrulanan Gerçekler)

Artemis'in mevcut Windows dağıtım ve güncelleme hattı aşağıdaki bileşenlerden oluşur:

1. **Paketleme ([packaging/artemis.spec](../packaging/artemis.spec), [PACKAGING.md](PACKAGING.md)):**
   - PyInstaller `6.11.1` ile `onedir` düzeninde (`dist/Artemis/`) derlenir.
   - `noarchive=False` (varsayılan) ve `upx=True` ayarlıdır.
   - Tüm saf Python bayt kodu (`artemis`, `bench`, standart kütüphane ve üçüncü taraf saf Python modülleri) tek bir `PYZ` arşivine sıkıştırılır ve bu arşiv **hem `Artemis.exe` (pencereli) hem `artemis-cli.exe` (konsol) içine ayrı ayrı gömülür**.
   - `_internal/` altında ağır yerel kütüphaneler (`PySide6-Essentials==6.12.0`, `onnxruntime==1.31.0`, `faster-whisper==1.2.1` + `ctranslate2` + `av`/FFmpeg, `livekit==1.1.20`, `numpy==2.5.3`, `piper-tts==1.8.0`, `sounddevice`, `python312.dll`), gömülü ses modelleri (`dfn3_step.onnx` 8,59 MB, `silero_vad.onnx` 2,33 MB, `smart-turn-v3.2-cpu.onnx` 8,68 MB; toplam **19,60 MB**), çeviri/arayüz verileri, lisanslar, `base_library.zip` ve `artemis_tr-<sürüm>.dist-info/` bulunur.
   - Kurulumda `Artemis.exe` açılırken [packaging/entry.py](../packaging/entry.py) `sys.executable` değerini `artemis-cli.exe` yapar ve alt süreçler için kısıtlı `-m` öykünmesi sunar (`artemis.*` ve `bench.model_testi`).
2. **Kurucu ([packaging/artemis.iss](../packaging/artemis.iss)):**
   - Inno Setup 6 ile `Compression=lzma2` ve `SolidCompression=yes` kullanılarak `Artemis-Setup-<sürüm>.exe` (~172 MB) üretilir.
   - Kullanıcı başına kurulum: `DefaultDirName={localappdata}\Programs\Artemis`, `PrivilegesRequired=lowest`, `DisableDirPage=yes`, `AppId={{8D6D4A7E-4D1B-4C9A-9D5F-3B2E7A1C6F04}`.
   - `[InstallDelete]` her kurulumda `{app}\_internal` dizinini siler (0.2.7'deki eski `dist-info` birikmesi düzeltmesi).
   - Kullanıcı verileri `%APPDATA%\Artemis` ([artemis/config/paths.py](../artemis/config/paths.py)), isteğe bağlı EMA yan süreci `%LOCALAPPDATA%\Artemis\engines\ema` altındadır; kurulum dizini kullanıcı verisi barındırmaz.
   - Windows açılış kaydı ([artemis/channels/autostart.py](../artemis/channels/autostart.py)) HKCU `Run` altında doğrudan `%LOCALAPPDATA%\Programs\Artemis\Artemis.exe` yolunu yazar ve yol değişirse durumu `stale` olarak işaretler.
3. **Mevcut güncelleyici ([artemis/update_check.py](../artemis/update_check.py), [artemis/channels/desktop/update_section.py](../artemis/channels/desktop/update_section.py), [artemis/channels/desktop/window_restart.py](../artemis/channels/desktop/window_restart.py)):**
   - Kullanıcının açık tıklamasıyla `https://api.github.com/repos/UmutErayAltay/artemis/releases/latest` uç noktasını sorgular (telemetri yok).
   - `^Artemis-Setup-\d+(\.\d+)*\.exe$` desenine uyan, `https://github.com/UmutErayAltay/artemis/releases/download/` önekli, 1 B–1,5 GB arası ve GitHub API `digest` (`sha256:<64 hex>`) alanı dolu ilk varlığı seçer.
   - `.part` dosyasına indirir, tam bayt sayısı ve SHA-256 doğrulamasından sonra atomik `os.replace` yapar; `leave_settings` onayından sonra `QProcess.startDetached` ile Inno Setup sihirbazını başlatır ve Artemis kapanır.
4. **CI, imzalama ve gömülü ağaç özeti ([.github/workflows/release-windows.yml](../.github/workflows/release-windows.yml), [scripts/package_ema_addon.py](../scripts/package_ema_addon.py), [artemis/channels/voice/ema_pin.py](../artemis/channels/voice/ema_pin.py), [artemis/channels/voice/ema_addon.py](../artemis/channels/voice/ema_addon.py)):**
   - SignPath Foundation başvurusu beklemededir (CODE_SIGNING_POLICY.md; ADR 0096 ile kaldırıldı). Gizli anahtarlar tanımlandığında CI, `actions/upload-artifact@v4` + `signpath/github-action-submit-signing-request` ile (manuel onaylı) önce `artemis-ema.exe`, ardından `Artemis-Setup-<sürüm>.exe` dosyalarını imzalar ve `Get-AuthenticodeSignature` ile doğrular. Onay sonrası `Artemis.exe` ve `artemis-cli.exe` için derin imzalama planlanmaktadır.
   - EMA eklentisi ana uygulamadan önce derlenir; `package_ema_addon.py --pin`, `EMA_ZIP_SHA256`, `EMA_EXE_SHA256` ve tüm eklenti dizininin sıralı `(posix_göreli_yol\x00sha256\n)` karması olan `EMA_TREE_SHA256` değerlerini `artemis/channels/voice/ema_pin.py` içine yazar.
   - Ana uygulama paketlendikten sonra bu özetler `Artemis.exe`/`artemis-cli.exe` içindeki `PYZ` arşivine gömülür ve kurulumda + her yan süreç başlangıcında `verify_ema_executable` ve `verify_ema_tree` ile doğrulanır.
   - [artemis/channels/voice/ema_addon.py](../artemis/channels/voice/ema_addon.py) halihazırda sıkılaştırılmış zip açıcı (`safe_extract_zip`: zip-slip, ADS, Windows ayrılmış aygıt adları, sondaki nokta/boşluk, sembolik bağlantı, dosya/bayt sınırı), yalnız `github.com`/`githubusercontent.com` + HTTPS yönlendirme süzgeci ve `_swap_directory_atomic` yedekli/geri almalı dizin değişimi içerir.
5. **Proje güvenlik ilkeleri ([CLAUDE.md](../CLAUDE.md)):**
   - Alttaki işlemin başarısı doğrulanmadan `success=True` dönülmez (Kural 5).
   - Kör `except Exception` yoktur (Kural 7).
   - Kayıt defteri/kalıcılık değişikliği LLM aracı olmaz; kullanıcı açık eylemi esastır.
   - Fark yaması sonrası SHA-256 / imza bütünlüğü ve gömülü paket-ağacı özeti geçerli kalmalıdır.

---

## 2. Boyut Analizi ve Ölçüm Yöntemi

### 2.1. Bu Çalışma Ağacında Doğrudan Ölçülebilenler

Ana depoda tek bir yerel derleme var (2026-12-06, 0.2.8 etiketli, `dist\Artemis`: 2648 dosya, 472.463.938 bayt; `Artemis.exe` 17.921.870 B + `artemis-cli.exe` 17.925.966 B = ~35,8 MB). Ardışık iki sürümün dosya listeleri karşılaştırılamadığı için fark boyutu **doğrudan ölçülemedi (doğrulanmadı)**; iki exe tam inerse B1'in alt sınırı ~36 MB'tır, ~15 MB alt tahmini iyimserdir. Depodan doğrudan ölçülen gerçekler şunlardır:

| Bileşen | Ölçülen Değer | Kaynak / Not |
| --- | ---: | --- |
| Tam Windows kurucusu (`Artemis-Setup-<ver>.exe`) | ~172 MB | Yerel derleme `Artemis-Setup-0.2.8.exe` 172.394.078 B (2026-12-06); yayımlanan varlık boyutu ayrıca doğrulanmalı |
| `artemis/**/*.py` toplam kaynak kodu | 3,43 MB (3.428.406 B) | Bu çalışma ağacından doğrudan ölçüldü (sıkıştırılmış `.pyc` bundan küçüktür) |
| Gömülü ONNX ses modelleri (`dfn3` + `silero` + `smart_turn`) | 19,60 MB (19.593.923 B) | `artemis/channels/voice/models/` altında doğrudan ölçüldü; kod sürümlerinde değişmez |
| `v0.2.7` → `v0.2.8` git farkı | 113 dosya (+13.936 / -2.192 satır) | Bağımlılık sürüm değişikliği büyük olsa da saf Python kodu değişimi birkaç yüz KB düzeyindedir |

### 2.2. Kod-Odaklı Tipik Bir Sürümde `dist/Artemis` İçinde Ne Değişir?

`packaging/artemis.spec` yapısına göre yalnızca Python kodu ve arayüz metinlerinin değiştiği tipik bir sürümde (`pyproject.toml` yerel ikili bağımlılıkları değişmeden):

- **Değişmeyenler (~%85–95 ağırlık):** `PySide6` Qt6 DLL'leri, `onnxruntime`, `ctranslate2`/MKL, `livekit`, `numpy`, `av`/FFmpeg DLL'leri, `python312.dll`, VC++ çalışma zamanı ve 19,60 MB'lık gömülü ONNX modelleri. *(Not: Derleme sırasında `upx=False`, `PYTHONHASHSEED=0` ve `SOURCE_DATE_EPOCH` sabitlenmezse bazı derleme çıktıları gereksiz yere farklı hash üretebilir [11].)*
- **Her sürümde değişenler:**
  1. `Artemis.exe`: PyInstaller önyükleyici + tüm saf Python `.pyc`'lerini içeren gömülü `PYZ` + `VSVersionInfo` (sürüm numarası) + gömülü `ema_pin.py`.
  2. `artemis-cli.exe`: Konsol önyükleyici + **aynı `PYZ` arşivinin ikinci kopyası** + `VSVersionInfo`.
  3. `_internal/base_library.zip`: Standart kütüphane çekirdek zip'i (`SOURCE_DATE_EPOCH` sabitlenmezse zaman damgası değişir).
  4. `_internal/artemis_tr-<eski>.dist-info/` silinir, `_internal/artemis_tr-<yeni>.dist-info/` eklenir.
  5. Değişen veri dosyaları (`_internal/artemis/i18n/*.json`, `config/config.example.yaml`, vb.).

**Kritik PyInstaller gözlemi:** `noarchive=False` nedeniyle `PYZ` arşivi hem `Artemis.exe` hem `artemis-cli.exe` içine kopyalanır. Bu yüzden:
- **Saf dosya-bazlı kopyalamada (B1):** İki `.exe` dosyası da tam olarak indirilir; tahmini indirme **~15–35 MB** (doğrulanmadı — yerel ölçümle kesinleştirilmeli; yine de 172 MB'a göre ~%80–90 tasarruf).
- **Dosya-içi ikili farkta (Velopack veya B2 `zstd --patch-from`):** `PYZ` içindeki her `.pyc` modülü ayrı ayrı zlib ile sıkıştırıldığından [12], değişmeyen modüllerin baytları korunur; `Artemis.exe` ve `artemis-cli.exe` üzerindeki ikili fark yalnızca değişen modüller kadar olur → tahmini indirme **~2–6 MB** (doğrulanmadı — yerel ölçümle kesinleştirilmeli; ~%96–98 tasarruf).
- **`noarchive=True` alternatifi:** `.pyc` dosyalarını `_internal/` altına gevşek çıkarır [12]; `Artemis.exe` ve `artemis-cli.exe` yalnız önyükleyici boyutuna (~2–3 MB, doğrulanmadı) iner. Ancak `_internal/` altında binlerce küçük `.pyc` dosyası oluşur; bunun Windows Defender gerçek zamanlı tarama ve soğuk açılış süresine etkisi **doğrulanmadı** ve ölçülmeden önerilmez.

### 2.3. Gerçek İki Derlemenin Farkını Ölçme Prosedürü

İki ardışık sürüm (ör. `v0.2.7` ve `v0.2.8` veya mevcut `main` + tek satırlık kod değişikliği) yerel Windows makinesinde `scripts/build_windows.ps1` ile `dist\Artemis-old` ve `dist\Artemis-new` olarak derlendikten sonra aşağıdaki komut/betik şablonuyla kesin ölçüm alınmalıdır:

```python
# Örnek ölçüm betiği (depo dışına çıkmadan, iki onedir çıktısını karşılaştırır)
import hashlib, pathlib, zipfile

def index_tree(root: pathlib.Path) -> dict[str, tuple[int, str]]:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h = hashlib.file_digest(p.open("rb"), "sha256").hexdigest()
            out[p.relative_to(root).as_posix()] = (p.stat().st_size, h)
    return out

old_m = index_tree(pathlib.Path("dist/Artemis-old"))
new_m = index_tree(pathlib.Path("dist/Artemis-new"))
changed = [k for k, v in new_m.items() if old_m.get(k) != v]
removed = [k for k in old_m if k not in new_m]
raw_bytes = sum(new_m[k][0] for k in changed)
print(f"Değişen/eklenen: {len(changed)} dosya ({raw_bytes/1e6:.2f} MB ham), silinen: {len(removed)}")
for k in sorted(changed, key=lambda x: new_m[x][0], reverse=True)[:15]:
    print(f"  {new_m[k][0]/1e6:7.2f} MB  {k}")
```

Buna ek olarak üç ek ölçüm alınmalıdır:
1. **B1 sıkıştırılmış delta zip boyutu:** Yalnız `changed` dosyaları `ZIP_DEFLATED` (veya `zstd`) ile sıkıştırılır.
2. **B2 dosya-içi `zstd --patch-from` boyutu:** `Artemis.exe` ve `artemis-cli.exe` için `zstd --patch-from=old/Artemis.exe new/Artemis.exe -o Artemis.exe.zstpatch` çalıştırılır ve kalan değişen dosyalarla toplanır.
3. **Determinizm kontrolü:** Aynı commit iki kez `upx=False`, `PYTHONHASHSEED=0`, `SOURCE_DATE_EPOCH=...` ile derlenip `changed` listesinin boş olduğu (0 bayt fark) doğrulanır.

---

## 3. Seçeneklerin Ayrıntılı İncelemesi

### Seçenek A: Velopack (Squirrel.Windows Halefi)

Velopack, Squirrel.Windows'un halefi olarak geliştirilen, Rust çekirdekli ve .NET `vpk` CLI araçlı çapraz platform kurucu ve otomatik güncelleme çerçevesidir [1][2].

- **Lisans:** MIT Lisansı [1][3] — Artemis'in Apache-2.0 lisansı ile tamamen uyumludur.
- **Python ve PyInstaller uyumu:** PyPI üzerinde resmi `velopack` Python paketi vardır [3][4]. Dokümantasyon PyInstaller için `--onedir` kullanımını zorunlu kılar (`--onefile` desteklenmez) ve uygulama giriş noktasının en başına `velopack.App().run()` eklenmesini ister [4]. Artemis'te [packaging/entry.py](../packaging/entry.py) hem masaüstü başlatıcısı hem `artemis-cli.exe -m ...` alt süreç öykünücüsü olduğu için, alt süreç çağrılarında Velopack yaşam döngüsü kancalarının yanlış tetiklenmemesi ayrıca yönetilmelidir. Ayrıca Velopack'in Python SDK yüzeyinin .NET SDK'sı kadar olgun olmadığı ve bazı ileri akışların sınırlı olabildiği belirtilmektedir [2][5]; Python paketindeki `GithubSource` ve hata/ilerleme API'sinin tam kapsamı bu çalışmada canlı kurulumla **doğrulanmadı**.
- **Delta paketleri:** `vpk pack` önceki sürümlerin bulunduğu çıktı klasörüne bakarak `-full.nupkg` yanında Zstandard tabanlı ikili fark paketleri (`-delta.nupkg`) üretir (`--delta BestSpeed` varsayılan, `--delta BestSize` `bsdiff` benzeri daha küçük boyut, `--delta None`) [6]. İstemci birden çok sürüm gerideyse (`N-3 → N-2 → N-1 → N`) ardışık deltaları indirip uygulayabilir, hata durumunda `-full.nupkg` yedeğine düşer [6].
- **Tahmini indirme boyutu (kod-odaklı sürüm):** **~1–5 MB** (doğrulanmadı; yerel iki derleme ölçümü gerekli).
- **Kurulum dizini ve Inno Setup göçü:** Velopack uygulamayı `%LOCALAPPDATA%\<packId>\current` altına, güncelleyiciyi (`Update.exe`) `%LOCALAPPDATA%\<packId>\` altına kurar ve her güncellemede `current\` içeriğini değiştirir [7][8]. Artemis kullanıcı verisini zaten `%APPDATA%\Artemis` altında tuttuğu için veri kaybı olmaz; **ancak** mevcut Inno Setup kurulumu `%LOCALAPPDATA%\Programs\Artemis` altındadır. Velopack'in Squirrel/ClickOnce için yerleşik göçü vardır, Inno Setup için otomatik göç kancası yoktur [8]. Bu nedenle:
  - Mevcut kullanıcılar için köprü kurucu veya ilk açılışta eski `unins000.exe /VERYSILENT` temizliği yazılmalıdır [8].
  - HKCU `Run` açılış kaydı (`artemis/channels/autostart.py`) eski `Programs\Artemis\Artemis.exe` yolunda kalır (`stale`); göçte yenilenmelidir.
  - "Tam Inno Setup kurucusu yedek (fallback) olarak kalsın" gereksinimiyle doğrudan çakışır: Inno Setup `Programs\Artemis` altına, Velopack `<packId>\current` altına kurar; iki kurucu aynı kurulumu yönetemez (fallback ancak Velopack'in kendi `Setup.exe` / `-full.nupkg` kurucusuna geçilirse tutarlı olur).
- **İmzalama ve SignPath etkileşimi (ana risk):** `vpk pack` paketleme sırasında iç `.exe`/`.dll` dosyalarını, `Update.exe`'yi ve `Setup.exe`'yi `--signTemplate` komutuyla anlık imzalamayı bekler [5]. Artemis'in kullandığı ücretsiz SignPath Foundation + GitHub Actions akışı ise yerel sertifika veya `signtool` anahtarı vermez; GitHub Actions workflow artifact'ı yüklenir ve Approver tarafından web panelinden manuel onaylanır [9][10][14][15]. SignPath'in ücretsiz OSS katmanında `vpk pack --signTemplate` içine senkron CLI sarmalayıcı koyarak çok adımlı imzalama yapılabileceği **doğrulanmadı**; üstelik manuel onaylı politikada her ikili için ayrı istek/onay pratik değildir. Paket sonrası yalnız dış `Setup.exe` imzalanırsa içerideki `Update.exe` ve `Artemis.exe` imzasız kalır ve SmartScreen uyarısı sürer [5][21].
- **CI değişiklikleri:** `.github/workflows/release-windows.yml` içine .NET SDK + `vpk` CLI kurulumu, önceki sürümün `.nupkg` + `releases.win.json` dosyalarının indirilmesi (`vpk download github`), `vpk pack` ve GitHub Release varlık düzeninin (`Setup.exe`, `-full.nupkg`, `-delta.nupkg`, `releases.win.json`) değiştirilmesi gerekir.
- **Gömülü ağaç özeti ve güvenlik:** Velopack `releases.{channel}.json` içinde SHA-256 doğrulaması yapar [6]. Ancak güncelleme uygulaması dış `Update.exe` tarafından yürütüldüğü için Artemis'in kendi `tree_digest()` doğrulaması ve EMA pin uyumu kontrolü güncelleme öncesi/sonrası ayrı kancalarla bağlanmak zorundadır.

---

### Seçenek B: Kendi Çözümümüz (Dosya Bazlı SHA-256 Manifest + Hafif Güncelleyici Süreç)

Mevcut Inno Setup kurulum dizini (`%LOCALAPPDATA%\Programs\Artemis`), GitHub Releases dağıtımı, SignPath derin imzalama planı ve `ema_addon.py` / `ema_pin.py` güvenlik desenleri korunarak iki aşamalı kendi fark güncelleme hattımız kurulur:

- **B1 (Faz 1 — Saf dosya bazlı manifest + ön-üretilmiş fark arşivi):**
  - CI, imzalama tamamlandıktan sonra `dist/Artemis/` için `Artemis-Manifest-<ver>.json` üretir: sürüm, biçim sürümü, tüm dosyaların `(göreli_posix_yol, boyut, sha256)` listesi ve tüm kurulum ağacının `ema_pin.tree_digest()` algoritmasıyla hesaplanmış `tree_sha256` değeri.
  - CI, önceki son `K` sürümün (ör. son 3 sürüm: `N-1`, `N-2`, `N-3`) yayımlanmış `Artemis-Manifest-*.json` dosyalarını GitHub Releases'tan indirir ve her biri için `Artemis-Delta-<eski>-to-<yeni>.zip` üretir: yalnızca yeni/değişen dosyalar + `delta.json` (`from_version`, `to_version`, `removed` listesi, hedef `tree_sha256`).
  - Tüm varlıkların SHA-256 özeti `SHA256SUMS.txt`'ye girer ve GitHub Releases API'si her varlık için kendi değişmez `asset.digest` (`sha256:...`) değerini de döner [16]. (Not: Tek tek binlerce gevşek dosya GitHub Release'e yüklenmez; GitHub Release başına 1.000 varlık ve varlık başına 2 GiB sınırı vardır [17], bu tasarımda sürüm başına yalnız 1 manifest + en fazla 3 delta zip eklenir.)
  - **Tahmini indirme boyutu (B1, kod-odaklı sürüm):** **~15–35 MB** (doğrulanmadı — iki `.exe` tam iner; ~172 MB'a göre ~%80–90 azalma).
- **B2 (Faz 2 — Dosya bazlı manifest + büyük `.exe`'ler için `zstd` dosya-içi ikili fark hibriti):**
  - `Artemis.exe` ve `artemis-cli.exe` (ve istenirse diğer >1 MB değişen dosyalar) delta zip içinde tam kopya yerine `zstd --patch-from` (veya `python-zstandard` sözlük sıkıştırması) yaması olarak taşınır [18][19].
  - İstemci, kurulu `Artemis.exe` dosyasını sözlük olarak kullanıp yeni **imzalı** `Artemis.exe` baytlarını birebir yeniden üretir; sonuç beklenen `sha256` (ve varsa Authenticode imzası) ile doğrulanır.
  - **Tahmini indirme boyutu (B2, kod-odaklı sürüm):** **~2–6 MB** (doğrulanmadı — ~172 MB'a göre ~%96–98 azalma).
- **Uygulama, atomik değişim ve geri alma (rollback) akışı:**
  1. **Hazırlık (staging, uygulama açıkken):** İndirilen delta arşivi GitHub API `asset.digest` + boyut sınırıyla doğrulanır; `ema_addon.py`'deki `safe_extract_zip` (zip-slip, ADS, ayrılmış aygıt adları, symlink reddi) ile geçici alana açılır.
  2. **Hedef ağacın kurulması ve tam doğrulama:** `%LOCALAPPDATA%\Programs\.Artemis-staging-<ver>` içine mevcut kurulumdan değişmeyen dosyalar kopyalanır veya aynı disk biriminde sert bağ (`os.link`) ile alınır (sıfır ek disk kopya maliyeti — *dikkat: sert bağ kullanılan dosyalar asla yerinde değiştirilmez, yeni/yamalanan dosyalar yeni inode olarak yazılır*). Her dosyanın SHA-256'sı doğrulanır, silinenler (`removed`) hariç tutulur ve tüm staging ağacında `tree_digest(staging) == manifest.tree_sha256` doğrulanır. Doğrulama geçmezse staging silinir, çalışan kurulum hiç dokunulmamış olur.
  3. **Hafif güncelleyici süreçle kapanışta değişim:** Onay (`leave_settings`) sonrası, kurulum klasörü dışına (geçici çalışma alanına) kopyalanmış küçük ve imzalı `artemis-updater.exe` (veya bu amaçla üretilmiş yalın güncelleyici ikilisi; kurulum dizinini kilitlemez!) sabit argümanlarla başlatılır; Artemis (ve çocuk süreçleri: masaüstü işçisi, MCP, EMA sidecar) temizce kapanır.
  4. **Atomik swap + rollback:** Güncelleyici ana PID'in çıkmasını sınırlı zaman aşımıyla (ör. 15 sn) bekler; kilitli dosya varsa yeniden dener, kilit kalkmazsa kurulumu değiştirmeden başarısız döner. Ardından `Programs\Artemis` → `Programs\.Artemis-backup-<eski>` ve `Programs\.Artemis-staging-<ver>` → `Programs\Artemis` yeniden adlandırmasını yapar (`os.replace`). İkinci adım başarısız olursa backup geri taşınır (rollback).
  5. **Başarı doğrulaması (`CLAUDE.md` Kural 5):** Yeni `Artemis.exe` başlatılır; yeni sürümün gerçekten açıldığı ve kurulum ağacı özetinin tuttuğu doğrulandıktan sonra `.Artemis-backup-<eski>` temizlenir ve güncelleme başarılı bildirilir. Yeni süreç açılmaz veya sağlık kontrolünü geçemezse güncelleyici backup'ı geri yükler ve kullanıcıya dürüst hata + tam kurucu seçeneği sunar.
- **Fallback (tam kurucu):** Kullanıcı `N-3`'ten daha eski bir sürümdeyse, kurulu dosyalardan biri bozulmuşsa (ör. AV karantinası nedeniyle `zstd` sözlük kaynağı uyuşmuyorsa) veya delta uygulaması herhangi bir adımda başarısız olursa sistem otomatik olarak mevcut `Artemis-Setup-<ver>.exe` tam kurucusuna düşer. İstenirse tam kurucu da Inno Setup'ın `/VERYSILENT /SUPPRESSMSGBOXES /CLOSEAPPLICATIONS /NORESTART` bayraklarıyla sessiz çalıştırılabilir [13].
- **SignPath ve SmartScreen:**
  - Mevcut SignPath Foundation GitHub Actions modeliyle **tam uyumludur** [14][15]. SignPath `<zip-file>` artifact konfigürasyonu ile tek manuel onayda `Artemis.exe`, `artemis-cli.exe` ve `artemis-updater.exe` derin imzalanır [15]; ardından manifest ve delta paketleri bu imzalı dosyalar üzerinden üretilir.
  - `Artemis.exe` doğrudan veya bayt-birebir `zstd` yamasıyla elde edildiği için Authenticode imzası **birebir korunur** [21].
  - Uygulama kendi HTTPS istemcisiyle indirdiği için Windows Mark of the Web (`Zone.Identifier`) otomatik eklenmez [21]; yine de Authenticode imzası ve SHA-256 doğrulaması birincil güvenlik sınırı olarak tutulur.
- **Gömülü ağaç özeti ve EMA etkileşimi (Bölüm 4'te ayrıntılı):**
  - `ema_pin.tree_digest()` algoritması doğrudan ana uygulama ağacı için de kullanılır.
  - Eski dosyaların kalması (`0.2.7`'deki `.dist-info` hatası) staging + tam `tree_digest` doğrulamasıyla yapısal olarak engellenir.
- **Kayıt defteri notu:** Inno Setup'ın `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{8D6D4A7E-...}_is1` altındaki `DisplayVersion` değeri fark yamasında otomatik değişmez; güncelleyici bu HKCU değerini yeni sürüme güncelleyebilir (yönetici izni gerektirmez).

---

### Seçenek C: Tam Kurucu veya Tam Zip Üzerinde İkili Fark (`bsdiff` / `zstd --patch-from`, `N-1 → N`)

- **C1 — Inno Setup kurucusu (`Artemis-Setup-<ver>.exe`) üzerinde ikili fark (İŞE YARAMAZ):**
  - [packaging/artemis.iss](../packaging/artemis.iss) satır 34–35'te `Compression=lzma2` ve `SolidCompression=yes` tanımlıdır. Katı (solid) sıkıştırma tüm dosyaları tek bir sürekli akışta sıkıştırır [22]; akışın başındaki küçük bir değişiklik sonraki tüm sıkıştırılmış blokları değiştirir. Bu nedenle iki solid LZMA2 kurucu arasında `bsdiff` veya `zstd --patch-from` almak pratikte **~150–172 MB** (neredeyse %0 tasarruf, doğrulanmadı — kuramsal ve pratik olarak bilinen solid-arşiv etkisi) üretir.
  - Üstelik kullanıcının diskinde önceki `Artemis-Setup-(N-1).exe` kurucusu kalıcı saklanmaz (`%TEMP%\artemis-update` altındadır).
- **C2 — Sıkıştırılmamış `.tar` / dizin ağacı üzerinde `zstd --patch-from`, `bsdiff` veya `HDiffPatch`:**
  - `dist/Artemis` klasörü deterministik, sıkıştırılmamış bir `.tar` dosyasına (veya `HDiffPatch` dizin farkına [20]) dönüştürülüp `N-1 → N` yaması üretilirse indirme boyutu **~2–6 MB** (doğrulanmadı) düzeyine iner.
  - **Ancak ciddi dezavantajları vardır:**
    - İstemcinin yama uygulayabilmesi için ya önceki sürümün ~400–500 MB'lık sıkıştırılmamış kopyasını saklaması ya da kurulu `%LOCALAPPDATA%\Programs\Artemis` dizininden birebir aynı deterministik `old.tar` akışını yeniden oluşturması gerekir.
    - Kurulu klasördeki tek bir dosya bile değiştirilmiş/eksikse (AV müdahalesi vb.) tüm yama kırılır; dosya bazında hangi dosyanın bozuk olduğunu tespit edip yalnızca onu onarma yeteneği yoktur.
    - Geleneksel `bsdiff`, büyük dosyalarda çok yüksek bellek gerektirir (~8–17× kaynak boyutu — 400 MB tar için birkaç GB RAM; bkz. [18][19]). `zstd --patch-from` v1.5.5+ `mmap` ile bellek sınırını düşürür (2 GB'a kadar pencere destekler) [18][23] ve `HDiffPatch` dizin farkını akışlı yapabilir [20], ancak Python 3.12 standart kütüphanesinde `zstd` yoktur (ek bağımlılık `zstandard` veya haricî `zstd`/`hpatchz` ikilisi gerekir).
    - En önemlisi: Yamayı kurulu klasöre güvenli biçimde uygulamak için Seçenek B'deki **yardımcı güncelleyici süreç + atomik dizin değişimi + rollback** mekanizmasının aynısı yine yazılmak zorundadır. Yani Seçenek C, uygulama karmaşıklığını azaltmaz ama dosya-bazlı esnekliği ve aradan sürüm atlama yeteneğini kaybeder.

---

## 4. Gömülü Paket-Ağacı Özeti ve EMA Yan Süreci ile Etkileşim

Bu konu Artemis'e özgü kritik bir mimari kısıttır ([CHANGELOG.md](../CHANGELOG.md) 0.2.8, [ADR 0091](adr/0091-ses-motoru-eklentisi-ema.md), [artemis/channels/voice/ema_pin.py](../artemis/channels/voice/ema_pin.py)):

1. **Ana uygulama ağaç özeti (`tree_digest`):**
   - `Artemis.exe` içine kendi kendisinin bulunduğu dizinin SHA-256'sı kriptografik sabit-nokta imkânsızlığı nedeniyle gömülemez; ancak iki katmanlı doğrulama tam güvenlik sağlar:
     - **Katman 1 (Yayımlanan manifest + GitHub `asset.digest` + SignPath imza):** `Artemis-Manifest-<ver>.json` dosyasının kendisi GitHub API `asset.digest` ile doğrulanır; içindeki `tree_sha256` değeri staging dizininde `tree_digest(staging)` ile birebir doğrulanır.
     - **Katman 2 (İsteğe bağlı gömülü `_internal` ağaç özeti):** İleride ana uygulama açılışında `_internal/` ağacının bütünlüğü de doğrulanmak istenirse, `Artemis.exe` içine yalnızca `_internal/` klasörünün `tree_digest()` değeri gömülebilir (döngüsellik oluşturmaz çünkü `Artemis.exe` `_internal/` dışındadır). Seçenek B'de staging dizini yeni `Artemis.exe` + yeni `_internal/` ile atomik olarak yer değiştirdiği için bu gömülü `_internal` ağaç özeti her fark yamasından sonra **%100 geçerli kalır**.
2. **EMA yan süreç özeti (`ema_pin.py`) kırılma riski — önemli bulgu:**
   - Mevcut [.github/workflows/release-windows.yml](../.github/workflows/release-windows.yml) her release'te EMA yan sürecini sıfırdan derler ve yeni `EMA_ZIP_SHA256`, `EMA_EXE_SHA256`, `EMA_TREE_SHA256` değerlerini `ema_pin.py`'ye yazar.
   - Bir kullanıcı `0.2.8`'de EMA eklentisini kurduktan sonra Artemis `0.2.9`'a güncellendiğinde (ister tam kurucu ister fark güncellemesiyle), yeni `Artemis.exe` içindeki `EMA_EXE_SHA256` ve `EMA_TREE_SHA256` değerleri `0.2.9` EMA derlemesine ait olacağı için kullanıcının diskindeki `0.2.8` EMA eklentisi ilk ses sentezinde `verify_ema_executable` / `verify_ema_tree` hatası verecektir!
   - **Çözüm önerisi (ADR'ye ve uygulama planına alınmalı):**
     - EMA kodu, `ema_sidecar.spec`, `torch`/`ema-lightning` sürümü ve model revizyonu değişmediyse, CI her ana sürümde EMA'yı yeniden derlemek yerine önceki yayımlanmış `Artemis-EMA-<ema_ver>.zip` özetlerini yeniden kullanmalı (veya EMA sürümü ana sürümden bağımsız etiketlenmeli).
     - EMA gerçekten değiştiğinde ise güncelleme sonrası kullanıcıya açıkça *"EMA ses eklentisi yeni sürümle güncellenmeli"* bildirimi ve tek tık yenileme sunulmalıdır (sessiz bozulma olmaz).

---

## 5. Karşılaştırma Tablosu

| Ölçüt | Mevcut (Tam Inno Setup) | Seçenek A: Velopack | Seçenek B1: Kendi Çözümümüz (Dosya Bazlı) | Seçenek B2: Kendi Çözümümüz (Dosya + `.exe` zstd Hibrit) | Seçenek C: Tam Tar/Zip İkili Fark (`zstd`/`HDiffPatch`) |
| --- | --- | --- | --- | --- | --- |
| **Kod-odaklı sürüm indirme boyutu** | ~172 MB (ölçülen) | ~1–5 MB *(doğrulanmadı)* | ~15–35 MB *(doğrulanmadı)* | ~2–6 MB *(doğrulanmadı)* | ~2–6 MB *(tar; solid exe'de ~172 MB — doğrulanmadı)* |
| **Kurulum dizini değişir mi?** | Hayır (`Programs\Artemis`) | **Evet** (`<packId>\current`) | Hayır (`Programs\Artemis`) | Hayır (`Programs\Artemis`) | Hayır (`Programs\Artemis`) |
| **Mevcut Inno kurucu fallback uyumu** | Kendisi | **Zayıf** (iki farklı kurulum dizini çakışır) | **Tam** (aynı dizin; `/VERYSILENT` destekli) | **Tam** (aynı dizin; `/VERYSILENT` destekli) | **Tam** (aynı dizin) |
| **HKCU `Run` autostart & kısayollar** | Korunur | Göç kodu gerekir | Korunur | Korunur | Korunur |
| **SignPath Foundation (GitHub Actions + manuel onay) uyumu** | Tam (mevcut) | **Zayıf / Riskli** (`--signTemplate` akışı uyumsuz; *doğrulanmadı*) | **Tam** (`<zip-file>` derin imzalama) | **Tam** (imzalı baytlar birebir kurulur) | **Tam** (imzalı tar baytları birebir kurulur) |
| **SmartScreen / Authenticode etkisi** | Tek imzalı kurucu | `Update.exe` + `Setup.exe` + `Artemis.exe` hepsi imzalanmalı | İmzalı `Artemis.exe`, `artemis-cli.exe`, `artemis-updater.exe` | B1 ile aynı; Authenticode bozulmaz | B1 ile aynı; Authenticode bozulmaz |
| **Gömülü ağaç özeti (`tree_digest`) uyumu** | Kurulumda temizler | Haricî `Update.exe` kontrolü | **Tam** (swap öncesi `tree_digest` zorunlu) | **Tam** (swap öncesi `tree_digest` zorunlu) | **Orta** (tek bozuk dosya tüm yamayı kırar) |
| **Çoklu sürüm atlama (`N-3 → N`)** | Her zaman çalışır | Yerleşik ardışık delta | Son `K` sürüm delta + eskide fallback | Son `K` sürüm delta + eskide fallback | Yalnız `N-1 → N` (veya çoklu tar yükü) |
| **Geliştirme ve bakım karmaşıklığı** | Çok düşük | Orta–Yüksek (göç + SignPath + .NET/Rust araç zinciri) | **Orta** (mevcut `ema_addon.py` kodları yeniden kullanılır) | Orta (+`zstandard` bağımlılığı) | Orta–Yüksek (deterministik tar + aynı güncelleyici) |
| **Hata ve kurtarma modları** | Sihirbaz kullanıcıya bırakır | Yerleşik rollback (`current\`) | Atomik swap + backup rollback + tam kurucu fallback | B1 ile aynı + bozuk kaynakta tam dosya/kurucuya düşüş | Tek dosya uyuşmazlığında tam kurucuya düşüş |
| **CI değişiklikleri** | Yok | .NET SDK + `vpk` + önceki `.nupkg` + imzalama revizyonu | Deterministik derleme + manifest + delta zip betiği | B1 + `zstd` patch üretimi | Deterministik tar + önceki tar saklama + patch |
| **Lisans / dış bağımlılık** | Inno Setup | MIT (`velopack` + `vpk` + Rust/PyO3) | **Sıfır yeni çalışma zamanı bağımlılığı** (stdlib `zipfile`/`hashlib`) | `zstandard` (BSD-3-Clause) [24] | `zstandard` veya `HDiffPatch` (MIT) [20] |

---

## 6. Başarısızlık Modları ve Güvenlik Analizi (Önerilen Seçenek B)

| Risk / Başarısızlık Modu | Etki | Alınacak Önlem |
| --- | --- | --- |
| **Yarım indirme veya ağ kesilmesi** | Bozuk yama | `.part` geçici dosyaya akışlı indirme; tam bayt sayısı + GitHub `asset.digest` SHA-256 doğrulaması geçmeden silinir (`update_check.py` modeli). |
| **Kötü niyetli arşiv (zip-slip, ADS, symlink, zip bomb)** | Kurulum dışı yazma / DoS | `ema_addon.py`'deki `safe_extract_zip` (mutlak yol, `..`, sürücü harfi, ADS, ayrılmış Windows aygıt adları, sondaki nokta/boşluk, symlink, dosya sayısı ve toplam boyut sınırları) ortak modüle alınır. |
| **Sürüm düşürme (downgrade) / karışık sürüm (mix-and-match)** | Eski açık sürümün yüklenmesi | `parse_version(to_version) > parse_version(current_version)` zorunlu; `delta.json`'daki `from_version == current_version` ve hedef `tree_sha256` manifestle eşleşmeli. |
| **Kilitli dosya (çalışan `Artemis.exe`, alt süreç, AV tarayıcısı)** | `os.replace` başarısızlığı (`PermissionError`) | Güncelleyici ana PID ve alt süreçlerin kapanmasını bekler; kısa aralıklı yeniden deneme yapar; yine kilitliyse hiçbir şeyi değiştirmeden rollback/iptal yapar ve kullanıcıyı bilgilendirir. |
| **Swap sırasında güç kesintisi / çökme** | Klasörün `.Artemis-backup-*` adında kalması | Swap öncesi küçük bir durum işaretçisi (`update-state.json`) yazılır; güncelleyici bir sonraki denemede veya tam kurucuda yarım kalan staging'i temizler. Swap tek bir NTFS yeniden adlandırmasıdır. |
| **Yeni sürümün açılmaması (ör. eksik modül)** | Kullanılamaz uygulama | Güncelleyici yeni `Artemis.exe --version` / sağlık denetimini çalıştırır; başarısız olursa `.Artemis-backup-<eski>` anında geri alınır ve hata bildirilir (`CLAUDE.md` Kural 5). |
| **GitHub API hız sınırı (kimliksiz 60 istek/saat/IP) [16]** | Denetim hatası (HTTP 403/429) | Mevcut manuel denetim / seyrek kontrol korunur; `releases/latest` tek API çağrısıyla tüm varlık özetlerini verir; varlık indirmeleri `github.com/releases/download` + `objects.githubusercontent.com` üzerinden gider (API kotasından yemez). |
| **Derleme determinizmi bozulması (`upx=True`, zaman damgası)** | Değişmeyen DLL'lerin farklı SHA-256 üretmesi → dev delta | `packaging/artemis.spec`'te `upx=False` (`ema_sidecar.spec` ile tutarlı), CI'da `PYTHONHASHSEED=0` ve `SOURCE_DATE_EPOCH` (commit zamanı) zorunlu tutulur [11]. |
| **Tam kurucu ile imza/güven sınırı** | GitHub hesabı veya TLS güveni (mevcut ADR 0081 kalan riski) | SignPath onayı gelince güncelleyici, yeni `Artemis.exe` ve `artemis-cli.exe` üzerinde `WinVerifyTrust` / Authenticode doğrulaması da zorunlu kılınabilir (ayrı fazda sertleştirme). |

---

## 7. Kaynaklar

1. Velopack GitHub Deposu ve MIT Lisansı — <https://github.com/velopack/velopack>
2. Velopack Resmi Dokümantasyon Deposu — <https://github.com/velopack/velopack.docs>
3. Velopack PyPI Paketi (`velopack`) — <https://pypi.org/project/velopack/>
4. Velopack Python Başlangıç Kılavuzu (`--onedir` gereksinimi ve `velopack.App().run()`) — <https://docs.velopack.io/getting-started/python>
5. Velopack Paketleme ve İmzalama (`--signTemplate`, `Update.exe` / `Setup.exe` imzalama) — <https://docs.velopack.io/packaging/signing>
6. Velopack Delta Paketleri (`-delta.nupkg`, Zstandard, `--delta BestSpeed|BestSize|None`, ardışık delta) — <https://docs.velopack.io/packaging/deltas>
7. Velopack Kurulum Dizini ve Güncelleme Mimarisi (`%LocalAppData%\{packId}\current`) — <https://docs.velopack.io/>
8. Velopack Göç Kılavuzları (Squirrel/ClickOnce; Inno Setup için yerleşik göç yok) — <https://docs.velopack.io/migrating/overview> *(not: kesin alt sayfa yolu canlı HTTP ile açılmadı, arama özeti üzerinden aktarıldı; tam yol doğrulanmadı)*
9. SignPath Foundation Açık Kaynak Kod İmzalama Programı — <https://signpath.org/open-source>
10. SignPath Trusted Build Systems (GitHub Actions konektörü ve köken doğrulama) — <https://docs.signpath.io/trusted-build-systems/github>
11. PyInstaller Tekrarlanabilir Derlemeler (`PYTHONHASHSEED`, `SOURCE_DATE_EPOCH`) — <https://pyinstaller.org/en/stable/advanced-topics.html#creating-a-reproducible-build>
12. PyInstaller Çalışma Mantığı (`onedir`, `PYZ`, `noarchive`) — <https://pyinstaller.org/en/stable/operating-mode.html>
13. Inno Setup Komut Satırı Parametreleri (`/VERYSILENT`, `/SUPPRESSMSGBOXES`, `/CLOSEAPPLICATIONS`, `/RESTARTAPPLICATIONS`, `/NORESTART`) — <https://jrsoftware.org/ishelp/index.php?topic=setupcmdline>
14. SignPath GitHub Action (`signpath/github-action-submit-signing-request`) — <https://github.com/signpath/github-action-submit-signing-request>
15. SignPath Artifact Configuration XML (`<zip-file>`, çoklu `<pe-file>` derin imzalama) — <https://docs.signpath.io/documentation/artifact-configuration> *(kesin alt sayfa yolu canlı HTTP ile doğrulanmadı; XML öğeleri `<zip-file>` ve `<pe-file>` SignPath belgelerinden arama yoluyla doğrulandı)*
16. GitHub REST API — Release Asset `digest` (SHA-256) ve Hız Sınırları (60 istek/saat kimliksiz) — <https://docs.github.com/en/rest/releases/assets> ve <https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api>
17. GitHub Releases Sınırları (sürüm başına 1.000 varlık, varlık başına 2 GiB, HTTP Range desteği) — <https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases>
18. Zstandard (`facebook/zstd`) `--patch-from`, sözlük pencere sınırı (2 GB) ve `mmap` — <https://github.com/facebook/zstd>
19. `bsdiff` / `bspatch` (Colin Percival) — <https://www.daemonology.net/bsdiff/>
20. `HDiffPatch` (dizin ve dosya ikili fark/yama aracı, MIT lisansı) — <https://github.com/sisong/HDiffPatch>
21. Microsoft Windows Authenticode ve SmartScreen / Mark of the Web (`Zone.Identifier`) — <https://learn.microsoft.com/en-us/windows/win32/seccrypto/authenticode> ve <https://learn.microsoft.com/en-us/windows/security/operating-system-security/virus-and-threat-protection/microsoft-defender-smartscreen/>
22. Inno Setup `SolidCompression` Yönergesi — <https://jrsoftware.org/ishelp/index.php?topic=setup_solidcompression>
23. `zstd` v1.5.5+ `--patch-from` `mmap` ve bellek sınırı (`-M`) — <https://github.com/facebook/zstd/releases>
24. `python-zstandard` (BSD-3-Clause, `ZstdCompressionDict`, `max_window_size`) — <https://github.com/indygreg/python-zstandard>
