# ADR 0104 — Sık ekran komutları modelsiz yapılır

Tarih: 2026-12-26 · Durum: kabul (Umut: "Hızdan başla")

## Neden

24-26 Aralık'ta biten 26 ekran işi ortanca 21 sn sürdü, 16 sn'si model. "Tam ekranı al" gibi bir tuşluk iş modeli
üç kez çağırıyordu: ne yapayım, bitti mi, doğrula.

## Karar

1. `computer/quick.py` cümleyi yan cümlelere böler. Kalıba tam uyanlar koddan yapılır: sırayla ya da adıyla sekme,
   yeni/sonraki/önceki sekme, tam ekran, sayfa kaydırma, geri. İlk uymayan yan cümleden sonrası modelindir.
2. Girdi, modelin adımlarıyla aynı kapılardan (`_act`) geçer. Yalnız öndeki pencere bilinen bir tarayıcıysa çalışır.
3. "Bitti" yalnız Windows'tan okunan kanıtla denir: pencere başlığı, tam ekran boyutu, sekme sayısı, öğe konumları.
   Kanıt yoksa sekme ve tam ekranda model devralır; yeni sekme, geri ve kaydırma yinelenmez, doğrulanamadığı söylenir.
4. "Animeyi başlat"ta düğmeyi model bulur. Oturum başında çalan video yoksa ve tıklamadan sonra çalmaya başladıysa
   modelin "bitti" ve doğrulama turu atlanır.
5. "Videoyu durdur / devam ettir" ekrana bakılmadan Windows medya oturumuna gider; oynatıcı yanıt vermezse
   ekranda denenir.

## Sınır

Ad birden çok sekmeye uyuyorsa ya da yanlış duyulduysa model karar verir. Aynı başlıklı iki sekmede başlık kanıtı
hangisinin açıldığını ayırmaz. "f" kısayolu olmayan sitede tam ekran modele kalır.
