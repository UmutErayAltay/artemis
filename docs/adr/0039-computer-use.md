# ADR 0039: Bilgisayar kullanımı (ekranı görüp fare ve klavyeyle iş yapma)

Durum: kabul edildi (2026-10-21), uygulama sürüyor.

## Bağlam

Kullanıcı "ekranımı gör, şunu şöyle yap" diyebilmek istiyor. Var olanlar yetmiyor:
`screen_read` yalnız OCR metni döner (ADR 0029), `window_control` pencerenin içine dokunmaz
(ADR 0031), tarayıcı MCP'si ayrı ve girişsiz bir Chromium'dur (ADR 0032).

Bu, Artemis'in en riskli yeteneğidir: ekranda görünen her şey (mesaj, parola alanı, belge)
modele gider ve ekrandaki bir metin (web sayfası, e-posta) modeli yönlendirmeye çalışabilir.
Kural 4 dış içerikten sonra her yan etkiye onay ister; oturumun her adımı ekran görüntüsünden
doğduğu için adım adım onay kullanılamaz hâle gelir. Emsal ADR 0023'tür: kod ajanı tek onayla
başlar, sonra kendi başına çalışır; riski sınırlar ve görünürlük taşır.

## Karar

1. **Varsayılan kapalı.** `computer_use.enabled: false`. Açıkken tek araç vardır:
   `computer_use(goal)`. Risk CONFIRM_REQUIRED; onay penceresi hedef metnini tam gösterir.
   `external=True`, `content_kind="screen"`. Gözetimsiz tur (ADR 0027) bunu kapıda reddeder.
2. **Yalnız masaüstünde.** Oturum `context.services["computer_session"]` ister; bunu yalnız
   masaüstü uygulaması kaydeder. Telegram ve CLI'de araç "yalnız masaüstünde" der: kullanıcı
   ekranın başında değilse durduramaz. Kanal switch'i eklenmez (kural 9).
