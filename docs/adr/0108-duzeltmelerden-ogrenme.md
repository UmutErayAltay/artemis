# ADR 0108 — Bilgisayar kipi kullanıcının düzeltmesinden öğrenir

Tarih: 2026-12-26 · Durum: kabul

## Neden

Tanıyıcı adları hep aynı biçimde yanlış yazıyor ("Claude" yerine "Laude"). Kullanıcı komutu biraz farklı
yineliyor, ama bir sonraki sefer yine aynı hata oluyor.

## Karar

`artemis/channels/corrections.py` "duyulan -> kastedilen" çiftlerini tutar; model çağrısı yoktur.

- **Aday:** 30 sn içinde art arda iki komut, ilki başarısız, ikincisi başarılı, sözcükleri tek bir sözcük (ya da en
  çok 3 sözcüklük bitişik grup) dışında aynı, farklı kısım yazımca benzer (difflib >= 0,6). İki kez görülünce
  uygulanır.
- **Çelişki çifti siler:** aynı duyulana başka anlam, tersine düzeltme, ya da düzeltilmiş komut tutmayıp aynı söz
  yinelenince özgün hâlin tutması (yinelemede çift bilerek uygulanmaz).
- **Hiç öğrenilmez:** fiil ve komut sözcükleri, olumsuzluk, sayı, sıra, evet/hayır/durdurma; riskli (`needs_yes`),
  başkasına ulaşan (mesaj/arama: yanlış çift alıcıyı değiştirebilirdi), tırnaklı ya da yazdırılan söz.
- **İkinci kapı:** değiştirme `cancels_running`, `is_noise`, komut türü ya da adım sayısını değiştirecekse ya da
  riskli hâle getirecekse özgün metin kalır.
- **İzin metni:** `context.user_text` düzeltilmiş sözü alır. Ham söz verilseydi `open_application` yanlış duyulan adı
  "model tamamladı" sayıp açmayı reddederdi. Yıkıcı izin doğamaz: düzeltmeden önce de sonra da `needs_yes` yanlıştır,
  fiiller ve olumsuzluklar değişmez. Denetimdeki `turn_start` ham sözü tutar.
- **Depo:** `state_dir/corrections.json`, en çok 100 çift, atomik yazım, hafıza notlarıyla aynı koruyucu
  (`memory.encrypt_at_rest`). Bozuk dosya bir kez günlüğe yazılır, `clear()` çağrılana dek üstüne yazılmaz.
  `persist_memory` kapalıyken özellik kapalıdır. Denetim: `correction_learned`, `correction_applied` (yalnız çift).

## Sınır

Başarı bildiren ama yanlış işi yapan komuttan öğrenilmez. Yazdırma içeren komutlar ("arama kutusuna … yaz")
kapsam dışıdır. Öğrenilen çift "kapat" gibi komutların hedef adını değiştirebilir; onay kuralları aynen geçerlidir.
Ayarlar arayüzü henüz yok (`count`, `clear()`).

**Yalnız gitme/açma:** çift ancak tek ve zararsız bir "aç, geç, git, göster, oynat" emrinde öğrenilir ve
uygulanır; yasak fiil listesi hep bir fiili ("engelle", "arşivle") kaçırırdı. Sorulan soruya verilen
yanıt değiştirilmez. Uygulanınca anlaşılan ad söylenir; aynı söz 30 sn içinde yinelenirse duyulduğu gibi
denenir ve tutarsa çift silinir. Kipte "Artemis" denmeden gelen sözden de öğrenilir: başka bir sesin aynı
komutu bir kez tutmayan, bir kez tutan hâliyle iki kez söylemesi gerekir.
