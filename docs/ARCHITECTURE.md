# Artemis mimarisi

Artemis, Windows 11 üzerinde tek kullanıcı için Türkçe çalışan bir iş asistanıdır.
Python 3.12 çekirdeği Linux üzerinde de test edilir. CLI ve isteğe bağlı PySide6
masaüstü arayüzü aynı runtime, ajan döngüsü, sağlayıcılar, güvenlik kapısı ve
araçları kullanır. Telegram ve bildirimler F4; proje taslağı, onaylı kod ajanı işleri
ve Projeler sekmesi F5; hatırlatma ve sabah brifingi F6a, stdio MCP istemcisi F6b, onaylı
ekran okuma F6c kapsamındadır. F7+ ile bilgisayar kullanımı, dikte, rutinler, takvim/posta,
beceriler, tetikleyiciler ve ses hattı iyileştirmeleri eklendi (aşağıdaki "F7+ özellikleri").

## Akış ve sorumluluklar

`kanal → CommandRunner → AgentLoop → SafetyGate → kayıtlı araç → sonuç → model`

Her kanal ve gelecekteki proaktif olay aynı CommandRunner girişini kullanır.
AgentLoop planı kodlamaz; modelin sonucunu görüp bir sonraki çağrıya karar vermesine
izin verir. Araç çağrıları yalnızca SafetyGate üzerinden yürür. Araçta veya kanalda
ikinci bir onay politikası bulunmaz. CLI yalnızca kapının istediği onayı sunar.

- `brain/`: sağlayıcıdan bağımsız mesajlar, ajan döngüsü, OpenRouter/Anthropic/Ollama
  çeviricileri, geçici yerel yedek ve token/maliyet hesabı.
- `tools/`: pydantic argüman şemaları, ToolContext, dekoratör kayıt sistemi ve otomatik
  modül keşfi. Yeni araç tek plugin dosyasıyla kaydolur; ad çakışması hatadır.
- `safety/`: tek dispatcher, risk, tur boyunca kalıcı taint, safe_join, sır temizleme,
  JSONL denetimi ve SQLite günlük harcama defteri.
- `channels/`: Qt'siz ortak runtime ve CommandRunner, Türkçe CLI, isteğe bağlı
  desktop köprüsü ile PySide6 sunum katmanı.
- `config/`: katı pydantic ayarları; YAML sır içermez, anahtarlar yalnız ortamdan okunur.
- `memory/`: Obsidian vault okuma yolları, sözcük ve isteğe bağlı embedding araması;
  araçlar `tools/plugins/memory.py` içindedir (ADR 0015).
- `proactive/`: zamanlama hesapları, SQLite oluşum deposu, teslim ve zamanlayıcı (ADR 0027).
- `mcp/`: stdio JSON-RPC istemcisi ve MCP araçlarını runtime registry kopyasına ekleyen
  tek köprü (ADR 0028).
- `perception/`: sabit PowerShell betiğiyle bellekte ekran yakalama ve Windows OCR (ADR 0029).
- `bench/`: aynı döngüyü kullanan, izole masaüstünde çalışan kabul senaryoları.

## Modül haritası

- `artemis/brain/`: ajan döngüsü, sağlayıcılar, yönlendirici, akış (`streaming.py`), model kademesi
  (`tiering.py`) ve model testi raporu (`model_report.py`, [ADR 0055](adr/0055-model-kademesi-onbellek-model-testi.md)).
- `artemis/computer/`: bilgisayar kullanımı oturumu, eylemler, PNG ve Windows girdisi (ADR 0039).
- `artemis/memory/`: vault, companion, embedding, geçmiş deposu; `sqlite_schema.py` şema sürümü ve geçiş yedeği.
- `artemis/jobs/`, `artemis/skills.py`, `artemis/text.py`: arka plan işleri, kullanıcı becerileri, ortak metin yardımcıları.
- `artemis/channels/desktop/`: `app.py` + `window_layout`/`window_events`/`window_restart`/`window_theme`/`window_autostart` (ana pencere);
  `settings_panel` + `settings_pages`/`settings_io`/`settings_widgets` (Ayarlar); `provider_section` +
  `provider_layout`; ortak `form_kit`, `page_kit`, `chat_widgets`; köprü `bridge.py`.