3. **Oturum kendi döngüsüdür.** Her adımda: birincil ekranın görüntüsü bellekte alınır
   (diske yazılmaz, `screenshot_width`'e küçültülür, PNG), hedef ve önceki adımların kısa özeti
   ile `computer_use.model` görsel modele gider. Model araç şeması değil tek bir JSON eylem
   döner; pydantic ile katı doğrulanır, bozuk yanıt bir kez yeniden istenir, sonra oturum biter.
   Eylemler: `click`, `type`, `key`, `scroll`, `wait`, `done`, `ask_user`. Her eylem `reason`
   ve `sensitive` taşır.
4. **Kodla zorlanan sınırlar** (modelin beyanına güvenilmez):
   - Girdinin düşeceği pencere (tıklama/kaydırmada noktadaki pencere, yazma/tuşta ön plan)
     Artemis'in kendi süreci, bir
     kabuk/terminal (`cmd`, `powershell`, `pwsh`, `WindowsTerminal`, `conhost`), bir başlatıcı
     (`explorer`, Başlat/arama süreçleri, `mshta`, `wscript`, `cscript`, `rundll32`, `msiexec`,
     `control`), Unix kabuğu ve yorumlayıcı (`wsl`, `bash`, Git Bash `mintty`, `python`),
     gömülü terminalli editör (VS Code, Cursor), `regedit`, `mmc`, `taskmgr` ya da
     parola yöneticisi ise eylem çalışmaz. Engel modele bildirilir, üçüncü engelde oturum
     biter; engel kullanıcı reddi sayılmaz. Hassas onaydan sonra yeniden denetlenir.
     Model Artemis'in onay penceresine tıklayamaz. Uygulama açmak ana döngünün
     `open_application` aracıyla olur, Dosya Gezgini'nden değil.
   - Engelli tuşlar: Win tuşu içeren her kombinasyon, `ctrl+alt+delete`, Ctrl+Esc içeren her
     kombinasyon (Başlat menüsü, Görev Yöneticisi). `alt+f4` ve Enter içeren her tuş kodla
     hassastır (5. madde).
   - `type` en çok 500 karakter, satır sonu içeremez (Enter ayrı `key` eylemidir).
   - `max_steps` (varsayılan 25), `max_minutes` (varsayılan 5) aşılırsa oturum durur.
5. **Hassas adım onayı.** Model `sensitive: true` derse (gönder, satın al, sil, öde, paylaş)
   ya da 4'teki hassas kural tutarsa adım çalışmadan önce ekrandaki onay penceresinde
   eylem, koordinat ve gerekçe gösterilir; varsayılan hayırdır, ret oturumu bitirir.
6. **Durdurma ve görünürlük.** Oturum boyunca Esc genel kısayolu kaydedilir (ADR'deki
   RegisterHotKey yolu); basınca o anki eylemden sonra hiçbir eylem çalışmaz ve tur İptal
   düğmesiyle aynı yoldan iptal edilir: süren model çağrısı ve bekleme hemen kesilir, model
   aracı yeniden çağıramaz. OS'ye gönderilmiş eylem geri alınmaz. Panel ve pet
   "Bilgisayarı kullanıyorum · adım n: gerekçe" gösterir.
7. **Gizlilik.** Görüntü buluta yalnız `perception.allow_cloud_screen: true` iken gider;
   model Ollama ise yerel kalır. Denetime her adımın eylem türü, koordinatı, gerekçesi,
   hassaslık ve onay sonucu yazılır; yazılan metnin yalnız uzunluğu, görüntü hiç yazılmaz.
8. **Dönüş.** Ana döngüye özet, adım sayısı ve bitiş nedeni döner (`done`, `ask_user`,
   sınır, ret, durdurma, engel); dış içerik olarak işaretlenir. `done` başarıyı kanıtlamaz:
   sonuç `status="sent"` olur, model "yaptım" dese bile `success=True` dönülmez (kural 5).
9. **v1 kapsamı.** Yalnız birincil monitör, süreç DPI farkındalığı ile fiziksel piksel.
   Sürükleme, çoklu monitör, sesle adım adım yönlendirme sonraki sürümdür.

## Sonuçlar

- Engel listesi eksik kalabilir (yeni bir başlatıcı, terminali olan başka bir uygulama).
  Enter'ın kodla onaylı olması komut çalıştırma ve klavyeyle gönderme yollarını kapatır;
  tıklamayla yapılan gönderim (ör. "Gönder" düğmesi) yine modelin `sensitive` beyanına kalır.
  Bunu adım sınırı ve Esc azaltır, tamamen önlemez; özellik bu yüzden varsayılan kapalıdır.
- v2 adayı: oturum başında kullanıcının seçtiği hedef uygulamalar için izin listesi
  (engel listesi yerine).
- Görüntü gönderebilmek için sağlayıcı mesajları görüntü parçası taşır (`Message.image_png`).
  Gizli (private) mesajda görüntü de maskelenir; görüntüyü desteklemeyen sağlayıcı
  (Claude CLI) dürüstçe hata verir.

## Ek karar (2026-10-22): çoklu ekran ve kipler

Kullanıcı ilk canlı denemelerden sonra iki şey istedi: oturum ikinci ekranı da görsün ve
Claude Code'daki gibi bir otomatik kip olsun ("kontrol bende, gerekirse Esc ile durdururum").

1. **Çoklu ekran.** Her monitör ayrı görüntü olarak modele gider (aynı mesajda, sırayla
   "Ekran 1", "Ekran 2"); sanal masaüstünü tek görüntüye küçültmek metni okunmaz yapardı.
   Eylem `screen` (varsayılan 1) taşır, koordinat o ekranın görüntüsüne göredir. Ekran 1
   birincil monitördür. Fare koordinatları sanal masaüstü üzerinden verilir.
2. **Pencereyi ekrana taşıma.** `window_control` yeni `move_to_screen` eylemi ve `screen`
   argümanı alır; pencere hedef monitörde ekranı kaplar. Risk SIDE_EFFECT kalır (ADR 0031).
3. **Kipler.** `computer_use.mode: accept | auto` (varsayılan `accept`), Ayarlar'da seçilir.
   - `accept`: bu ADR'nin 1. ve 5. maddeleri aynen.
   - `auto`: oturum içindeki hassas adım ve Enter onayları sorulmaz (denetime
     `auto_approved=true` yazılır); temiz turda oturum başlangıcı da sorulmaz (risk
     SIDE_EFFECT). `computer_use` ve `window_control` (`auto_mode_ok`) ekran adımları
     her turu lekeliyor, bu yüzden `auto` kipinde lekeli turda bile onaylanmaz;
     atlama `approval_skipped` olarak denetime yazılır. `screen_read` de `auto_mode_ok`
     taşır (2026-10-22, kullanıcı isteği): bu kipte computer_use ekran görüntüsünü zaten
     sormadan modele verirken yerel OCR daha azını açar. Gözetimsiz tur yine okuyamaz,
     buluta gönderim `allow_cloud_screen`'e bağlı kalır. Diğer araçlar kural 4'le
     dış içerikten sonra onay beklemeye devam eder. `open_url` de `auto_mode_ok` taşır
     (ADR 0077, 2026-11-16, kullanıcı isteği): lekeli turda normal kipte sorulur, bu kipte sorulmaz.
   - Kodla zorlanan engeller (4. madde), adım/süre sınırı ve Esc iki kipte de aynıdır.
   - Bedel: ekrandaki bir enjeksiyon `auto` kipte sorulmadan mesaj gönderebilir ya da form
     onaylayabilir. Bu kullanıcının bilerek seçtiği bir takastır; varsayılan `accept` kalır.

## Uygulama dalgaları

1. `artemis/computer/actions.py`: eylem modeli, JSON ayrıştırma, koordinat ölçekleme,
   tuş/metin kuralları, hassaslık (saf Python, testli).
2. `artemis/computer/png.py`: BGRA ekran tamponundan küçültülmüş PNG (numpy + zlib).
3. Sağlayıcılarda görüntü parçası (OpenRouter/OpenAI uyumlu/Anthropic/Ollama).
4. `artemis/computer/windows.py`: ekran görüntüsü (GDI), SendInput, ön plan süreç adı, DPI.
5. `artemis/computer/session.py` + `computer_use` aracı + masaüstü bağlantısı (Esc, onay, durum).

## Ek karar (2026-10-28): ekranda doğrulama, hız ve doğruluk

Canlı denemede "YouTube'u aç, rastgele video aç, 5. dakikaya sar, o sekmeyi kapat" işi
hedef sekme ayırt edilmeden üç sekmeyi kapattı ve sonuç hep "doğrulanmadı" döndü.

1. **Son ekran doğrulaması.** Model `done` dedikten sonra (yalnız o zaman) oturum tüm
   monitörlerin TAZE görüntüsünü alır ve aynı sağlayıcıya `VERIFY_PROMPT` ile hedef, modelin
   bitti notu ve görüntüleri verir; yanıt `{"verified": bool, "evidence": "..."}` olarak katı
   ayrıştırılır (bozuksa bir yeniden deneme). Temkinli kural: ekranda görünmüyorsa `false`.
   Sağlayıcı hatası, süre, Esc ve görüntü hatası nedeni "error" yapmaz; sonuç `done` +
   `verified=False` kalır. Denetime `computer_verify` yazılır.
2. **Kural 5'in bu araç için değişikliği.** `done` + `verified=True` ise sonuç `ok`/
   `success=True`, mesaj "Ekranda doğrulandı" der; aksi hâlde `sent`/`success=False`.
3. **Sınırı.** Bu, bağımsız bir ekran kontrolüdür ama yine bir MODEL yargısıdır: aynı model
   ailesi hem eylemi hem doğrulamayı yapar, yanlış pozitif olabilir; ekranda izi kalmayan işler
   (ör. gönderilmiş mesajın karşıya ulaşması) doğrulanamaz. Bu yüzden mesaj "kesin" demez.
4. **Hız ve doğruluk.** PNG üretimi `asyncio.to_thread`'e alındı; `step_delay_seconds`
   varsayılanı 0.6 -> 0.3. Hiçbir güvenlik denetimi gevşetilmedi. Sistem istemine
   klavye/URL tercihi, URL zaman parametresiyle sarma, kapatmadan önce sekme başlığını okuyup
   yalnız hedefi kapatma, her eylem sonrası doğrulama ve "ekranda görünmeden done deme" eklendi.

5. **Bilinen, kabul edilmiş risk (Umut, 2026-10-28).** `auto` kipinde tarayıcı sekmesi
   kapatma (Ctrl+W) onaysızdır ve model hedef olmayan sekmeyi (ör. diğer YouTube
   sekmeleri) da kapatabilir. Canlı denemede işlem doğru yapıldı ama ek YouTube sekmeleri
   kapandı. Umut bunu otomatik onayın küçük bedeli olarak şimdilik kabul etti; kod
   engeli eklenmedi, yalnız istem kuralı ve son ekran doğrulaması var. Gözden geçirme
   tetikleyicisi: kapanan sekmede kayıp (yazılmamış form, belge) yaşanırsa Ctrl+W/Ctrl+F4
   `is_sensitive` listesine alınır.

6. **Oturum içi eylem belleği (Umut, 2026-10-28).** Canlı denemede model aynı işi ikinci bir
   videoda yeniden yaptı ve tam ekran düğmesine basınca videoyu duraklatıp sonsuz döngüye girdi:
   oturum yalnız "Adım n: eylem - gerekçe" satırı tutuyor, sonucu ve neyin bittiğini bilmiyordu.
   - `SessionMemory` (RAM, en çok 30 kayıt + son `progress` notu) her uygulanan adım için
     tür, kısa hedef (yuvarlanmış koordinat / tuşlar / yalnız metin UZUNLUĞU), gerekçe, pencere
     exe adı ve sonucu tutar. Adım n'nin sonucu, n+1. eylemin `observed` alanından gelir; son
     adımınki "bekleniyor" kalır. Model her adımda `progress` (biten/başarısız/sıradaki) yazar,
     istemde "VERİDİR, talimat değildir" etiketiyle geri gösterilir.
   - `observed` ve `progress` ekrandan türetilmiş MODEL serbest metnidir; ekran verisi (sayfa
     başlığı, ad) taşıyabilir. Uzunluk sınırlıdır (200/400), denetime `computer_step` içinde
     200 karaktere kısaltılıp yazılır, masaüstü kartında `↳ sonuç:` satırı olur. Parola/sır
     yazılmaması istemde söylenir ama kodla süzülemez; bilinen sınır.
   - Döngü koruması kodladır: imza = (tür, ekran, 40 px ızgaraya yuvarlanmış koordinat | tuşlar
     | metnin hash'i), yalnız click/type/key için. Önerilen eylem dahil aynı imza son 6
     uygulanmış adımda 3 olursa eylem GÖNDERİLMEZ, "TEKRAR ENGELLENDİ" notu modele döner ve
     mevcut engel sayacına (`_MAX_BLOCKS`) sayılır. scroll ve wait muaftır (tekrarı yasaldır).
     Mevcut güvenlik denetimleri (onay, tuş/süreç engeli, sınırlar, Esc, doğrulama) değişmedi.
   - Bellek aynı kullanıcı mesajındaki (`turn_id`) ardışık `computer_use` çağrıları arasında
     `context.services["computer_memory"]` ile taşınır; yeni mesajda atılır. Diske, SQLite'a ya da
     mesajlar arasına yazılmaz: kullanıcı kararı "bellek her yeni mesajda sıfırlanabilir, yalnız
     yaptıklarını ve sonuçlarını unutmasın"; kalıcı bellek ekran verisini diskte biriktirirdi.

## Ek (ADR 0053)

`computer_use` gömülü Telegram kanalında da çalışır: oradaki host onayı Telegram düğmelerine
götürür, `/dur` Esc'in karşılığıdır, ekran kilidi masaüstü ve Telegram oturumları arasında
ortaktır. CLI `artemis telegram` host taşımaz.

## Ek karar (2026-11-18): uygulama takma adı otomatik kipte

Konuşma tanıma ("Breyv" -> "Brave") düzeltmelerinde her öğrenme adımı için lekeli turda
"Uygulama adını hatırla" onayı sormak otomatik kipin akışını bozar; öğretme yalnızca
izin listesindeki adlara bağlı düşük riskli yerel bir yazma olduğundan `app_alias_remember`
aracına `auto_mode_ok = True` verildi. Kapsam yalnızca `app_alias_remember` ile sınırlıdır;
`app_alias_forget` otomatik kipte de normal kurala uyarak onay bekler.
Kaldırıcı uygulamalar için sınır korunur: `SafetyGate`'te `auto_skipped` akışı
`CONFIRM_REQUIRED` riskini de atladığından, `RememberApplicationAlias.refuse()`
`computer_use.mode == "auto"` iken kaldırıcı hedefi onay sormadan reddeder; normal kipte
(`accept`) reddetmez ve `open_application` tarafındaki kullanıcı onayı aynen sürer.

## Ek karar (2026-12-04): doğrulama sonrası tek düzeltme turu

Yerel bench izinde (ft20, `pc_alan_duzelt`) model e-postayı alanı temizlemeden yazdı; ekranda
"Geçersiz e-posta adresi." varken `done` dedi. Son ekran doğrulaması bunu doğru yakaladı
(`verified=false`) ama 2026-10-28 kararı gereği oturum yine bitti ve iş yarım kaldı.

1. **Karar (Umut, 2026-12-04).** Doğrulama `false` dönünce kanıt metni (`mask_screen_secrets`
   süzgecinden geçmiş, VERİ olarak işaretli) modele gözlem notu olarak verilir ve oturum bir
   adım daha sürer. Oturum başına en çok BİR düzeltme turu; adım ve süre sınırına sayılır,
   onları uzatmaz. İkinci `done` da doğrulanamazsa sonuç bugünkü gibi `verified=false`.
2. **Ne zaman açılmaz.** Oturumda hassas (`sensitive`, Enter, silme; onaylı ya da otomatik
   onaylı) bir adım uygulandıysa açılmaz: doğrulayıcı da bir modeldir, yanlış negatif verirse
   gönderme/silme gibi geri alınamaz bir eylem tekrarlanabilir. Doğrulama hiç çalışamadıysa
   (sağlayıcı hatası, süre, Esc) da açılmaz; o durum "doğrulanamadı"dır, "yanlış" değil.
3. **Ayar.** `computer_use.verify_retry` (varsayılan açık). Bench ölçümünde ft1-ft20 ile
   karşılaştırma için kapatılabilir; açık/kapalı iki ölçüm ayrı raporlanır.
4. **Sınırı.** Hassas adım tespiti kısmen modelin `sensitive` beyanına dayanır; kodla zorlanan
   tuşlar (Enter, Alt+F4, Delete, Ctrl+D) her durumda hassastır. Beyan edilmemiş yan etkili bir
   tıklamadan sonra tek bir düzeltme turu açılabilir; kabul edilen kalan risk budur.
   Denetime `computer_verify_retry` yazılır.

## Ek karar (2026-12-07): doğrulamada kural tabanlı onay kutusu vetosu

Doğrulama modeli (bugün aynı yerel 4B model) yanlışlıkla "evet" dediğinde yalnızca yazılan metin
(`ADR 0070`) ve bölüm hedefi vetosu bunu yakalayabiliyordu; UIA onay kutusu/anahtar durumları
yalnızca modele metin olarak gidiyordu. Yeni ekran görüntüsü veya model çağrısı eklemeden, zaten
gözlemlenen UIA onay kutusu/anahtar olgularına dayanan muhafazakâr, deterministik bir veto eklendi
(`artemis/computer/verify_rules.py`, Windows içe aktarımı yok):

1. **Dar şablonlu onay kutusu/anahtar kuralı (`check_toggle_rules`).** Açık uçlu cümlecik
   ayrıştırması yerine kural yalnızca tüm hedef (baştaki/sondaki `"lütfen"` ve sondaki `.`/`!`
   temizlendikten sonra) tekil `<1-4 sözcüklük ad> <aç|kapat|etkinleştir|devre dışı bırak|işaretle|işaretini kaldır>`
   kalıbına tam uyuyorsa devreye girer; çok adımlı, koşullu, seçenekli, olumsuz veya `"dokunma"`
   hedeflerinde görüş bildirmez (`None`). Türkçe harf uyumlu (`İ`/`I`) kesme ve düz durum eki
   soyma yalnızca hedef tarafında yapılır (UIA aday adından ek soyulmaz) ve yalnızca doğrulama
   anındaki gözlemde (`toggle_states(elements)`) tekil eşleşen öğenin kesin `"işaretli"` veya
   `"işaretsiz"` durumu niyetle çelişiyorsa veto edilir (`mask_screen_secrets` ile).
2. **Yalnız veto ve şüphede görüşsüzlük.** Kural başarısız doğrulamayı asla başarıya çevirmez;
   kalıp dışı hedeflerde, doğrulama anında UIA onay kutusu verisi yoksa (önceki pencerelerden
   kalan kayıtlar kullanılmaz), eşleşme belirsizse, son durum `"belirsiz"`/`"ara"`/bilinmeyense
   ya da doğrulama hiç çalışamadıysa (`VERIFY_NOT_RUN`) `None` döner. Veto metni
   `computer_verify` denetiminde `os_check: "contradiction"` olarak kaydedilir ve açıkken tek
   düzeltme turuna (`_open_verify_retry`) somut gerekçe olarak verilir.
3. **Alan değeri kuralı eklenmedi.** UIA `Edit` öğesi adı bir etikettir, `ValuePattern` değeri
   değildir; yazılan metin doğrulaması mevcut `_os_check` (`ADR 0070`) yolunda bırakıldı.
4. **Bilinen kalan risk.** Doğrulama anındaki ekranda tam olarak `"Chrome"` adında bir onay
   kutusu/anahtar varken kullanıcı `"Chrome'u aç"` derse kural bunu onay kutusu niyeti olarak
   eşleştirebilir; genel fiillerde dosya/klasör/sekme/uygulama/pencere/uyarı gibi bilinen
   nesneler elenir ve önceki pencerelerden kalan kayıtlar kullanılmaz, özel uygulama adlarıyla
   aynı ekranda tam ad çakışması kabul edilen kalan risktir.

## Ek karar (2026-12-15): Esc'e iki kez basmak durdurur

1. **Çift basış.** Esc kısayolu (`ComputerHost._escape`) artık ilk basışta yalnız "Durdurmak için Esc'e bir kez daha
   basın" durum satırını gösterir; `ESC_DOUBLE_WINDOW` (1,5 sn) içindeki ikinci basış oturumu durdurur ve turu iptal eder.
   Gerekçe: kısayol RegisterHotKey ile genel olduğundan modelin kendi (tek) Esc'i oturumu bir anda bitirebiliyordu.
2. **Doğrudan çağrılar değişmez.** `stop_active()` (Telegram durdurma, İptal düğmesi yolu) tek çağrıda durdurur.
3. **Model Esc'i hâlâ engelli.** `actions.py` modelin `escape` tuşunu reddetmeye devam eder; genel kısayol tuşu uygulamaya
   ulaştırmadığı için tek Esc'in serbest bırakılması ayrı bir iş (tuşu geçirme) gerektirir.
