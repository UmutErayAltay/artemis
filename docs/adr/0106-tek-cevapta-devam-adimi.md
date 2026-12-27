# ADR 0106: Kısa cevap ve tek cevapta devam adımı

Tarih: 2026-12-26 · Durum: kabul edildi, gerçek modelle ölçülmedi

## Sorun
24-26 Aralık denetim kaydında biten iş ortanca 19 sn, adım 13 sn, iş başına 4 model çağrısı.
Haiku çağrı başına 551 token yazıyor; sürenin neredeyse tamamı bu yazım.

## Karar
- Claude yürütücüsünün istemine `COMPACT_ADDENDUM` eklenir: gerekçe en çok 6 sözcük, `observed` ve
  `progress` yalnız gerektiğinde. Yerel modeller eğitildikleri istemi görmeye devam eder.
- Tıklama ya da tuştan sonra cevap en çok iki `then` adımı taşıyabilir; yalnız `type` ve `key`.
- Devam adımı modele yeniden sorulmadan uygulanır ama ekran yeniden okunur ve bütün kapılar
  (`_act`: süreç yasağı, yıkıcı öğe, eskilik, onay, tekrar) o anki ekranla çalışır.
- Pencere ya da başlık değiştiyse, odak tıklanan alanda değilse (parola alanı, sayfa gövdesi),
  bir adım engellendiyse veya adım hassassa zincir atılır
  (`computer_follow_dropped`) ve karar modele döner. Tek istisna: tarayıcıda `ctrl+l` ile başlayan
  zincirde adres çubuğuna giden `enter`; onay kipinde yine sorulur. Alanın adına güvenilmez:
  adres çubuğu, web sayfasının bütünüyle üstünde kalan alandır; yeri bilinmiyorsa zincir atılır.
- "Bitti" doğrulaması ayrı çağrı olarak kalır, yalnız kanıtı kısalır. Görsel model 24 görevin 5'inde
  erken "bitti" dedi; doğrulamayı ölçmeden kaldırmak hızı doğruluktan almak olurdu.

- Bilgisayar kipi açıkken konuşma başladığı an yerel görsel model önden yüklenir (istem gitmez).
  Kip kapalıyken ya da iş sürerken yüklenmez; komut gelmezse 30 sn sonra ayara göre boşaltılır.

- Bilgisayar kipinde "…, sonra …" diye bağlanan söz adımlara bölünür. Her adım ayrı oturum, ayrı
  doğrulama ve ayrı izindir; doğrulanmayan adımda durulur ve hangisi olduğu söylenir. Tırnak,
  yazdırılan metin, "onu/bunu" ya da tek sözcüklük adım varsa söz bölünmez.

## Sonuç
Adres açma 3 yerine 1, alana yazma 2 yerine 1 karar çağrısı. Kazanç ve doğruluk eski sürümle
karşılaştırılmadan sayı verilmez.