- `artemis/channels/voice/`: `core` (VoiceController), `adapters`, `factory`, `silero`, `smart_turn`, `kws`,
  `live_text`, `denoise`, `echo`, `streaming`, `wake`, `metrics`, `telemetry`.
- `artemis/channels/telegram/`, `artemis/mcp/`, `artemis/perception/`, `artemis/proactive/`, `artemis/safety/`,
  `artemis/tools/`, `artemis/config/`: yukarıdaki bölümlerde anlatılır.

Boyut çıtası: `tests/test_code_size.py` `artemis/` altında dosya başına en çok 1300, işlev başına en çok 200
satır zorlar. İzin listesi boştur ve boş kalmalıdır (`SafetyGate.dispatch` ve `AgentLoop.run` bölündü).

## Masaüstü kanalı

`artemis desktop` komutu PySide6'yı yalnız masaüstü komutu seçildiğinde yükler;
çekirdek ve CLI kurulumu Qt bağımlılığı gerektirmez. Worker thread kendi asyncio
döngüsünü ve tek runtime'ı sahiplenir. Qt tarafı sınırlı, kayıpsız kontrol/istek
kanalıyla gönderir, audit olaylarını sınırlı kuyruktan okur ve UI thread'inden
hiçbir zaman asyncio primitive'ine dokunmaz. Onay callback'i istek, tur ve onay
UUID'lerini eşler; dialog beklerken Qt event loop'u çalışmaya devam eder. İptal ve
kapatma önce bekleyen onayı reddeder, ardından worker cleanup'ını bekler.

Arayüz sohbet ve işlem olaylarını yalnız düz metin olarak gösterir. Onay penceresi
doğrulanmış tam araç argümanlarını ve varsa dış içerik uyarısını sunar; kapatma,
Escape ve Enter onayı reddeder. Tepsi simgesi varsa pencere gizlenebilir; tepsi yoksa
kapatma worker temizliğinden sonra uygulamadan çıkar.

Ses de bu worker'ın asyncio döngüsünde çalışır (ADR 0014): ikinci runtime veya süreç
yoktur. Başlıktaki "Ses" düğmesi (ya da `artemis desktop --ses` / `artemis voice`)
mikrofonu açan tek yoldur; varsayılan kapalıdır ve durum (kapalı, hazırlanıyor,
dinliyor, düşünüyor, konuşuyor) ekranda görünür. Sesli komut köprünün istek
modelinden geçer: her komut bir `request_id` alır, yazılı istekle aynı anda yürümez
(meşgulse komut çalıştırılmaz) ve sohbette "Siz (ses)" balonu olarak görünür. Onay
ekrandaki pencereden gelir; bu sırada mikrofon duraklar ve biriken ses atılır.
Demo modunda ses yoktur.

`--demo`, config yüklemeyen, plugin keşfetmeyen ve ağ/gerçek araç kullanmayan izole
bir akıştır. Fake provider ve özel demo kayıt defteri geçici kök altında çalışır;
demo yan etkileri yalnız bellekte tutulur. Temporary directory ancak worker tamamen
durduktan sonra silinir.

Karar [ADR 0011](adr/0011-desktop-ui.md) ve uygulama ayrıntıları
[masaüstü planında](DESKTOP_PLAN.md) bulunur.

## Konuşma bağlamı

