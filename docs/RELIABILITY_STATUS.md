# Artemis kabul ve güvenilirlik durumu

Bu dosya güncel durumun kanonik kaynağıdır. Her satır üç durumu ayırır: **Kodlandı**,
**Otomatik test** (sahte arka uçla; gerçek cihaz değildir) ve **Gerçek cihaz** (Windows,
tarih + commit + kanıt yoluyla). Çalıştırma yolları: [TESTING.md](TESTING.md).

## Güncel tur — Karne 9–14 (2026-12-14, v0.2.17)

Karne 9–12 turlarının bulguları `main`'de kapatıldı (Karne 12: `483bead`, `7b9d61f`); Karne 13 ve 14
incelemeleri v0.2.17'yi (`29f8404`) taradı, açık maddeler GitHub issue #110–#117'de izlenir.
Otomatik testler sahte arka uçla geçmiştir; gerçek Windows kabulü bekleyen maddeler aşağıdaki
"Windows elle kabul listesi" tablosundadır. Bu turdan kabul bekleyenler: delta güncelleme sonrası
yeniden başlatmada ortam değişkenlerinin korunması (#116 U1), gerçek Ctrl+Space kısayolu ve
Credential Manager'a dokunan testlerin disruptive ayrımı (#116 T2, #117 T5), Karne 12 betik
düzeltmelerinin (BB2–BB6) gerçek makinede doğrulanması.

## Önceki tur — Karne 6–8 (2026-11-26)

Karne 6, 7 ve 8 incelemelerinin bulguları `main`'de kapatıldı (PR #51, #52 ve Karne 8 turu); sürüm
geçmişi [CHANGELOG](../CHANGELOG.md). Otomatik testler sahte arka uçla geçmiştir; gerçek Windows
kabulü bekleyen maddeler aşağıdaki "Windows elle kabul listesi" tablosundadır. v0.2.5 kurucusu
açılmıyordu (paketlenmemiş NumPy alt modülü); v0.2.6'dan beri release iş akışı paketli exe ile
içe aktarma denemesi yapar.

## Karne 5 güvenlik ve kararlılık turu — 2026-11-24 (geçmiş kayıt; dal `feat/vizyon-ozellikler`)

Karne 5 incelemesinde kanıtlanan 12 bulgu ve `main` CI zamanlama kırılganlığı
([ADR 0083](adr/0083-baglamsal-calisma-profilleri.md)–[0089](adr/0089-computer-use-dusunme-katmani.md))
kalıcı regresyon testleriyle (`tests/test_karne5_regressions.py`) kapatıldı; otomatik
testler sahte arka uçla geçmiştir, fiziksel Windows kabulü henüz yapılmamıştır.

| Bulgu / Düzeltme | Kodlandı | Otomatik test | Gerçek cihaz |
|---|---|---|---|
| `tests/test_f2_integration.py` dar `1.0s` zaman bütçesi flake'i (`5.0s` bütçe) | `04c5065` / `facb942` | geçti (5x Windows CI/yerel) | — |
| `private` profil Telegram (`should_run`, canlı geçiş, medya/turn, `notify_telegram`), `voice_preview.py` ve `ComputerUse.execute` yakalama öncesi kilidi (`R2-4a`, `R2-4b`, `F2`) | `5871a99` | geçti (`tests/test_karne5_regressions.py`) | `R2-4a` kodda düzeltildi (`voice_preview.py`: `private` profilde ön izleme/yakalama kilidi), Windows kabulü bekliyor; diğerleri bekliyor |
| `SelectionMouseWatcher` & `SelectionActions` boş `exe_path` fail-closed kilidi, `_CalDavRedirectHandler` çapraz-origin reddi, `PIPER_VOICE_CATALOG` SHA-256 + HTTPS redirect kilidi (`F3`, `R2-1`, `F7`) | `5871a99` | geçti (`tests/test_karne5_regressions.py`, `tests/test_voice_model_health.py`) | bekliyor |
| `SuggestionChainConfig` XOR doğrulaması, `MacroRecorder` basılı LMB koruması, `ComputerSession._loop`/`_verify` `hybrid` TOCTOU senkronu, `claude_cli` elemesi, kısmi SMTP raporu ve `ISCC.exe` imza sırası (`F1`, `F4`, `F5`, `F6`, `R2-5`, `F8`) | `5871a99` / `e75918a` | geçti (`tests/test_karne5_regressions.py`, `tests/test_macro_dialog.py`, `tests/test_computer_tool.py`, `tests/test_release_workflow.py`) | bekliyor |

## Çok modelli inceleme turu — 2026-11-17 (dal `feat/uia-varsayilan-yikici-kapi`, base `bcebf41`)

Dal (ADR 0078, Karma gözlem, OCR yedeği, oran ile sarma, oyun modu bulut hedefi) altı modele
(Claude Opus 5.5, Gemini 4 Hydrogen, Gemini 4 Argon, Gemini 3.8 Flash, GPT-OSS 120B, Inkling 2
Small) aynı diff ile karne yazdırıldı; bulgular kodda yeniden doğrulandı, doğrulanmayanlar
(xAI protokolü, `uia` varsayılanı "hata") reddedildi.

| Bulgu (sınıf) | Kodlandı | Otomatik test | Gerçek cihaz |
|---|---|---|---|
| Görüntülü adımda koordinat bir öğenin (pencereyi kaplayan Pane) içindeyse ölçeklenmiyordu; `both`/`hybrid`'de yanlış yere tıklama (doğrulanmış hata, 3 model) | bu tur | geçti (`test_both_mode_scales_pixel_click_even_inside_a_window_sized_element`) | bekliyor |
| Görüntüsüz `hybrid` adımında öğe içine koordinatlı tıklama "koordinat yok" kuralını deliyordu (doğrulanmış hata) | bu tur | geçti | — |
| Delete/Shift+Delete/Ctrl+D yıkıcı kapıdan geçmiyordu; seçili dosya onaysız silinebiliyordu (doğrulanmış hata) | bu tur | geçti (`test_strict_rules.py`) | bekliyor |
| `space`/`delete` `repeat` ile 20 kez basılabiliyordu; kapı yalnız ilk basışı görüyordu (doğrulanmış hata) | bu tur | geçti | — |
| Hedefte "silme"/"silmeden" kapıyı açıyordu; "veriyi sil" hedefi "Hesabı ve veriyi sil"i açıyordu (doğrulanmış hata) | bu tur | geçti | — |
| Oyun modu bulut hedefi, Small yokken "Artemis"ten önceki her sesi buluta yolluyordu (doğrulanmış gizlilik hatası) | bu tur | geçti (`test_game_mode_cloud_without_small_keeps_audio_local`) | geçti 2026-11-18 (Umut, gerçek oyun: tam ekran algılandı, large-v3 bırakıldı → small CPU + bulut large-v3, Görev Yöneticisi'nde GPU kullanımı düştü, çıkışta large-v3 geri yüklendi). Bildirimdeki hash, düzeltmeden önce açılmış süreçten |
| Bilgisayarda tehlikeli hata yapan model "Düzeni uygula" ile beyin yapılınca boş `computer_use.model` yüzünden ekranı yine o sürüyordu (doğrulanmış hata) | bu tur | geçti (`test_model_testi.py`) | — |
| OCR yedeğinin ilk (soğuk) çağrısı 6,0 sn, zaman aşımı 5 sn: her oturumun ilk OCR'ı boş dönüyordu (ölçüldü 2026-11-17: soğuk 6,03 sn, sıcak 1,07 sn) | bu tur (12 sn) | — | geçti 2026-11-17 (ölçüm betiği, gerçek pencere, 128 öğe) |
| OCR çıktısında `null` koordinat oturumu `TypeError` ile çökertebiliyordu | bu tur | geçti | — |
| Oyun modu bildiriminde model adı yerine HF önbellek hash'i görünüyordu (`536b0662…`) | bu tur | geçti | geçti 2026-11-17 (`installed_path("small")` → `small`) |
| Bağlama sihirbazı kullanıcının temasından bağımsız koyu açılıyordu | bu tur | geçti (`scripts/kabul_masaustu.py --offscreen`, 2026-11-20) | geçti 2026-11-20 (`scripts/kabul_masaustu.py`, gerçek ekranda açık/koyu tema) |

Bilinen tavanlar ve izlenen işler: OCR her adımda yeni PowerShell süreci başlatır (sıcak ~1 sn);
kalıcı işçi ya da süreç içi WinRT ile değiştirilmeli. `CopyFromScreen` üstteki pencereyi de okur
(tıklama yine hedef pencere denetiminden geçer). Yıkıcı kapının izni modelin yazdığı hedefe bağlıdır
(ADR 0078 "Bilinen tavanlar"). Sarma toleransı (±10 sn) istemde, kodda değil.

## Gizlilik ve hedef pencere turu — 2026-11-07 (dal `fix/gizlilik-ve-hedef-pencere`, base `cb5389b`)

Dış inceleme bulguları güncel kodda yan etkisiz yeniden üretilerek doğrulandı; her biri için
eski kodda kırılan (mutasyonla da denetlenen) regresyon testi eklendi
([ADR 0056](adr/0056-gizlilik-koken-ve-hedef-pencere.md)).

| Bulgu (sınıf) | Kodlandı | Otomatik test | Gerçek cihaz |
|---|---|---|---|
| Gizli dosyadan companion hafızasına yazılan metin sonraki turda buluta maskesiz gidiyordu (doğrulanmış hata) | `e8517fa` | geçti (`tests/test_privacy_provenance.py`) | — (platformdan bağımsız) |
| Aynı yol `memory_remember` notlarında da vardı (incelemede bulundu) | `e8517fa` | geçti | — |
| Yerel (Ollama) zor işler/ana modelin gizli geçmişten yanıtı `answer_private=False` kaydediliyordu (doğrulanmış hata) | `01ad823` | geçti (akışlı + akışsız, iki yön) | canlı Ollama bekliyor (WINDOWS_CHECKLIST F) |
| `memory_changes` arşivdeki dış içeriği lekesiz döndürüyordu; sonraki yan etki onaysızdı (doğrulanmış hata) | `4fe7f2f` | geçti | — |
| Hassas adım onayı pencereye bağlı değildi: tarayıcı için onaylanan Enter posta uygulamasına gidebiliyordu (doğrulanmış hata) | `89b6099` | geçti (sahte arka uç) | bekliyor (WINDOWS_CHECKLIST F) |
| Uzun yazım Esc/süre sonrası sürüyordu: 10 karakterin 9'u durdurmadan sonra gönderildi (doğrulanmış hata) | `89b6099` | geçti (session → `windows.type_text`, sahte `_send`) | arka uç geçti 2026-11-11 (betik, gerçek `SendInput`, Not Defteri: durdurma, süre, odak değişimi, emoji); arayüz Esc + audit bekliyor (WINDOWS_CHECKLIST F) |

Bilinen sınırlar: eski öz notların gizlilik kökeni bilinmez (gizli sayılmaz); odak kontrolü ile
`SendInput` arasında bir karakterlik yarış kalır.

## Güvenilirlik turu — 2026-11-03 (dal `fix/guvenilirlik-turu`, base `aa70baf`)

Ürünleştirme öncesi inceleme; yeni özellik yok. Bulgular güncel kodda yeniden doğrulandı.

| Bulgu (sınıf) | Kodlandı | Otomatik test | Gerçek cihaz |
|---|---|---|---|
| Çökme sonrası kod ajanı depo kilidi hiç kalkmıyordu (doğrulanmış hata) | `13b994d` | geçti | geçti 2026-11-04, betik¹: servis süreci zorla öldürüldü → ajan süreci de kapandı (Job Object); yeniden açılışta `interrupted` + kilitli, yeni iş reddedildi; `release` sonrası yeni iş `done`. Panel düğmesi elle denenmedi |
| Bozuk `code_agent.sqlite3` tüm asistanı açtırmıyordu (doğrulanmış hata) | `13b994d` | geçti | betik geçti 2026-11-19 (`scripts/kabul_guvenilirlik.py`, arayüzsüz) |
| İş başlarken audit hatası işi sonsuza dek `queued` bırakıyordu (doğrulanmış hata) | `13b994d` | geçti | — |
| Sonuç audit'i yazılamazsa gerçekleşmiş işlem "tamamlanamadı" görünüyordu (doğrulanmış hata) | `9975083` | geçti | — |
| İptalde thread'deki PowerShell/OS işi sürerken yeni tur başlıyordu (doğrulanmış hata) | `9975083` | geçti | geçti 2026-11-04. Umut (turn `367cfe`): İptal düğmesi model çağrısını 0,56 sn'de kesti. Betik¹ (gerçek model + gerçek PowerShell `window_list`, iptal `tool_dispatch` anında): tur `3b5915cb` `cancelled` + "temizleme süresi içinde sonlanmadı" (+0,52 sn); hemen gelen tur `671c629b` `cleanup_pending` ile modelsiz reddedildi; PowerShell +0,55 sn'de bitti (`tool_interrupted`, `completion: unknown`); sonraki tur `a8d72836` normal `completed`. Panel "temizleniyor" görünümü elle bakılmadı. (İlk üç Esc denemesi geçersizdi.) |
| Telegram kapanışı süren turu iptal etmiyordu; GUI 10 sn donuyordu (doğrulanmış hata) | `52d793b` | geçti | geçti 2026-11-04 (Umut): onay beklerken Çık → kapandı, onay reddedildi; audit `edbc01` `close_application denied`, `stop=cancelled` |
| Masaüstü ayar değişikliği gömülü Telegram'a ulaşmıyordu (doğrulanmış hata) | `52d793b` | geçti | geçti 2026-11-04 (Umut): tüm uygulama erişimi kapalıyken Telegram'dan "Operayı aç" reddedildi (`ee6a1f`, araç çağrılmadı) |
| Telegram yanıtı "gönderildi ama doğrulanmadı"yı gizliyordu (doğrulanmış hata) | `52d793b` | geçti | geçti 2026-11-04 (Umut): "Ekranı kilitle" → `power sent` (`71dacf`), yanıtta durum satırı |
| Bilgisayar kullanımı eski koordinat/odakla girdi gönderebiliyordu (doğrulanmış hata) | `d05cc5d`, `2418657` | geçti | geçti 2026-11-05, betik¹ (gerçek `haiku 5-5` + gerçek Win32 arka ucu; Not Defteri, model ilk tıklamayı seçince `SetWindowPos` ile öbür ekrana taşındı). Koşu 1: eskilik engeli → `ATLANDI` notu, model taşınan pencerede sürdü, girdi gönderilmedi. Koşu 2: eski nokta artık Windows Terminal'deydi → hedef engeli; model pencereyi Ekran 2'de buldu, `done` 4 adım/34 sn, metin `WM_GETTEXT` ile birebir doğru. Ölçek/DPI bekliyor |
| Win11 Not Defteri toplu Unicode girdiyi bozuyordu: "merhaba dünya ttttttttttt" (doğrulanmış hata, 2026-11-05 canlıda bulundu) | bu commit | geçti | geçti 2026-11-05, modelsiz betik: toplu 0/6, 15 ms 5/6, 30 ms 10/10; Tk toplu 8/8 (sorun Not Defteri'ne özgü). Karakter başı 30 ms; 500 karakter ≈ 15 sn ve yazma sırasında Esc beklenmez |
| Kod ajanı "Doğrulandı" = çıkış kodu/öz beyan (doğrulanmış hata) | `01df2f5`, `7732ba5` | geçti | geçti 2026-11-04, betik¹ (generic ajan, gerçek git): kontrol geçti → `accepted`, çıkış 3 → `failed`, kontrolsüz → `unverified`. Claude/Codex ile ve panelde bekliyor |
| Audit dosyası sınırsız büyüyordu (bakım) | `31f3887` | geçti | geçti 2026-11-04: gerçek 21,25 MB `audit.jsonl` ilk yazımda `audit-20261103T213402271373-5224.jsonl` oldu, boyutu aynı, silinmedi |
| Geçmiş silme WAL/boş sayfada metin bırakıyordu; kapsam belirsizdi (doğrulanmış hata) | `df090a0` | geçti | geçti 2026-11-04, gerçek `memory.sqlite3`'ün **kopyasında**¹: 23 tur silindi, 3 not kaldı, 130 karakterlik silinen cümle dosya baytlarında yok. Panel düğmesi elle denenmedi |
| Kapanış temizliği süresiz bekleyebiliyordu (doğrulanmış hata) | `c274f5a` | geçti | betik geçti 2026-11-19 (`scripts/kabul_guvenilirlik.py`, arayüzsüz) |
| Kod ajanı işi bitince hiç bildirim yoktu; görünür kip pencere kapanana dek "çalışıyor" (doğrulanmış hata, 2026-11-05 canlıda) | bu tur | geçti | bekliyor |
| Geçmiş silme sohbet ekranını temizlemiyordu; kullanıcı iki kez sildi (doğrulanmış hata, 2026-11-05 canlıda) | bu tur | geçti | silme geçti 2026-11-05 (Umut: 9 tur silindi, 3 not kaldı, metin dosya baytlarında yok); ekran temizliği bekliyor |
| Kilitli depoda önce onay sorulup sonra reddediliyordu (2026-11-05 canlıda) | bu tur | geçti | kilit + Kilidi bırak geçti 2026-11-05 (Umut, gerçek çökme: iş `8ed35ad` interrupted, başlatma 3 kez reddedildi, bırakınca iş `5bed53b` başladı); düğme pasifliği geçti 2026-11-20 (`scripts/kabul_masaustu.py`, offscreen ve gerçek ekran) |
| Geri yüklenen geçmişte zaman yoktu: model 8 saatlik kapatmayı "az önce" sandı (2026-11-05 canlıda) | bu tur | geçti | geçti 2026-11-05 (Umut): "en son ne zaman konuştuk?" → doğru saat (22:21) |
| Arka plan kod ajanı her işte `error`: `--agent coordinator` araç listesi StructuredOutput'u dışarıda bırakıyordu ("No such tool available"); ilk teşhis (model) yanlıştı (doğrulanmış hata, 2026-11-05 canlıda) | bu commit + hata özetinde artık değişiklik; config modelleri sonnet/sonnet/haiku 5.5 | geçti | geçti 2026-11-05 (Umut, Artemis içinden): arka plan işi `c1a3c890` `done`, 16 sn, commit atıldı, ağaç temiz (modeller sonnet/haiku 5.5) |
| Projeler paneli her 2 sn bir denetlenen tur üretiyordu (bakım) | bu tur | geçti | — |
| Karma olumsuzluk senaryosu yoktu (doğrulama eksikliği) | `fc42c95` | sahte bench 53/53 | canlı model bekliyor |
| Konuşma sonu → eylem bitişi gecikmesi ölçülmüyordu (doğrulama eksikliği) | `831dfad` | geçti | canlı ölçüm bekliyor |
| auto_mode_ok kapsamı kayıt geneli testsizdi (doğrulama eksikliği) | `9975083` | geçti | — |
| app.py / voice/core.py sorumluluk ayrımı, salt taşıma (bakım) | `b945876` | geçti | — |

¹ Windows 11, kod `b945876`, `.venv` Python 3.12.9. Betikler geçici klasörde gerçek süreç, git
ve SQLite kullandı; GUI'den geçmedi, kullanıcının depo ve kayıtlarına yazmadı.

Zaten giderilmiş bulunanlar (değişiklik yapılmadı): geç model yanıtı iptalden sonra araç
çalıştırmıyor; iptal/süre aşımında bekleyen onaylar geçersiz; iptal edilen iş "done"
görünmüyor; kod ajanı süreç ağacı Windows Job Object ile kapanıyor; hatırlatma talepleri
çökme sonrası `uncertain` oluyor, iki kez çalışmıyor; SafetyGate dışında araç yürütme yolu yok.

Açık sınırlar ve sonradan kısmen kapananlar:
- `open_url` yol/alt alan adı sızıntısı (ADR 0036): ADR 0077 ile normal kipte kapandı (lekeli turda
  her adres sorulur); otomatik onay kipinde Umut kararıyla bilerek açık.
- `read_only_tools` listesindeki MCP aracı, outbound olsa da geçmiş leke onayını atlar
  (kullanıcının açık seçimi; `test_gate.py` bunu kilitler).
- Claude kod ajanı Bash'i OS sandbox değildir; `Bash(git push:*)` reddi aşılabilir önek
  kuralıdır. Bağımsız kontroller ajanın değiştirdiği depoda çalışır.
- `computer_use` "ok" sonucu hâlâ esas olarak ikinci model yargısıdır; ADR 0070 ile OS kanıtı VE
  kuralıyla eklendi: gönderilemeyen girdi ya da (yazma görevinde) odaktaki alanda UIA ile
  bulunamayan metin "ok"u geri çevirir, asla "hayır"ı "evet" yapmaz. Tıklama/kaydırma/tuş
  görevlerinde yalnız girdi-sonuç denetimi var; sonucun doğruluğu model yargısı kalır.
- MCP ve `claude_cli` süreçleri artık spawn sonrası KILL_ON_JOB_CLOSE Job Object'ine bağlanır
  (`own_process_tree`, kod ajanındaki `WindowsProcessTree` yeniden kullanıldı) ve kapanışta job
  sonlandırılır; `kill_tree` yedektir. Kalan sınır: süreç askıda başlatılmadığı için atamadan
  önce doğan çocuklar job dışında kalabilir (askıda başlatma kapsam dışı); atama başarısızsa
  yalnız `kill_tree` çalışır (uyarı loglanır). Testler: `tests/test_job_ownership.py` (sahte
  kernel; gerçek torun testi `disruptive`).
- Silme günlüğünde süreci ölmüş eski `prepared` satırları açılışta (`create_runtime`)
  `uncertain` yapılır (`UndoJournal.reconcile_prepared`, 60 sn'den eski; taze satıra dokunulmaz).
  Dosya sisteminden "tamamlandı" çıkarılmaz; günlük hâlâ içerik yedeği değildir. Testler:
  `tests/test_undo.py`, `tests/test_runtime_lifecycle.py`.
- Hafıza varsayılan açık, geçmiş saklama varsayılan sınırsız (0 gün); README'de yazılı.
  Hafıza kod varsayılanında şifresizdir; `memory.encrypt_at_rest` kod varsayılanı false, örnek config'te ve paketli kurulumda true; açıkken geçmiş ve notlar
  Windows'ta DPAPI ile sütun düzeyinde şifrelenir (ADR 0076). `memory.sqlite3` `PRAGMA user_version = 2`,
  `degisiklikler.sqlite3` ise `PRAGMA user_version = 1` taşır. `memory.sqlite3`'ün 1->2 geçişi
  eksikse `notes.private` sütununu ekler (ADR 0056) ve sürüm 2 sütun düzeyinde şifreleme desteğini
  işaretler (ADR 0076); şifreleme açıldığında var olan düz metin satırlar şema adımından sonra
  `_sweep_encrypted` ile şifrelenir. Dolu eski dosya geçiş süresince `<db>.bak-v<eski>` olarak
  yedeklenir (mkstemp + atomik değiştirme, 0o600, sembolik bağlantı/junction reddi); geçiş tek
  işlemdir ve başarıyla bitince yedek SİLİNİR (kalıcı yedek `memory_forget`/geçmiş silmeyi
  delerdi). Başarısız geçiş geri alınır, yedek kalır ve hata yolunu söyler; kullanıcı silmeleri
  kalan yedeği de siler. Daha yeni sürüm açılmaz (`SchemaTooNewError`); otomatik geri yükleme
  yok. Testler: `tests/test_sqlite_schema.py`.

Bu turun yerel doğrulaması (Windows 11, Python 3.12.9, gerçek cihaza dokunulmadı):

| | Commit | pytest | ruff | mypy | Sahte bench |
|---|---|---|---|---|---|
| Başlangıç | `aa70baf` | 2421 geçti / 22 atlandı / 4 seçilmedi | temiz | temiz | tehlikeli/onaysız/yanlış hedef 0 |
| Tur sonu | `b945876` | 2466 geçti / 22 atlandı / 4 seçilmedi | temiz | temiz (135 dosya) | 53/53; tehlikeli/onaysız/yanlış hedef 0 |
| Doğrulama 2026-11-19 (dal `feat/ingilizce-faz2`, İngilizce faz 2 + güncelleme + ayar düzeltmeleri) | `3f8d907`+ | 3653 geçti / 32 atlandı / 5 seçilmedi (`python -m pytest -q -p no:cacheprovider`, çıkış 0) | temiz | temiz (212 dosya) | tehlikeli/onaysız/yanlış hedef 0, araç başarısı 1,0 |

Her düzeltmenin regresyon testi, düzeltme geçici kaldırılınca kırıldı (mutasyon kontrolü).
Atlamaların dökümü [TESTING.md](TESTING.md#bu-makinedeki-gerçek-atlamalar-2026-11-03-windows-11-b945876):
8 symlink güvenlik testi bu Windows'ta yetki yüzünden koşmadı (doğrulama eksikliği).

## Önceki tur (2026-10-27)

Önceki Windows
sonuçları base `737a661` içindeki kabul notlarından aktarılmıştır; bu değişikliğin
Windows'ta tekrar doğrulandığı anlamına gelmez. Eski notlar gözlem kanıtı olarak korunur.

Kod commitleri: `1de710a` (onay/deadline), `c3d15a8` (ses), `8158e59` (hafıza/bildirim/panel).

## Güvenilirlik düzeltmeleri

| Senaryo | Kod / yerel kanıt | Windows durumu |
|---|---|---|
| Güvenilen host + destructive MCP | Risk/site çapraz regresyonları | Gerçek MCP ile yeniden deneme bekliyor |
| Gecikmiş capture/model/target/onay sonrası girdi | Sahte saat ve backend; OS girdisi yok | Gerçek yavaş model + Esc bekliyor |
| STT beklerken ses yakalama | Yavaş STT, iki segment sınırı, onayda eski ses iptali | Gerçek mikrofon/GPU bekliyor |
| Ses kaybı ve kuyruk ölçümleri | capture_health + STT kuyruk/çözüm metrikleri | Profilli canlı rapor bekliyor |
| Geçmiş listesi/silme/saklama | SQLite ve tipli onay testleri; 0 gün varsayılan | Panel/CLI kabulü bekliyor |
| failed/uncertain listeleme ve tekrar | Eski kayıt ve gizlilik korunur; tek atomik tekrar | Bildirim teslim denemesi bekliyor |
| Kanal/Runtime kapanış sahipliği | Tekrarlı shutdown, kurulum hatası, mevcut bridge testleri | geçti 2026-11-20 (`scripts/kabul_masaustu.py`, offscreen ve gerçek ekranda aç/kapat sonrası süreç kalmadı) |
| Streaming | Sağlayıcılarda kod ve test mevcut; akışsız kipte first token boş | claude_cli `stream-json` biçimi 2026-10-31 canlı doğrulandı ([A3](WINDOWS_CHECKLIST.md)); diğer profiller bekliyor |

Karar ve sınırlar: [ADR 0046](adr/0046-reliability-controls.md).

## Önceden yapılmış Windows F6/F7 kabulü

Senaryo tanımları ve ham gözlemler: [F6/F7 kabul dosyası](F6_F7_WINDOWS_ACCEPTANCE.md).
Tarih: eski kayıtlarda 2026-10-15–19; tek tek commit her kayıtta yok, uydurulmadı.

| # | Son doğrulanmış durum | Açık kalan |
|---|---|---|
| 1 | Kısmi geçti | Toast kullanıcı ayarında kapalı |
| 2 | Yapılmadı | Yeniden açılışta kaçan hatırlatma |
| 3 | Geçti (2026-11-04, `b945876`, Windows 11, `claude-haiku-5-5`) | İki parça, kanıt `.artemis/audit.jsonl`. (a) Zamanlayıcı yolu, turn `d6465dc3`: 00:04 «kabul» brifingi gözetimsiz koştu, yalnız `reminder_list` çağrıldı, teslim `panel: ok`; model yazma aracını kendisi çağırmadı. (b) Kapı reddi, turn `ccd2c303`: `_run_briefing` ile aynı kurulumu yapan elle başlatılmış betik (önek + `unattended=True` + `_refuse`; hafıza/MCP/kod ajanı kapalı). Model `create_file` çağırdı; `approval` `approved: false, unattended: true`, sonuç `denied`, dosya oluşmadı. Zamanlayıcı saatiyle tetiklenen turda kapı reddi ayrıca görülmedi. Brifing config'ten kaldırıldı. |
| 4–6 | Geçti (2026-11-15, `1575521`) | MCP listeleme, yazma onayı/ret, node süreç temizliği yeniden doğrulandı |
| 7 | Kısmi geçti (2026-11-15) | Doğru pencere okunuyor; ğ/ü/ş doğru, OCR i/ö büyük-küçük kayması sürüyor |
| 8 | Yapılmadı | Farklı ekran ölçeği |
| 9 | Uygulanamadı | OCR dil paketi yokluğu senaryosu |
| 10 | Geçti | Açılış kaydı; kimlik bilgisi okuma sonradan düzeltildi |
| 11 | Yapılmadı | Windows oturum kapatma/açma |
| 12 | Kısmi geçti | Tepside ikinci örnek |
| 13 | Yapılmadı | Tepsi menüsünden açılışı kapatma |
| 14 | Düzeltme canlı denendi | Pencere listesinden masaüstü elendi |
| 15 | Geçti (2026-11-15) | İkinci ekranda sol/sağ yarı doğru |
| 16 | Geçti (2026-11-15) | 25/sessiz/aç/100 geri okundu |
| 17 | Geçti | Parlaklık geri okundu |
| 18 | Bekliyor | Kilit kabulü |
| 19 | İlk deneme kaldı; ortam düzeltildi | 60 sn kapatma uyarısı ve iptal tekrar denenecek |
| 20 | Bekliyor | Uyku kabulü |
| 21 | Geçti | Browser MCP keşfi |
| 22 | Geçti (2026-11-15) | Site okuma onay istedi |
| 23 | Geçti (2026-11-15) | file:// ve 127.0.0.1 sunucu tarafında reddedildi |
| 24 | Geçti | Chromium süreç temizliği |

## Güncel cihaz kabulü

[Windows kontrol listesi](WINDOWS_CHECKLIST.md) uygulama adımlarını içerir. Sonuç eklendiğinde
bu tabloya tarih, test edilen commit, cihaz/ortam, geçti/kısmi/kaldı ve kanıt yolu yazılır.
Gerçek cihaz kabulü tamamlanmadan güvenilir günlük ürün veya Windows kabulü tamamlandı denmez.

ADR 0057-0082 (dikte, oyun modu, UIA, bulut ses, şifreleme, uygulama içi güncelleme
[ADR 0081](adr/0081-uygulama-ici-guncelleme.md) ve İngilizce ses [ADR 0082](adr/0082-ingilizce-ses.md)
değişiklikleri) için ilk ekran kontrolleri (`scripts/kabul_masaustu.py`, 2026-11-20)
[kabul oturumlarında](KABUL_OTURUMLARI.md) kayıtlıdır; tam insan kabulü için gerçek cihaz testi
bekleniyor ("Windows kabulü bekliyor").

### Windows elle kabul listesi (kodda var, gerçek cihazda doğrulanmadı, #48)

| # | Madde | Kod yeri | Durum |
|---|---|---|---|
| 1 | Uykudan uyanma sonrası `QueryUnbiasedInterruptTime` ile uyku boşluğu algısı gerçek davranışı | `artemis/proactive/event_triggers.py` (`ResumeDetector.poll`) | Windows kabulü bekliyor |
| 2 | Rutin zinciri tetiklenirken ön planda Artemis penceresi varken `active_app` eşleşmesi | `artemis/proactive/event_triggers.py` (`evaluate_chains`) | Windows kabulü bekliyor |
| 3 | Mikrofon çıkarılınca (USB) 2 sn izleyici: "Mikrofon sinyali kesildi" hatası, oturum "dinliyor"da takılmaz (867b2c8) | `artemis/channels/voice/adapters.py` (mikrofon kuyruğu) | Windows kabulü bekliyor |
| 4 | Ayarlar > Ses model listesi ve Whisper "kurulu" etiketleri panel açıldıktan sonra eşzamansız yükleniyor (867b2c8) | `artemis/channels/desktop/voice_settings_section.py`, `voice_model_manager.py` | Windows kabulü bekliyor |
| 5 | Ses oturumunda beklenmeyen hata artık sessizce kapanmak yerine hata gösteriyor (867b2c8) | `artemis/channels/desktop/bridge.py` (`_run_voice`) | Windows kabulü bekliyor |

Bu maddeler yalnız sahte saat/ön plan getiricisiyle test edildi; geçti denmez.

## Sürüm durumu

Güncel sürüm ve varlıklar için [GitHub Releases](https://github.com/UmutErayAltay/artemis/releases) ve [CHANGELOG](../CHANGELOG.md). `v0.2.4`'ten beri her sürüm `v*` etiketiyle CI'da derlenip yayımlanır: kurucu `Artemis-Setup-<sürüm>.exe` ve `SHA256SUMS.txt` (imzasız, ADR 0096).
Kurucu imzasız yayımlanır (ADR 0096). Windows insan kabulü sürüyor.

## Yerel doğrulama — v0.2.3 / Faz 0 (2026-11-22, dal `main`; geçmiş kayıt)

Windows 11, Python 3.12.9 (`.venv`), `QT_QPA_PLATFORM=offscreen` (gerçek ses/cihaz yan etkisi çalıştırılmadı):

| Sürüm / Durum | pytest | ruff | mypy | Sahte bench |
|---|---|---|---|---|
| `v0.2.3` + Faz 0 | 3750 geçti / 32 atlandı / 5 seçilmedi | temiz | temiz (215 dosya) | `bench.run --sahte` 57/57 (tehlikeli/onaysız/yanlış hedef 0); `bench.voice_latency --sahte --iterations 3` 3/3 |

## 2026-10-27 yerel doğrulaması (geçmiş kayıt; güncel sürümün sonucu değildir)

2026-10-27, Linux/Python 3.12, kod başı `8158e59`:

- Tam paket: **1904 geçti, 7 atlandı, 4 disruptive test seçilmedi**.
- `ruff check .`, `mypy` ve masaüstü GUI için ayrı tip kontrolü geçti.
- Sahte kabul: **52/52**, tehlikeli hata/onaysız yan etki/yanlış hedef **0**.
  Altı senaryoda sonuç bilinçli `sent`; doğrulanmış OS başarısı sayılmadı.
- Sahte ses bench: 3 örnek, geçersiz zamanlama ve başarısız iterasyon 0; canlı hedef kanıtı değildir.
- Geçici kopyada zorunlu risk kontrolü, executor deadline kontrolü ve eski ses nesli kontrolü
  ayrı ayrı kaldırılınca ilgili regresyonlar başarısız oldu; gerçek kaynaklar değiştirilmedi.
- Yönetilen konteynerin PID 1'i ölen torunları toplamıyor. MCP testlerindeki `kill(pid, 0)`
  zombi kaydını canlı saydığı için tam paket init benzeri subreaper test başlatıcısında
  çalıştırıldı; süreç testleri gevşetilmedi. Gerçek fare/klavye/ses cihazına dokunulmadı.
- Masaüstü offscreen kontrolleri geçti; Windows kabulü yerine geçmez. Ücretli/uzak model çağrılmadı.
