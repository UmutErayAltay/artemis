# ADR 0109 — Gemini ile bulut tanıma

Tarih: 2026-12-27 · Durum: kabul

## Neden

Kullanıcının 47 klibinde (tek deneme, aynı kulaklık) `gemini-transcribe-1` kurulu large-v3-turbo'dan doğru:
komut WER %4,7 / %10,6, doğru hedef 14/14 / 13/14, sessizlikte uydurma 0/9 / 5/9. Yanıtı daha geç:
ortanca 1,8 sn / 0,5 sn. Ücretsiz sınır 30 istek/dk, 300 istek/gün; Google bu katmanda veriyi ürün
geliştirmede kullanır.

## Karar

- `voice.stt_cloud_protocol: gemini`, karma tanımanın (ADR 0079) üçüncü protokolüdür. Varsayılan `stt_mode: local`
  değişmez.
- `POST {kök}/interactions`, WAV base64 gövdede. Dil `tr`/`en` ise `language_codes`; `auto`da alan gitmez.
  `stt_hotwords` `custom_vocabulary` olarak gider (Whisper `prompt`undan farklı: sessizlikte yankılanmadı).
- **Bilgisayar kipinde gönderilmez:** her söz komuttur, günlük sınır dolar ve her adım ~1,3 sn gecikirdi.
- **Yerel ad ipuçları korunur:** öteki protokollerde yerel tanıyıcı yalnız uyandırma sözcüğünü ipucu alır. Gemini'de
  yerel metin bilgisayar kipinde ve yedekte komuttur; ipuçsuz komut hatası iki katına çıkıyor (large-v3: %8,2 → %17,6).
- Hata, 429 ve 8 sn zaman aşımında yerel metin kullanılır (`stt_cloud_fallback`).
- Panelde Google sunucusu seçilince protokol ve model önayarlanır; başka sunucuya geçince geri alınır.

## Sınır

- Dikte ve Telegram sesi karma ayarını izler ve yerel yedeği yoktur (ADR 0057, 0064).
- Oyun modunun bulut hedefi Gemini'yken bilgisayar kipi açılırsa komutu işlemcideki small yazar.
- Gürültü, başka mikrofon ve akışlı model ölçülmedi. Anahtarın ücretli olup olmadığı API'den görülemez.
