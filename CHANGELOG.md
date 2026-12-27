# Değişiklik günlüğü

Kullanıcıya dönük özet. Kurucular imzasızdır; her sürümün `SHA256SUMS.txt` dosyasıyla doğrulayın. Ayrıntılı kayıtlar
[GitHub Releases](https://github.com/UmutErayAltay/artemis/releases) sayfasındadır.

## 0.3.0 (2026-12-27)

- Çizim: "Paint'te kedi çiz" deyince Artemis Paint'i açıp fareyle çizer. Büyük bulut modeli resmi kendisi tasarlar, yerel küçük model hazır çizimleri kullanır. İnternetten resim arama Ayarlar'dan açılır, varsayılan kapalıdır; açıkken çizilecek konunun adı (ve istemci kimliği olarak projenin GitHub adresi) Wikimedia'ya gider.
- Ayarlar: bilgisayar kullanımı kendi sayfasına taşındı ve aç/kapat düğmesi eklendi (önceden yalnız ayar dosyasından açılıyordu). Takvim, posta ve beceri ayrıntıları özellik kapalıyken gizlenir, "Model ve Bağlantılar" sayfasının adı "Modeller" oldu, açıklamalar kısaldı.
- Bilgisayar kullanımı: "diğer ekranda", "2. ekranda", "soldaki ekranda" deyince o ekranın en üstteki penceresi öne alınır ve iş orada yapılır; o ekranda pencere yoksa hiçbir şeye tıklanmaz, söylenir.
- Bilgisayar kullanımı: çalışılacak ekran seçilebilir (pet menüsü, Ayarlar ya da "2. ekranda çalış"). İş yalnız o ekranda yapılır; adını söylediğin uygulama başka ekrandaysa ya da simge durumundaysa oraya çekilir. "Brave'i 2. ekrana al" ve "pet'i 2. ekrana taşı" da çalışır.
- Ses: "Doğrudan sesli komut" açıkken ve beyin modeli sesi dinleyebiliyorsa yerel tanıma Small modele iner, ekran kartı belleği boşalır. Claude modelleri ses almaz: ses eki artık gönderilmez, seçili tanıma modeli kalır ve bu sohbette söylenir (önceden modele ses gidiyor sanılıyordu).
- Bilgisayar kullanımı hızlandı: "3. sekmeye geç", "One Piece sekmesini aç", "yeni sekme aç", "tam ekran", "aşağı kaydır" ve "videoyu durdur" modele sorulmadan yapılır, sonucu pencereden okunur. "Animeyi başlat"ta video oynamaya başlayınca iş biter, ayrıca doğrulama beklenmez.
- Bilgisayar kipi: söylediğin söz artık "Yok sayıldı" diye atılmaz ve hiçbir iş için "Artemis" demen gerekmez. Silme, ödeme, paylaşma ve hesap işleri bir kez sorulur, "evet" yeter. "Paint uygulamasını aç" Başlat menüsüyle uğraşmadan uygulamayı açar ve çalışılan ekrana alır. Windows öne almayı engellerse Artemis yeniden dener.
- Bilgisayar kipi: "Artemis, kontrol sende" ile açılır, "kontrol bende" ile kapanır. Artemis bir şey sorunca "evet" ya da kısa bir yanıt işi sürdürür. "İkinci ekranda çalışmaya başla, ardından videoyu başlat" tek cümlede anlaşılır; başka ekrana aldığın pencere geri çekilmez.
- Ses: söze girdiğin anda Artemis susar (yaklaşık 0,2 saniye), cümlenin bitmesini beklemez.
- İngilizce: bilgisayar kipi, sekme, video ve ekran komutları İngilizce de çalışır ("you have control", "go to the third tab", "move Brave to the second screen", "I have control").
- Ekran kartı: `unload_local_models` açıkken görsel model bilgisayar kipinde de her komuttan 5 saniye sonra boşaltılır; önceden kip kapanana kadar kalıyordu.
- Pencereler: adı yazıya yanlış dökülen uygulama okunuşundan bulunur ("Cloud", "Laude" Claude'dur). "X'i öne getir" modele sorulmadan yapılır. "X'i öne getir" ya da "X'i 2. ekrana al" derken ad açık pencerelerin hiçbirine uymuyorsa başka pencereye dokunulmaz, söylenir; "X'i kapat" derken öndeki pencere X değilse kapatılmaz.
- Bilgisayar kipi: iş sürerken söylediğin komutlar sıraya girer ve sırayla yapılır; süren işi yalnız "dur", "iptal" ya da kipi kapatmak keser. "f" tuşu tam ekran yapmazsa Artemis videoya çift tıklamayı dener; takılınca yardımcı modeli en çok 25 saniye bekler (55 saniyeye çıkabiliyordu). Sürükleme gibi yapamadığı işi yapmış gibi göstermez, söyler.
- Ayarlar: "Kaydet" düğmesi kaydettikten sonra ekranda kalıyordu, düzeltildi. İç sekmeler, Projeler, Otomasyon ve Geçmiş gözden geçirildi: kapalı özelliklerin boş listeleri ve o an işe yaramayan düğmeler gizlenir, basılamayan kırmızı düğmeler soluk görünür, uzun açıklamalar "?" balonuna taşındı.
- Yerel görsel model: `artemis-vlm-4b` (deneysel, ~3,3 GB) Ayarlar > Modeller > Model Ekle ve Bağlantılar sayfasından tek tıkla kurulur. Kendiliğinden role geçmez; listede seçip "Bilgisayar" düğmesine basın ve kaydedin. OpenAI uyumlu adresle eklenmişse de tıklama ölçeği artık doğru gider.
- Geçmiş: saatler 3 saat geri (UTC) yazıyordu, artık yerel saatle "Bugün 00:40" gibi görünür. Hatırlatmalar sayfa açılınca kendiliğinden yüklenir. Projeler listesinde görevin adı da yazar.
- Bilgisayar kullanımı: uzun ve kalabalık pencerelerde düğmeler gözden kaçmaz. Listede önce tıklanabilir öğeler yer alır; eskiden uzun bir sohbetin en altındaki düğme bulunamıyordu.
- Bilgisayar kullanımı: uzun istek adımlara bölünür, basit devam adımı modele yeniden sorulmadan yapılır.
- Ses: "Sesimi tanı" (varsayılan kapalı) açılıp sesiniz kaydedilince bilgisayar kipinde başka sesler yok sayılır. Ses izi yalnız bu bilgisayarda durur, ham ses saklanmaz.
- Ses: bulut tanımada Gemini Transcribe seçilebilir (Google API anahtarı ister). Bilgisayar kipinde ses gönderilmez, Google'dan sesi saklamaması istenir. Varsayılan tanıma yereldir.
- Bilgisayar kipi: yanlış duyulan bir uygulama adını düzeltirseniz Artemis bunu öğrenir; yalnız zararsız açma ve geçme sözlerinde.
- Hafıza sayfası: Artemis'in hatırladığı notlar görülür, düzeltilir ve silinir.
- Modeller: "Modelleri getir" yalnız seçtiğiniz türdeki modelleri listeler (sohbet, resim, ses).
- İngilizce: hata ve sonuç iletileri, bilgisayar kullanımı yanıtları, hatırlatmalar, gün özeti ve onay metinleri İngilizce arayüzde İngilizce gelir. Telegram ve komut satırında `/new`, `/stop`, `/help` çalışır. "Publish", "order", "subscribe" gibi riskli İngilizce sözlerde de önce sorulur.
- Bağımlılıklar güncellendi: Piper 1.9.2, EMA Lightning 1.2.0 (ses ilk açılışta bir kerelik birkaç saniyelik ölçüm yapar), ctranslate2 4.9.4, PyYAML 6.0.5, playwright 1.66.1 ve GitHub Actions sürümleri.

## 0.2.20 (2026-12-24)

- Ollama: açılışta yalnız beyin, zor işler, bilgisayar ya da yedek rolünde yerel bir model varsa başlar; listede duran ama rolü olmayan model artık Ollama'yı açtırmaz. Artemis'in başlattığı Ollama'nın açtırdığı cmd pencereleri giderildi.
- Telegram: `telegram.send_computer_screenshot` açıkken bilgisayar kullanımının her adımından sonra ekran görüntüsü gider (önceden yalnız son kare). **Bu ayarı daha önce açtıysanız artık daha çok görüntü gönderilir.** Varsayılan kapalıdır ve bulut ekran izni gerekir; izin tur ortasında kapatılınca ya da Gizli profile geçilince gönderim kesilir. `/iptal`, `/dur` gibi çalışan oturumu durdurur.
- Ayarlar: tur ve bilgisayar kullanımı için süre ve adım sınırları ile Telegram ekran görüntüsü kutusu eklendi.
- Hafif kip: dosya adları ve tırnak içindeki metin artık ilgisiz araçları açmıyor. "Onu kapat", "Dosyayı oku" gibi hedefi belirsiz isteklerde daha çok işlem durdurulup soruluyor. Bilinen zayıflık: çok belirsiz bazı isteklerde hâlâ sormadan iş yapabilir.

## 0.2.19 (2026-12-21)

- Bilgisayar kullanımı: `Action` JSON şema alan sırası düzeltildi (`screen` artık `x` ve `y` önünde) ve ikinci denemede serbest JSON (`format="json"`) kullanılıyor; yerel görsel model (`artemis-vlm-4b`) `llama.cpp` GBNF gramer kilidine takılmadan geçerli eylem üretiyor. İsteğe bağlı `computer_use.active_monitor_only` ayarı eklendi (varsayılan kapalı).
- Hafif kip ve yerel sohbet: `memory.hide_history_from_model` ayarı eklendi; `research_start` ve `web_search` ayrıldı; `light_mode` yönlendirme, araçsız eylem iddiası engeli, kör `window_id` toparlama ve pencere odak düzeltmeleri eklendi.

## 0.2.18 (2026-12-20)

- Yerel model: hafif kip modeli `artemis-4b`, `ft38` sürümüne güncellendi. Beş tekrarlı ölçümde gerçek kullanım komutlarında %97,6 (önceki %87,6), araya alakasız sohbet girmiş geçmişte %91,8 (%80,0), hiç görmediği senaryolarda %89,5 (%87,1). Eski modeli kurulu olanlara Ayarlar'da güncelleme sunulur; indirme yalnız onayla başlar. Bilinen zayıflık: çok belirsiz bir istekte bazen sormadan iş yapabilir.
- Hafif kip: "aç" sonucu "gönderildi" döndüğünde model artık bunu başarısızlık sanıp tekrar denemiyor; takip istekleri ("bir de şunu yap") önceki isteğin araçlarını devralıyor; bileşik isteklerde ilk adımdan sonra durma yakalanıyor; önceki cevap metni yerine kısa bir olgu satırı veriliyor (aynı cevabı kopyalama azaldı); yerel modele tekrar cezası.
- Güvenlik: var olan klasörü yeniden oluşturma artık hata vermiyor; klasör silme reddedilince içindekiler tek tek silinemez; model kendi öğrettiği takma adla yanlış duyma korumasını aşamaz; ayar yenileme otomatik kip onayını sessizce kapatmaz (Karne 13/14 düzeltmeleri).
- Bilgisayar kullanımı: Esc'ye iki kez basmak işi durdurur; videoda belirli bir zamana atlama ("2:30'a sar"); adım süresi ölçümü ve bileşik istekte doğru araç seçimi.
- Site ve README: son kullanıcı bölümleri ve güncel bilgiler.
- Yapı: CI ve Windows yayın iş akışı geçişli bağımlılıkları `packaging/constraints.txt` kilidiyle kurar; yayın, testler/bench/ruff/mypy geçmeden derlenmez. Bağımlılıklar güncellendi (PySide6 6.12.1, pyarrow 26, playwright 1.66, GitHub Actions sürümleri).
- Gizlilik metni: açılışta güncelleme denetiminin varsayılan açık olduğu belirtildi.

## 0.2.17 (2026-12-14)

- İndirme: her sürümün kurucusu sabit adla (`Artemis-Setup.exe`) da yayımlanır; web sitesi ([umuterayaltay.github.io/artemis](https://umuterayaltay.github.io/artemis/)) ve README'deki "son sürümü indir" bağlantısı bu dosyayı indirir. Sürümlü kurucu (`Artemis-Setup-0.2.17.exe`) aynı dosyadır ve uygulama içi güncelleme onu kullanmaya devam eder.
- Bilgisayar kullanımı: bir kez "hedef pencere değişti" sorunu kaydedilince sonraki başarılı adımlar da çelişkili sayılıyordu; düzeltildi.
- Gizlilik: dosya okuma sonuçlarının içeriği artık denetim günlüğüne yazılmaz; `*_WEBHOOK_URL` ve `*PWD` gibi değişkenler de günlükte gizlenir. Disk doluyken araç hatası kaydı kaybolmaz.
- Asistan: araç çağırmadan verilen "kopyaladım", "sildim" gibi iddialar daha geniş yakalanır; Türkçe karakter kullanmadan yazılan zor işler de doğru modele gider.
- Ses: reddedilen eski bir söz artık çalışan turu ve ekrandaki onay penceresini iptal etmez; "Artemis'i aç" gibi ekli uyandırma komuta karışmaz.
- Masaüstü: işlem kartındaki bozuk bir adres olay kuyruğunu düşürmez; bozuk config'te model ayarları hata iletisi gösterir; dikte ve pet kaydında disk hatası bildirilir.
- Ayarlar: bozuk YAML artık ayar panelinin açılmasını çökertmez (`load_settings` hatası hem `ValueError` hem `yaml.YAMLError` olarak yakalanır); `voice.cuda_library_dirs` göreli yolları config klasörüne göre çözülür.

## 0.2.16 (2026-12-11)

- Güncelleme: uygulama içi fark güncellemesi kurulmadan kapanıyordu (güncelleyici kurulum klasörünü kendi çalışma klasörü olarak kilitliyordu); düzeltildi. Kurulum değiştirilemezse eski sürüm yeniden açılır. **0.2.15 ve öncesinden bu sürüme geçiş için tam kurucuyu (`Artemis-Setup-…exe`) Releases sayfasından elle kurun;** eski sürümdeki hatalı güncelleyici fark güncellemesini yine kilitler.
- Güncelleme: Artemis açılışta yeni sürümü denetler ve varsa pencereyle sorar; indirme yalnız "Güncelle" ile başlar. Ayarlar > Hakkında ve Güncelleme'den kapatılabilir.

## 0.2.15 (2026-12-11)

- Medya: yeni `media_control` aracı müziği ya da videoyu başlatır, duraklatır, sonrakine/öncekine geçirir ve Spotify'da arama yapar. Komut Windows medya oturumuna hedefli gider: "müziği duraklat" yalnız Spotify'ı, "videoyu durdur" yalnız tarayıcıdaki videoyu etkiler; ikisi birden çalarken hedef belirtilmezse hiçbir şeye dokunmadan hangisini kastettiğinizi sorar. Sonuç oynatma durumu okunarak doğrulanır.
- Onay: geri alınamayabilecek işlemlerin onay penceresi kırmızı uyarı ve kırmızı "Evet" ile sıradan onaylardan ayrılır; varsayılan yine "Hayır", "Evet" her zaman hemen basılabilir (ADR 0095).
- Dil: İngilizce arayüzde sistem istemleri de İngilizce; İngilizce kullanıcı Türkçe istem görmez.
- Dürüstlük: bir araç çalışmadan "yaptım" denirse yanıta düzeltme notu eklenir; komutu gönderilmiş ama sonucu doğrulanamamış işlemlere artık yanlışlıkla "hiçbir işlem çalıştırılmadı" notu düşmez.
- Yönlendirme (hafif kip): "açar mısın" gibi kibar istekler ve Türkçe karaktersiz yazılan komutlar doğru araca gider; hedefi belirtilmemiş silme isteğinde yıkıcı çağrı çalıştırılmaz, model hangi dosya olduğunu sorar.
- Yayın: SignPath imza yolu kaldırıldı (başvuru onaylanmadı); kurucu imzasızdır, `SHA256SUMS.txt` ile doğrulanır (ADR 0096).
- Güncelleme: 0.2.14'ten bu sürüme ilk fark paketiyle (yalnız değişen dosyalar) geçilir.

## 0.2.14 (2026-12-09)

- Güncelleme: sürüm güncellemesinde yalnız değişen dosyalar indiriliyor (fark güncellemesi, ADR 0094); paket SHA-256 ile doğrulanıp ayrı klasörde hazırlanıyor, yeni sürüm açılamazsa eski sürüme dönülüyor. Fark paketi yoksa ya da uygulanamazsa tam kurucu iner. İlk fark paketi 0.2.14'ten sonraki sürümde kullanılabilir.
- Araştırma: model aynı aramayı tekrarlayıp döngü erken durursa iş artık hata ile bitmiyor; toplanan arama ve sayfa verisinden rapor yazılıyor (veri yoksa rapor uydurulmuyor).
- Düzeltme (yerel model / hafif kip): önceki turlardaki uzun araç çıktıları kısaltılıyor; büyük bir pano çıktısı sonraki turda küçük bağlamlı modeli taşırmıyor.

## 0.2.13 (2026-12-09)

- Yerel model: `artemis-4b` uygulama içinden indirilip kurulabiliyor (bağlantı sihirbazı, Ayarlar ve `artemis model install`); indirilen dosya SHA-256 ile doğrulanıyor. Kurulum iptal edilebiliyor ve süre sınırlı.
- Yerel model: Ollama kapalıysa istek sırasında kendiliğinden başlatılıyor; Ollama alt süreçleri ortam sırlarını devralmıyor.
- Araştırma: arama sonuçları özetleriyle geliyor ve rapor için sayfa içerikleri güvenli biçimde okunuyor (yerel/özel adresler reddedilir, boyut ve sayfa sayısı sınırlı); her araştırma işi kendi yalıtılmış durum klasörünü kullanıyor.
- EMA ses eklentisi ana uygulamadan bağımsız sürümleniyor; EMA değişmeyen sürümde önceki paket korunuyor.
- Görünüm: "Açık ağırlıklı" temanın gezinme çubuğu koyu grafit tona çekildi.
- Sertleştirme: yapılandırma hataları sır sızdırmayan genel iletiyle bildiriliyor; sürüm etiketleri izin listesiyle doğrulanıyor; CI eylemleri commit SHA'larına sabitlendi; Edge sesi ve Piper yedeği geçişindeki hata işleme düzeltildi.

## 0.2.12 (2026-12-07)

- Düzeltme (yerel model / hafif kip): araç grubu eşleşmeyen düz sohbet iletilerinde (ör. "merhaba", "nasılsın") artık tüm araç tanımları değil yalnızca temel araç ve `need_more_tools` gönderiliyor; küçük bağlamlı yerel modeller düz sohbette bağlam taşmasıyla `HTTP 400` vermiyor.
- Yerel model / bağlam bütçesi: bilinen `context_window` sınırı olan modellerde her çağrı öncesi istek boyutu ve çıktı payı denetleniyor; araç seti sığmazsa (`need_more_tools` genişletmesi dahil) son geçmiş ile öncelik sırasına göre daraltılıp `tool_budget_trim` kaydı yazılıyor, en küçük set bile sığmıyorsa sağlayıcı çağrılmadan açık Türkçe bağlam aşımı hatası veriliyor.
- Düzeltme (bağlam aşımı hatası): Ollama/llama-server'ın bağlam aşımı `HTTP 400` yanıtları ham gövde sızdırılmadan açık Türkçe hata mesajıyla bildiriliyor ve bulut yedeğe düşmüyor.
- Düzeltme (sesli girdi): doğrudan sesli girdi açıkken Ollama'nın `HTTP 500` ses reddi ve OpenRouter'ın `HTTP 404` ses/görüntü uç reddi artık medya reddi olarak tanınıyor; medya eki çıkarılıp aynı modelle yeniden deneniyor (gereksiz bulut geçişi ve yanlış "model bulunamadı" hatası giderildi).

## 0.2.11 (2026-12-07)

- Bilgisayar kullanımı: doğrulama modeli yanlışlıkla "evet" dediğinde yalın tekil aç/kapa hedefleri için doğrulama anındaki UIA onay kutusu/anahtar durumuna göre dar kapsamlı, deterministik bir kural vetosu uygulanıyor; çok adımlı veya şüpheli hedeflerde görüş bildirilmiyor, çelişki somut gerekçeyle tek düzeltme turuna iletiliyor (`ADR 0039` ek karar 2026-12-07).
- Düzeltme (Piper): kurulu uygulamada Piper ses sentezi `AttributeError` ile açılmıyordu; Piper'ın derlenmiş espeak köprüsü pakete eklenmiyordu. Köprü artık pakette ve sürüm derlemesi varlığını denetliyor.

## 0.2.10 (2026-12-07)

- Tanılama: masaüstü uygulaması `<state_dir>/crash.log` dosyasına sınırlı (~256 KB) `faulthandler` yığın izi ve Qt uyarı/kritik/ölümcül iletilerini kaydediyor.
- Kararlılık (0xc0000409): pencere veya uygulama kapanırken çalışan arka plan `QThread`'ler (özellikle ses modeli taraması) `aboutToQuit` ve LIFO `atexit` kancalarıyla güvenle kesilip bekleniyor; EMA eklenti disk boyutu `ema.size` önbelleğinde tutularak her yenilemede ağaç yürüyüşü kaldırıldı.
- Ses: başlatma ve oturum hataları başarısız olan aşamayı ve hata türünü (ör. konuşma tanıma modeli, mikrofon, EMA/Piper/Edge/bulut TTS) kullanıcıya Türkçe gösteriyor ve `voice_start_failed` denetim olayına ham istisna metni sızdırmadan yazıyor.
- Ses (EMA kurulumu): kurulum sırasında *İndiriliyor (%…)*, *Açılıyor…*, *Doğrulanıyor…*, *Kuruluyor…* aşamaları gösteriliyor; eşzamanlı kurulum özel kilitle engelleniyor, önceki yarıda kalan geçici EMA dosyaları kurulum başında temizleniyor ve kurulum öncesi/sonrası indirme ile disk boyutu açıkça bildiriliyor.
- Telegram: "Artemis Telegram kanalı açık" bildirimi artık her ayar kaydında değil, süreç başına yalnızca bir kez gönderiliyor.

## 0.2.9 (2026-12-07)

- Düzeltme (EMA eklentisi): Artemis yeni bir sürüme güncellendiğinde önceki sürüm için kurulu EMA ses motoru artık yanlışlıkla "doğrulanamadı / bozuk" olarak değil, "Güncelleme gerekli" olarak bildiriliyor; doğrulanmayan eski yürütülebilir dosya çalıştırılmıyor ve *Ayarlar > Ses > Modeller ve ölçüm* altından **Güncelle** düğmesiyle tek tıkla yenilenebiliyor (`ADR 0091`).
- Bilgisayar kullanımı: onay kutusu ve aç/kapa düğmelerinin durumu ekran görüntüsünden tahmin edilmek yerine Windows erişilebilirlik (UIA) bilgisinden okunuyor; doğrulama değişen durumu satır olarak görüyor ve başarısız olunca bir düzeltme turu deneniyor.
- Bilgisayar kullanımı: yazma eylemi alanı önce temizleyebiliyor (`clear`); kesilen yazımda boşaltılan alan bildiriliyor. Model görüntü desteklemiyorsa bu bir kez öğreniliyor, her adımda yeniden denenmiyor.
- Yerel model: modelin ürettiği JSON'daki kaçışsız iç tırnak onarılıyor (yerel `artemis-4b` ile tema/alan işlerinde ayrıştırma hatası gitti). Paketli `artemis-cli` `PYTHONIOENCODING` ayarına uyuyor.
- Görünüm: açık tema sıcak krem/kahve yerine koyu temanın gündüz karşılığı olan nötr, soğuk bir palete geçti.
- Belgeler: Türkçe README sadeleştirildi, ayrıntılar `docs/KILAVUZ.md`'ye taşındı; README'lere yerel model bölümü eklendi.

## 0.2.8 (2026-12-02)

- Güvenlik (EMA): eklenti özeti uygulamanın içine gömülü; indirme, kurulum sonrası ve her başlatmada exe doğrulanıyor. Exe doğrulaması yan süreç her yeniden başladığında tekrarlanıyor ve paketin tamamı (DLL, `.pyd`, model dosyaları) için gömülü ağaç özeti kurulumda ve başlatmada kontrol ediliyor. Zip üyelerinde alternatif veri akışı, aygıt adı ve sondaki nokta/boşluk reddediliyor.
- Yayın: SignPath gizli anahtarları tanımlıyken imzalı EMA exe'si ve imzalı kurucu, çalıştırılmadan ya da yayımlanmadan önce Authenticode ile doğrulanıyor; gizli anahtar yoksa kurucu imzasız çıkar (yukarıdaki uyarı geçerli).
- Ses (EMA): sidecar çökünce hata mesajına son stderr satırı ekleniyor; torch ve EMA model sürümü sabitlendi.
- Düzeltme: fareyle metin seçimi simgesi çift tıklamada seçili metin yokken artık çıkmıyor (yalnız sürüklemede ya da okunabilen seçimde çıkar).
- Ses (EMA eklentisi): Paketli Windows kurucusunu büyütmeden yerel Türkçe EMA Lightning ses sentezini kullanabilmek için isteğe bağlı yan süreç eklentisi (`artemis-ema.exe`, CPU-only PyTorch) eklendi; *Ayarlar > Ses > Modeller ve ölçüm* altından GitHub Releases üzerinden `SHA256SUMS.txt` doğrulamasıyla tek tıkla kurulup kaldırılır ve çalışma anında tamamen çevrimdışı (`HF_HUB_OFFLINE=1`) çalışır (`ADR 0091`).
- Ses (Piper): Kullanıcılar *Modeller ve ölçüm* sekmesinden yerel `.onnx` + `.onnx.json` Piper ses dosyalarını içe aktarabilir veya resmi Piper ses kimliğiyle (ör. `de_DE-thorsten-medium`) yeni sesler indirebilir.
- Hafif model kipi (ADR 0092): küçük yerel/ücretsiz modeller için niyete göre daraltılmış araç seti, kısa istem, düz metin araç çağrısı onarımı ve iş bitirme denetimi. *Ayarlar*'dan Otomatik/Açık/Kapalı seçilir; silme niyeti yoksa yıkıcı araçlar sunulmaz.
- Dosya işleri (ADR 0093): `copy_file` ve `move_files` (kalıpla ya da ad listesiyle, en çok 50 dosya) araçları; hedefin üstüne yazmaz, yarım kopya bırakmaz, kök dışına ve symlink'e çıkmaz.
- Bilgisayar kullanımı: aynı eylemin tekrarı pencere ve öğe bazında ayırt ediliyor; model her eylemden sonra ekrandaki değişikliği görüyor.
- Hatırlatmalar: bilgisayar uykudan uyanınca bekleyen zamanlanmış işler hemen değerlendiriliyor.
- Ses (EMA): sentez hatası artık sessizlik yerine hata olarak gösteriliyor; EMA kullanımdayken kaldırma yarım kalmıyor, "kullanımda" uyarısı veriyor; EMA kaldırılmışsa yedek Piper sesiyle devam ediliyor.
- Ses: ffmpeg yokken Edge sesi PyAV ile çözülüyor; ses listesi uygulama diline göre süzülüyor; koyu tema nötr grafit palete geçti.

## 0.2.7 (2026-11-26)

- Düzeltme: eski sürümün üzerine kurulumda Hakkında/Güncelleme kurulu sürümü 0.1.0 gösteriyordu (eski paket dosyaları birikiyordu); kurucu artık önce eski uygulama dosyalarını siliyor.
- Kararlılık: Ayarlar veya takvim/posta denetimi sürerken panel kapanırsa uygulama çökmüyor; kapanış en çok ~2 sn bekliyor.
- Ses: Ayarlar açılışında mikrofon listesi ve Whisper taraması arka planda; ses başlatılamazsa hata gösteriliyor, sessizce kapanmıyor.
- Güvenlik: öneri şablonunda kullanıcının vermediği her yer tutucu dış içerik sayılıyor (yeni tetikleyici türleri unutulmaz).
- Yayın: release notu imza durumuna göre yazılıyor; kurucudaki gizlilik metni otomatik model indirme istisnasını söylüyor; güvenlik açığı bildirimi GitHub üzerinden açık.

## 0.2.6 (2026-11-26)

- Düzeltme: 0.2.5 kurucusunda Artemis açılmıyordu (pakete NumPy alt modülü girmemişti). Paket artık yayından önce CI'da açılış denemesinden geçiyor; eksik modül olursa pencere sessizce kapanmak yerine hangi modülün yüklenemediğini söylüyor.
- Güvenlik: uygulama açıldı tetikleyicisi ve öneri zincirlerinde `{app}` (ön plandaki program adı) içeren öneri dış içerik sayılıyor; o turda yan etkiler onay istiyor.
- Ses: Ayarlar açılırken model taraması ve doğrulama arka planda; panel donmuyor.
- Ses: mikrofon sinyali 2 sn kesilirse "Mikrofon sinyali kesildi" hatası; beklenmeyen hatada ses sessizce kapanmıyor, hata gösteriliyor; model indirme "İndiriliyor…"da takılı kalmıyor.
- Yayın: imza yalnız SignPath üzerinden (eski sertifika yolu kaldırıldı); release notunda imzasız uyarısı ve `Get-FileHash` doğrulaması; SECURITY.md eklendi.

## 0.2.5 (2026-11-26)

- Ses: ekran bağlamı ve Whisper indirme hataları daha dürüst bildiriliyor; kurulu model bilgisi önbelleğe alınıyor.
- Ses: model indirmelerine boyut sınırı (Piper) ve GPU sorgusu arka plana alındı, ayarlar paneli takılmıyor.
- Güvenlik: uygulama başlatma yer tutucuları ve sesli ekran bağlamında engelli süreçler sıkılaştırıldı.
- Kod ajanı iş deposu kilidi ve kör hata yakalamalar daraltıldı; dahili dosyalar bölündü.
- Dokümanlar ve README güncellendi.

## 0.2.4 (2026-11-26)

- Kurucu GitHub Actions ile otomatik derleniyor; `SHA256SUMS.txt` yayımlanıyor.
- Hesap takvim/posta, makro kaydedici, rutin ve tetikleyici hatalarında düzeltmeler (#37–#48): dış içerik varken onay, sınırlı yeniden deneme, pencere filtreleri.
- Pano ve ekran okuma: metin dışı pano içeriği korunuyor; model indirme ağ hataları kullanıcıya düzgün bildiriliyor.
- SignPath ile imzalama hazırlığı; imza başvurusu onaylanana dek kurucu imzasız.

## 0.2.3 (2026-11-20)

- Windows kurulum paketi (PyInstaller + Inno Setup) ve uygulama içi güncelleme denetimi.
- CLI İngilizce arayüzde `yes` yanıtını da onay sayar.
- Masaüstü kabul turları ve sürüm/paket kaydı uyuşmazlığı denetimi.

## 0.2.2 ve öncesi

- 0.2.2 (2026-11-19), 0.2.1 (2026-11-18), 0.2.0 (2026-11-17), 0.1.0 (2026-11-16): ilk masaüstü, ses, hafıza ve araç sürümleri; ayrıntı için etiketlere bakın.