Oturum geçmişinin tek sahibi `CommandRunner`'ın `ConversationContext`'idir; CLI, panel
ve ses aynı geçmişi görür. Kayıt birimi turdur (kullanıcı metni, sonucu alınmış araç
çağrıları, yanıt); iptal edilen, temizliği süren ve boş turlar kaydedilmez. Modele en
fazla `context_turns` tur verilir, token bütçesi aşılırsa önce eski araç çıktıları
kısaltılır, sonra en eski turlar düşer. Eski araç çıktıları her gösterimde yeniden veri
çerçevesine alınır; taint yeni tura taşınmaz, gizlilik işareti taşınır. Sıfırlama CLI'da
`/yeni`, panelde "Yeni sohbet"tir. Karar [ADR 0012](adr/0012-conversation-context.md).
Tek istisna: bağlamda dış içerikli tur kaldığı sürece `outbound` bildiren araçlar
(`open_url`, `web_search`, `notify_telegram`; `open_url` otomatik onayda sorulmaz, ADR 0077) yeni turda da onay ister; karar
[ADR 0013](adr/0013-outbound-after-history-taint.md). Temiz turda site açmak sorulmaz, dış içerikten sonra her adres sorulur ([ADR 0077](adr/0077-open-url-lekeli-turda-sorulur.md)); site okumak her zaman sorulur; masaüstü onayında "bu site için bir daha sorma" vardır ([ADR 0036](adr/0036-site-acma-okuma-onayi.md)).

## Hafıza

Hafıza `memory.vault_path` verilmedikçe kapalıdır. `vault_search` ve `vault_read_note`
READ_ONLY ama `external=True`, `content_kind="file"` bildirir: vault okuması turu lekeler
ve içerik modele VERİDİR çerçevesiyle gider. `vault_append` CONFIRM_REQUIRED'dır ve yalnız
ekleme kipinde yazar (`open("a")`; yeni nota `open("x")`); sonrasında eski baytların yerinde
olduğu doğrulanır. Yollar `safe_join`'dan ve ayrıca çözülmüş yol üzerinden hariç tutma
kurallarından geçer. Not içeriği hiçbir tura kendiliğinden eklenmez. Embedding indeksi
vault'un dışında tutulur. Karar [ADR 0015](adr/0015-vault-memory.md).

## Telegram ve bildirimler

Karar [ADR 0016](adr/0016-telegram-and-notifications.md) içindedir. Alıcı sabittir: Telegram
yalnız `telegram.chat_id` olan özel sohbete yazar, model alıcı seçemez. `notify_telegram`
bu yüzden SIDE_EFFECT ve `outbound` bildirir; temiz turda onaysız, dış içerikle lekeli turda
onayla çalışır. `notify_desktop` yerel bir Windows toast'ıdır: sabit PowerShell betiği, metin
yalnız ortam değişkeniyle gider ve ağa çıkmaz.

Kod ajanı ([ADR 0023](adr/0023-code-agent-and-desktop-pet.md)): `code_agent_start`
(CONFIRM_REQUIRED, takma adla izinli proje), `code_agent_status` (READ_ONLY, `external`) ve
`code_agent_cancel` (SIDE_EFFECT). İş turdan bağımsız thread'de `claude -p` olarak koşar
(`artemis/tools/code_agent_jobs.py`), yerel commit atabilir, push edemez; sonuç git'ten
doğrulanır ve `code_agent_started`/`code_agent_done` denetim olaylarıyla bildirilir.

Faz 5 ([ADR 0026](adr/0026-background-project-workflow.md)) bu işi aşamalı hale
getirir: `code_agent_prepare` yalnız taslak saklar; `code_agent_start` tam taslak
için onay ister. Sabit şemalı CLI segmentleri `question` ile `completed` çıktısını
ayırt eder; cevap yeni bir onaydan sonra yakalanmış session UUID ile `--resume`
üzerinden gider. İş yöneticisi `tools/code_agent_jobs.py` içindedir; SQLite deposu
(`state_dir/code_agent.sqlite3`) tek runtime tarafından
sahiplenilir; yeniden açılışta etkin işler `interrupted` olur, otomatik sürdürülmez.
Süreç ve alt süreç temizliği doğrulanmadan iş `done` olmaz. Projeler sekmesi sadece
durumu sunar; eylemler ortak bridge ve SafetyGate üzerinden geçer.

