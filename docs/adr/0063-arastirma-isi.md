# ADR 0063 — Arka plan araştırma işi

**Bağlam:** "Şunu araştır, rapor yaz" isteği kullanıcı başka işle uğraşırken arka planda çalışmalı.
Sorun: araştırma döngüsü web sayfası okur (turu lekeler) sonra yine `web_search` çağırır (dışarı
giden araç); normalde her çağrı onay ister, arka plan işi bu yüzden imkânsız olurdu. Sızıntı için
bağlamda özel veri gerekir; bu yüzden onay kuralı değil özel veri kaldırıldı.

## Karar

1. **Başlatma her zaman onaylı.** `research_start(topic, max_searches)` CONFIRM_REQUIRED'dır;
   onayda konu ve sayı görünür. Bu onay tam o sayıda (config'teki `research.max_searches` ile
   sınırlı, varsayılan 12) `web_search` için ön onaydır. Taslakta `depth` denmişti; derinlik
   doğrudan arama sayısı olarak verildi, onay ekranında görünsün diye.
2. **Yalıtılmış döngü.** İş kendi `AgentLoop`'unu çalıştırır: boş geçmiş, yalnız `web_search`
   içeren registry kopyası (`ToolRegistry.only`; kayıtlı bir sayfa getirme aracı yok, yenisi
   yazılmadı), kullanıcıdan ayrı `ToolContext` (yalnız arama işlevi servis). Sistem istemi
   `AgentLoop(system_prompt=...)` ile VERİLİR: doluyken hafıza notları, companion dosyaları,
   beceriler, uygulama listesi ve ipuçları hiç eklenmez. Kapı değiştirilmedi.
3. **Onay geri çağrısı.** `web_search` sayaç bitene dek onaylanır, geri kalan her şey reddedilir ve
   `research_denied` denetimine yazılır. Kapı ilk aramayı (temiz tur) sormadan geçirdiği için sayaç
   arama işlevinde tutulur; her arama `research_search` (iş kimliği, kalan) olarak denetlenir ve
   sayaç bitince arama hata döner.
4. **Sınırlar.** `research.max_seconds` (600) hem döngü süresi hem dış sınırdır; normal adım
   sınırı, günlük bütçe defteri ve `allow_paid` sağlayıcı yolunda aynen geçerli, bütçe aşımı iş
   `error` olur. Aynı anda tek iş.
5. **Çıktı.** `state_dir/arastirma/<iş-kimliği>.md` (rapor + kaynak URL'leri; geçici dosya +
   `os.replace`). Dosya adı yalnız iş kimliğinden gelir, konu yola girmez. `research_result` sonucu
   `external=True`, `content_kind="web"`. Kasaya kendiliğinden yazılmaz.
6. **Araçlar.** `research_start`, `research_status` (READ_ONLY), `research_result` (READ_ONLY,
   dış), `research_cancel` (SIDE_EFFECT; "sent" döner, durma doğrulanmadan başarı denmez).
7. **Durum.** `state_dir/research.sqlite3`; süreç ölürse çalışan iş açılışta `uncertain` olur,
   yeniden başlatılmaz. Tamamlanınca LLM'siz toast: "Araştırma bitti: <konu>".
8. `research.enabled` varsayılan `false`; kapalıyken `research_*` araçları modele hiç görünmez.

## Bilerek yapılmayanlar

- Kod-ajanı iş deposu paylaşılmadı (alt süreç ve depo kilidi taşıyor); kalıp küçükçe yinelendi.
- Telegram bildirimi eklenmedi (mevcut `notify_telegram` kuralları dışında); Telegram kanalı
  (`with_code_agent=False`) işi başlatamaz, ikinci runtime çalışan işi `uncertain` yapmasın diye.
- Sayfa getirme, sonuç özetleme için ikinci model, kasaya otomatik yazma yok.
- Paneldeki iş listesi eklenmedi; durum `research_status` ve bildirimle izlenir.

## Ek karar (2026-12-08) — Arama özetleri ve güvenli sayfa okuma

**Neden:** Yalnız arama başlıkları ve URL'leri döndüren `web_search`, modelin "X sitesinde bilgi var" biçiminde başlık tekrarlamasına yol açıyordu; gerçek sentez için sayfa metni gerekti.

1. **Arama özetleri:** `SearchParser`, DuckDuckGo sonuçlarındaki `result__snippet` özetlerini isteğe bağlı `snippet` alanıyla ayrıştırır.
2. **Güvenli `web_fetch` aracı (`artemis/tools/web_fetch.py`):** `ResearchJobs` döngüsünde `{"web_search", "web_fetch"}` açılır. `web_fetch`, tarayıcı MCP ile aynı `check_url` SSRF politikasını (`http/https` dışı, `user@host`, `localhost` ve özel/loopback IP'lere yönlendirme engeli) uygular; video/sunum/ikili URL'leri eler, yanıt boyutunu (512 KB) ve düz metin uzunluğunu sınırlar (`external=True`, `outbound=True`).
3. **Ön-onay ve küçük bağlam bütçesi:** `research_start(topic, max_searches, max_fetches)` onayında sayfa okuma üst sınırı (`research.max_fetches`, varsayılan 6) da gösterilir ve sayaç/denetim (`research_fetch`) iş içinde izlenir. `primary_model` bağlam penceresi `<= 8192` ise (ör. yerel `artemis-4b` 6144) sayfa okuma üst sınırı otomatik 4 sayfa ve 1800 karakter ile kısılır.

## Ek karar (2026-12-08) — DNS yeniden bağlama (TOCTOU) kalan riski

**Bağlam:** `web_fetch` (`artemis/tools/web_fetch.py`), önce `check_url()` ile host'u çözüp özel/yerel adresleri reddeder, ardından `httpx.stream()` ile HTTP isteğini açar. Bu iki adım arasında kısa ömürlü DNS kaydının başka bir IP'ye dönmesi (DNS yeniden bağlama / TOCTOU) kuramsal olarak mümkündür.

**Karar:** `httpx` taşıma katmanında özel IP sabitleme (IP pinning / TLS SNI yönlendirmesi) kurulmadı. ADR 0032'deki yaklaşımla uyumlu olarak bu durum kabul edilen kalan risk sayılır:

- **Kalan risk:** `check_url()` doğrulamasından sonra `httpx.stream()` çağrısının adresi yeniden çözmesi (DNS yeniden bağlama); ölçülürse ayrı ADR ile ele alınır.
- **Mevcut azaltımlar:**
  1. **Her yönlendirmede yeniden denetim:** `follow_redirects=False` ile her `Location` adımı (`MAX_REDIRECTS = 5`) kontrol karakterleri ve `check_url()` politikasından yeniden geçer.
  2. **Özel IP ve şema reddi:** Loopback, özel, link-local, CGNAT, çoklu yayın ve çözülemeyen adresler ile `http`/`https` dışı şemalar, `user@host` ve ASCII kontrol karakterleri reddedilir.
  3. **Boyut ve süre sınırları:** İstekler `Accept-Encoding: identity` ile gider; yanıt hem ham hem açılmış akışta `MAX_RESPONSE_BYTES` (512 KB), metin uzunluğu (`max_chars`), istek süresi (`FETCH_TIMEOUT_SECONDS`) ve iş süresi (`research.max_seconds`) ile sınırlıdır.
  4. **Bağlam yalıtımı:** Araştırma işi özel veri görmez ve kullanıcı `state_dir`'inden ayrı iş dizini kullanır (`trusted_sites.json` paylaşılmaz).

