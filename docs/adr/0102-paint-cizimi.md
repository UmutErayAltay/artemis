# ADR 0102 — Paint'te çizim: çizgileri model değil kod çeker

**Bağlam:** Umut (2026-12-24): "paint i açıp, paint te kalp çiz ya da başka bir şey desem yaptırabilir miyiz?".
Ekran oturumunda sürükleme eylemi yok ve 4B görsel model çizgi noktası üretemiyor. Denenen üç yol: emoji hattı
(her konuda temiz, konu sayısı sınırlı), internetten resim (25 konunun 20'si tanındı), büyük modelin SVG yazması
(Haiku 5.5: 24/24 çizdi, 4-23 sn, çoğu ilk bakışta tanındı; ücretsiz Nemotron Super VL 9/12, 47-154 sn).

## Karar

1. Yeni araç yok. `computer_use` hedefi tek başına bir çizim isteğiyse (`draw_request.py`) oturum yerine çizim yolu
   çalışır. Onay, ekran kilidi, Esc ve bilgisayar kipi aynıdır; Paint `open_application` ile kapıdan geçerek açılır.
2. Kaynak: güçlü modelde model SVG yazar; hafif kipte sözlükteki emoji hattı, sözlükte yoksa modelin seçtiği emoji.
   `computer_use.draw_web_images` (varsayılan kapalı) açıksa sözlükte olmayan konu Wikimedia Commons'ta aranır.
   "İnternetten bul" denince iki kipte de arama yapılır; ayar kapalıysa yapılmaz, nasıl açılacağı söylenir.
3. Dışarı yalnız çizilecek konu gider ve sözcükleri kullanıcının kendi cümlesinde geçmelidir. Gizli profilde arama
   yoktur. Resim bellekte çizgiye çevrilir, diske yazılmaz. Wikimedia iletişim bilgisi vermeyen istemciyi 403 ile
   reddeder; istekler projenin GitHub adresini taşır (Umut'un onayı, 2026-12-24).
4. Çizim, Paint penceresindeki en büyük tam beyaz dikdörtgene yapılır; var olan çizimin üstüne çizilmez. Her çizgiden
   önce noktadaki pencere, çizgi boyunca ön plan ve durdurma denetlenir. Farenin düğmesi her durumda bırakılır.
5. İlk çizgi iz bırakmazsa ya da tuval kararırsa (yanlış araç seçili) durulur. `ok` yalnız çizgilerin en az %80'i
   ekranda görülünce döner; bu, resmin konuya benzediğini kanıtlamaz.

## Sınır

Yalnız Paint, yalnız tek renk ve dolgusuz. Kalem aracı koddan seçilmez. İnternetten gelen resim yanlış konu olabilir;
"başka bir tane çiz" sıradakini dener. Sıralama yalnız çizginin sadeliğine ve resmin adına bakar: 10 konulu denemede
"buzdolabı" soğutma şeması getirdi. Commons araması sık sık "yoğun" der; o zaman bulunamadı değil, ulaşılamadı denir.
Konunun yalnız son adı sözlükteyse ("atın üstünde adam") en yakın emoji çizilir ve bu söylenir.