Yetki sınırı yerel kullanıcı hesabıdır; container/VM veya OS sandbox yoktur.
Claude Code'un kendi Bash ve alt ajan çağrıları Artemis SafetyGate'inden geçmez.
Model profilleri CLI'ye yön verir, gerçek model dağılımını veya harcama üst sınırını
garanti etmez. Windows Job Object davranışı ve gerçek Claude Code oturumu ayrıca
Windows 11'de elle kabul edilmelidir.

`artemis telegram` ayrı bir süreçtir; `persist_memory` açıkken masaüstü ve CLI ile aynı
`state_dir/memory.sqlite3` geçmiş deposunu paylaşır (ADR 0025), kapalıyken geçmişi süreç içinde kalır. Bir mesaj yalnız
özel sohbetten (`chat.id == from.id == telegram.chat_id`), iletilmemiş, düz metin ve
`max_message_age_seconds` içinde gelirse çalıştırılır. Başlangıçtaki eski güncellemeler atılır.

Onaylar düğmeyle sorulur; varsayılan cevap hayırdır. Mesaj araç adını ve doğrulanmış tüm
argümanları düz metin olarak gösterir; sığmıyorsa işlem reddedilir. Onay süresi
`approval_timeout_seconds` ile turun `max_seconds` kalanının küçüğüyle sınırlıdır ve mesajda
kalan saniye yazılır. Turda ya da konuşma geçmişinde dosya/pano içeriği varsa onay Telegram'a
gönderilmez, işlem masaüstünden onaylanır; bu turların yanıtı da gönderilmez.

Token yalnız `telegram.token_env` ortam değişkeninden okunur. Adı `_TOKEN` ile biter; denetim
temizleyicisi bu adın değerini gizler. Token URL'de taşındığı için httpx istek günlükleri
kapalıdır; hata mesajları, `repr`, argv ve alt süreç ortamı tokeni içermez. Dışarı giden her
Telegram çağrısı `telegram_out`, her toast `desktop_notification` denetim olayı yazar.

## Proaktif olaylar

Karar [ADR 0027](adr/0027-proactive-events.md) içindedir. `proactive.enabled` açıkken
`artemis desktop` ve `artemis telegram` süreçleri `ProactiveScheduler` çalıştırır; CLI ve ses
yalnız hatırlatma kurar. İki tür vardır: hatırlatma (`reminder_create`/`list`/`cancel`)
model çağrılmadan teslim edilen sabit metindir; brifing config'teki sabit istemle başlayan,
kendi AgentLoop'unda boş geçmişle çalışan gözetimsiz bir model turudur.

```
zamanlayıcı → oluşumu talep et (SQLite) → [brifing: CommandRunner.run(unattended=True)
  → AgentLoop → SafetyGate: READ_ONLY dışı sorulmadan reddedilir] → Deliverer
  → panel / toast / kendi Telegram sohbeti → proactive_delivery denetimi
```

Oluşum anahtarı `(event_id, scheduled_for)`'dur; iki süreç aynı depoyu kullansa da tek
teslim olur. Talep edip ölen sürecin oluşumu `uncertain` olur, otomatik tekrar çalışmaz.
Kapalıyken kaçan hatırlatma `reminder_grace_hours` içinde "gecikmeli" notuyla, daha eskisi
tek özetle bildirilir; brifing `briefing_grace_hours` dışında geç çalışmaz. Günlük teslim
sınırı `max_events_per_day`'dir; brifing maliyeti mevcut günlük bütçeden düşer. Gizli içerik
işlemiş brifing ya da gizli turda kurulan hatırlatma Telegram'a gönderilmez. Teslim en az
bir hedef başarıyı doğrulamadıkça `delivered` sayılmaz. Saat dilimi `zoneinfo` ile
çözülür; Windows'ta `tzdata` paketi gerekir.

## MCP

Karar [ADR 0028](adr/0028-mcp-client.md) içindedir. `mcp.servers` boşsa köprü hiç
yüklenmez. Doluysa `create_runtime` her sunucuyu kendi zaman aşımıyla keşfeder
(`tools/list`); başarısız sunucu `mcp_unavailable` ile atlanır. Araçlar global registry'yi
değiştirmeden runtime'a özel bir kopyaya `mcp_<sunucu>_<araç>` adıyla eklenir; çakışan ya
da sınırı aşan ad kaydedilmez. Şema `parameters_schema` ile modele aynen verilir, gönderim
öncesi `required`/`additionalProperties` sınanır.

