# ADR 0103 — Çalışma ekranı: ekranı kullanıcı, pencereyi kod seçer

**Bağlam:** Umut (2026-12-25): "bilgisayar kullan kipinde ekran seçelim, o ekranda işlerini halletsin, uygulama açık
görünüyor ama ekranda yok ise o seçtiğimiz ekrana çeksin". Aynı geceki denemede önde 2. ekrandaki Claude vardı;
"One Piece sekmesini aç" onun yazı alanında çalıştı ve bir kez "Tamam" dendi. İki ekranın öğe listesi (~16.500
karakter) yerel modelin bağlamına (~6.600) sığmadığı için modele iki ekranı birden vermek çözüm değildir.

## Karar

1. `computer_use.screen`: 0 öndeki pencere (varsayılan, eski davranış), 1 ana ekran, sonrakiler soldan sağa. Pet
   menüsünden, Ayarlar'dan ya da kipte "2. ekranda çalış" / "ekran seçimini kaldır" diyerek seçilir. Yalnız kipte
   değil, bütün `computer_use` oturumlarında geçerlidir. Cümlede söylenen ekran o iş için ayarın önüne geçer.
2. Pencereyi kod seçer (`artemis/computer/work_window.py`): adı geçen uygulama, sekme/video sözünde tarayıcı, yoksa o
   ekranın en üstteki penceresi. Adı geçen uygulama başka ekranda ya da simge durumundaysa önce ekrana çekilir.
   Uygun pencere yoksa iş başlamaz; öndeki pencereye dokunulmaz.
3. Her adımdan önce öndeki pencerenin ekranı denetlenir. İş sırasında açılan pencere ekrana çekilir; kullanıcı öbür
   ekranda bir yere tıkladıysa ya da çalışılan pencereyi taşıdıysa pencere geri alınır, alınamazsa oturum durur.
4. "Brave'i 2. ekrana al" ve "pet'i 2. ekrana taşı" modele gitmeden kodla yapılır. Başka sürükleme isteği
   reddedilir: sürükleme eylemi yoktur, model başka yere tıklayıp "bitti" diyordu.
5. "Bir de ...", "sonra ..." ile başlayan sesli komut süren adımı kesmez, bitince başlar. "Dur", Esc ve
   Durdur düğmesi ikisini de durdurur.

## Sınır

Ekran değiştiren pencere büyütülür. İş sırasında öbür ekranda yazı yazan kullanıcının odağı geri alınır.
Tek cümlede tek pencere taşınır ("Discord ve Brave'i 2. ekrana al" ikisini birden taşımaz).
"One Piece sekmesini 2. ekrana al" yalnız sekmeyi değil tarayıcı penceresini taşır. Seçilen ekran takılı değilse
öndeki pencerede çalışılır.