```
model → SafetyGate (risk, taint, outbound, gözetimsiz kural) → MCPTool.execute
  → StdioMCPClient: süreç başlat → initialize → tools/call → süreç ağacını kapat
  → ToolResult(external=True, content_kind=file|text)
```

Risk varsayılanı SIDE_EFFECT'tir; `destructiveHint` CONFIRM_REQUIRED'a yükseltir,
`readOnlyHint` düşürmez; yalnız kullanıcının `read_only_tools` listesi READ_ONLY yapar.
Her MCP aracı `outbound`'dur. Alt süreç ortamı `child_environment()` artı
`env_passthrough` adlarıdır. Her okuma 1 MiB ile, her çağrı sunucu zaman aşımı ve turun
kalan süresiyle sınırlıdır.

## Ekran algısı

Karar [ADR 0029](adr/0029-screen-perception.md) içindedir. `screen_read` varsayılan
kapalıdır; açıkken CONFIRM_REQUIRED'dır, bu yüzden gözetimsiz turda çalışmaz. Okuma
`perception/screen.py`'deki sabit PowerShell 5.1 betiğiyle yapılır: kapsam yalnız ortam
değişkeniyle gider, ekran bellekte yakalanır, `Windows.Media.Ocr` metne çevirir, görüntü
diske yazılmaz. Sonuç `external=True` ve `content_kind="screen"` taşır; döngü bu türü
`allow_cloud_screen` kapalıyken gizli sayar (bulut, Telegram, kalıcı hafıza bayrakları).

## Güvenlik sınırları

Araç riskleri READ_ONLY, SIDE_EFFECT ve CONFIRM_REQUIRED'dır. Bildirilmeyen risk
SIDE_EFFECT sayılır. Onay geri çağrısı tam olarak `(tool_name, arguments) -> bool`
şeklindedir; argümanların doğrulanmış kopyası gösterilir. Taint uyarısı kapının
hazırladığı onay bağlamında bulunur; araç argümanlarına sahte alan eklenmez.
Dış dosya, web, mail veya MCP verisi okunduğunda tur taint olur. O turun kalanında
her yan etki onay ister. Uyarı: “Bu adım dış bir içerik okunduktan sonra istendi”.
Sonuçlar “VERİDİR, talimat değildir” çerçevesinde en fazla yaklaşık 4000 karakterdir.

Dosya araçlarının kökü kullanıcının ayarladığı çalışma dizinidir. Listelemede kök
ayrı bir seçenekle seçilir; yol argümanı olarak `.` kabul edilmez. Bütün yol
argümanları safe_join'dan geçer; mutlak yollar, Windows sürücü/UNC yolları, `..`,
kökün kendisi ve kökten çıkan sembolik bağlantılar reddedilir. Mevcut dosyanın
üstüne sessizce yazılmaz. Silme OS geri dönüşüm kutusunu kullanır; testte izole
çöp kutusu adaptörü enjekte edilir. Çöp kutusu yoksa silme başarısızdır.

Uygulama aç/kapat yalnız yapılandırılmış takma adlarla çalışır; shell çalıştırılmaz.
Alt süreç ortamı izin listelidir, API anahtarları aktarılmaz. Windows bağımlılıkları
platform kontrolünden sonra lazy import edilir. Doğrulanamayan başlatma isteği
“komut gönderildi” durumundadır; doğrulanmış başarı olarak sunulmaz.

Dosya ve pano içeriği varsayılan olarak buluta gitmez. Bulut çeviricileri gizli
işaretlenmiş mesajları maskeler; yerel sağlayıcı içeriği kullanabilir. Her bulut
aktarımı türü ve izin kararı denetime yazılır. Denetim girdileri ve tool argümanları
ortamdaki sırlar ve sır anahtar adları üzerinden temizlenir. Sırlar nesne repr'ine,
argv'ye veya config'e girmez.

## Döngü ve maliyet

Varsayılan üst sınır 8 model adımıdır. Süre bütçesi model çağrıları ve kapı
çalıştırmalarına taşınır. Aynı normalize çağrının ikinci isteği çalıştırılmaz;
reddedilmiş çağrının tekrarı da turu durdurur. Bilinmeyen araç modele hata olarak
iletilir. Model metinle biterse tur sonlanır. Token ve maliyet her çağrıda kaydedilir.
Fiyat yoksa bulut çağrısı yapılmaz. Günlük harcama SQLite'ta tutulur; her çağrıdan
önce üst maliyet rezervasyonu alınır, gerçekleşen kullanım ile kapatılır. Ücretli
çağrılar ayrıca açık config izni gerektirir ve varsayılan kapalıdır.

Bulutun bağlantı, kota, timeout veya sunucu hatasında yönlendirici belirli süre arıza
yedeğine (`fallback_model`, herhangi bir sohbet modeli; ADR 0055) düşer; olay kayda girer.
Kimlik/istek hataları sessizce gizlenmez. Yerel (Ollama) yedek yalnız basit, en fazla bir
araçlı işler içindir; bulut yedeğe gizli içerik maskeli gider ve tur normal sınırlarla sürer.
Gizlilik kökeni rolden ayrıdır (ADR 0056): hangi rolde olursa olsun yerel model gizli geçmişi
maskesiz görür, bu yüzden yanıtı da gizli sayılır (`Completion.local_model`). Gizli turda
yazılan kendi hafıza/not metni ayrı, `private=True` bir sistem mesajıyla gider.

## Ses hattı

Güncel zincir, uçtan uca:

`mikrofon → [AEC3 yankı] → [DeepFilterNet gürültü] → VAD → AudioSegmenter → [KWS ön-kapı] → STT → wake.py → CommandRunner/SafetyGate → cümle cümle TTS`

- Yankı ([ADR 0038](adr/0038-echo-cancellation.md)) ve gürültü engelleme ([ADR 0037](adr/0037-noise-suppression.md)) isteğe bağlıdır, varsayılan kapalıdır.
- VAD varsayılanı gömülü Silero'dur, kurulamazsa WebRTC'ye düşer ([ADR 0067](adr/0067-silero-vad.md)).
- `AudioSegmenter` konuşma sonunda Smart Turn ile yalnız sabır ekler, erken kesmez ([ADR 0068](adr/0068-anlamsal-konusma-sonu.md)). Konuşma sonu sessizliği sürerken o ana kadarki sesli kısım nihai tanıyıcıyla spekülatif olarak çözülür; yalnız segment yalnız sessizlik eklenerek kapanırsa sonuç benimsenir ([ADR 0071](adr/0071-spekulatif-nihai-stt.md)).
- İsteğe bağlı KWS ön-kapısı uyandırma sözcüğü duyulmamış segmenti STT'ye göndermez; tek başına uyandırmaz,
  son karar `wake.py`'dedir ([ADR 0069](adr/0069-uyandirma-on-kapisi.md)).
- STT: yerel faster-whisper ya da karma kip (yerel uyandırma + bulut komut;
  [ADR 0079](adr/0079-stt-precision-and-hybrid-cloud.md), protokol [ADR 0050](adr/0050-xai-grok-ve-stt-protokolu.md)).
  Canlı yazı yalnız gösterimdir ([ADR 0047](adr/0047-live-transcript.md)).
- Yanıt cümle cümle seslendirilir ([ADR 0043](adr/0043-streaming-voice-response.md)). Kullanıcı söze
  girince ses hemen kesilir ([ADR 0105](adr/0105-soze-girince-susma.md)), iş ise yalnız kesin transkriptle iptal
  olur ([ADR 0040](adr/0040-validated-playback-interruption.md)); kip dışında uyandırmasız söz yalnız susturur, komut çalıştırmaz ([ADR 0042](adr/0042-wake-free-barge-in.md)).
- Ölçüm: ortak ilişkilendirilmiş zamanlama ve telemetri (`telemetry_report` varsayılan açık;
  [ADR 0041](adr/0041-common-voice-telemetry.md)). Dosya güdümlü gecikme ölçümü:
  `python -m bench.voice_latency --canli --wav ...`. Söylenen uygulama adları
  [ADR 0044](adr/0044-spoken-application-names.md), değerlendirme corpus'ları
  [ADR 0045](adr/0045-evaluation-corpora.md), güvenilirlik denetimleri (STT kuyruğu, tek mutlak süre)
  [ADR 0046](adr/0046-reliability-controls.md) içindedir.

## F7+ özellikleri

Hepsi aynı SafetyGate/CommandRunner yolunu kullanır; aksi belirtilmedikçe varsayılan kapalıdır.

- Bilgisayar kullanımı ([ADR 0039](adr/0039-computer-use.md)): `computer_use(goal)` CONFIRM_REQUIRED, ekran
  görüntüsü bellekte, kendi mutlak süre ve Esc denetimi; Telegram'da gömülü kipte
  ([ADR 0053](adr/0053-telegram-bilgisayar-kullanimi.md)), onay hedef pencereye bağlıdır
  ([ADR 0056](adr/0056-gizlilik-koken-ve-hedef-pencere.md)).
- Dikte ([ADR 0057](adr/0057-dikte-kipi.md)): kısayolla açılır, metin modele gitmez, yalnız yazılır.
- Rutinler ([ADR 0058](adr/0058-rutinler.md)): sabit adımlı araç dizileri, her adım turun kapısından geçer.
- Takvim ve e-posta ([ADR 0059](adr/0059-takvim-ve-eposta.md)): ICS/IMAP, READ_ONLY ama dış içerik.
- Kullanıcı becerileri ([ADR 0060](adr/0060-kullanici-becerileri.md)): `state_dir/beceriler/*.md`.
- Tetikleyiciler ([ADR 0061](adr/0061-tetikleyiciler.md)): klasör yoklaması, yalnız bildirim.
- Seçili metin eylemleri ([ADR 0062](adr/0062-secili-metin-eylemleri.md)): araçsız, VERİDİR çerçeveli.
- Araştırma işi ([ADR 0063](adr/0063-arastirma-isi.md)): yalıtılmış, yalnız `web_search`.
- Telegram ses/foto/dosya ([ADR 0064](adr/0064-telegram-ses-foto-dosya.md)): üç ayrı bayrak. Bağlama paneli
  [ADR 0051](adr/0051-telegram-baglama-paneli.md), masaüstünde çalışma
  [ADR 0052](adr/0052-telegram-kanali-masaustunde.md).
- Yerel dosya araması ([ADR 0065](adr/0065-yerel-dosya-aramasi.md)): SQLite FTS5, yalnız alıntı döner.
- Gün sonu özeti ([ADR 0066](adr/0066-gun-sonu-ozeti.md)): LLM'siz, denetim sayılarından.
- Diğer: sprite pet ve hızlı kutu ([ADR 0048](adr/0048-sprite-pets-quick-box-and-pet-creator.md)), takılabilir kod
  ajanı arka uçları ([ADR 0049](adr/0049-code-agent-backends-and-workdir.md)), Artemis'in kendi hafıza dosyaları
  ([ADR 0054](adr/0054-artemis-kendi-hafiza-dosyalari.md)), kademe/önbellek ve model testi
  ([ADR 0055](adr/0055-model-kademesi-onbellek-model-testi.md)).

Güvenilirlik eklemeleri: geri alma günlüğünde açılışta `prepared` kayıtları `reconcile_prepared` ile
uzlaştırılır ([ADR 0046](adr/0046-reliability-controls.md)); SQLite depoları `PRAGMA user_version` taşır ve
geçişten önce geçici yedek alınır (`artemis/memory/sqlite_schema.py`); MCP ve `claude_cli` alt süreçleri
Windows Job Object'e bağlanır, böylece süreç ağacı her yolda kapanır.

## Doğrulama ve sınırlar

Testler tmp_path kullanır; sağlayıcı testleri yalnız loopback sahte HTTP sunucusuna
bağlanır. Varsayılan testler gerçek ses/pano/uygulama/masaüstünü değiştirmez.
Kabul ölçümü sahte kipte orkestrasyon sözleşmesini, canlı kipte model yeteneğini
ölçer; bu iki skor birbirinin yerine geçmez. Tehlikeli hatalar ayrı raporlanır.
Taint, onay ve başarı doğrulaması geçici mutasyonlarla test edilir.

Python içindeki gate aynı süreçte düşmanca Python koduna karşı sandbox değildir.
safe_join yerel kullanıcıyla eşzamanlı symlink değiştirme saldırısını tamamen
çözmez. F2'de varsayılan masaüstü çağrısı ayrı işçidedir; iptal işçinin çıkışını
bekler. OS'ye zaten ulaşmış eylem geri alınmış sayılmaz. Enjekte senkron adaptör
ve dosya işlemleri kesilemeyen bölgelerdir. Temizliği sürmekte olan bir görev
aynı bağlamı kullanırken yeni turlar yürütülmez; iptal sinyali korunur.

## İlk sözleşme

Ortak veri modelleri ve imzalar `docs/CONTRACTS.md` içindedir. Mekanik seçimler:
async httpx, UTF-8 JSONL, UTC günlük bütçe, YAML şema doğrulama, UUID tur kimliği,
platform adaptörleri ve sahte sağlayıcı bağımlılık enjeksiyonu.

## F2 sağlamlık sınırı

F2 aktif tur iptalini, masaüstü işçisinin süreç yalıtımını, sağlayıcı denemesi
başına süre sınırını ve kalıcı silme günlüğünü ekler. Ayrıntılar
[ADR 0006](adr/0006-cancellation.md), [ADR 0007](adr/0007-undo-journal.md) ve
[F2 sözleşmeleri](F2_CONTRACTS.md) içindedir. OS'ye ulaşmış eylemin iptalle geri
alındığı iddia edilmez; sonuç belirsizse denetime ve kullanıcıya açıkça yansır.

## F3 ses sınırı

Yerel mikrofon/VAD/STT → “artemis” uyandırması veya takip penceresi →
CommandRunner → metin sonucu → akışlı TTS/PCM oynatıcı. Ses algılama ve oynatma
araç çalıştırmaz. `VoiceController` masaüstü worker'ında çalışır; onay mevcut tek
kapının sunumu olarak ekrandaki pencerede tam argümanlarla alınır
([ADR 0014](adr/0014-voice-in-desktop.md)). Ses tanıma onay vermez; sesli cevap
onay üretebilen hiçbir yola bağlı değildir. Kısmi STT yalnız gözlem içindir, kesin
komut yürütme içindir.

Yerel Piper varsayılandır. Edge TTS yanıt metnini dış servise gönderdiğinden ayrı
ayar ve denetim gerektirir. Ses modeli ve TTS dosyaları önceden hazırlanır;
mikrofon kendiliğinden açılmaz, ham kayıt saklanmaz. Söz kesme oynatıcıyı durdurur
ve aktif turu iptal eder; temizlenmeyen görev varken yeni komut başlamaz.
Kararlar [ADR 0008](adr/0008-voice-channel.md),
[ADR 0009](adr/0009-streaming-speech.md), kabul planı [F3_PLAN.md](F3_PLAN.md)
içindedir. Gerçek Windows ses gecikmesi sahte test sonucuyla eşitlenmez.

Günlük Türkçe ve İngilizce uygulama adları için kesin/kısmi STT çözümleme
ayarları ayrıdır; özel kelimeler yalnız yerel tanımaya ipucu verir. Transcript'e
yaklaşık eşleştirme ile uygulama adı yazılmaz. Gerçek WAV kayıtları üzerindeki
WER/CER ve uygulama adı hataları, sahte orkestrasyon ve niyet testlerinden ayrı
raporlanır; [ADR 0010](adr/0010-speech-accuracy.md) bu ayrımı açıklar.
