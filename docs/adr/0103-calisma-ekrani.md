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
5. Yazıya yanlış dökülen ad okunuşundan bulunur: 2026-12-25 gecesi "Claude" hiç doğru yazılmadı ("Cloud", "Laude",
   "Clawde") ve öndeki pencere işlem gördü.
   - Okunuşa yalnız adın beklendiği yerde bakılır ("X'i 2. ekrana al", "X'i öne getir", "X uygulaması", "X'i küçült"):
     bütün cümlede "kaldı" Claude'a 0,9 benziyordu. Adın bütünü karşılaştırılır; tek sözcüğe bakınca "Komut istemini"
     Steam'i, "Android Studio'yu" VS Code'u seçiyordu.
   - Benzerlik 0,84'ün altındaysa ya da ikinci aday yakınsa eşleşme sayılmaz (75 uygulama adının ikilileriyle ölçüldü).
     Bilinen site adı ("Netflix'i öne getir") tarayıcıyı anlatır.
   - Bulunamayan ad için başka pencereye dokunulmaz. `window_control` da denetlenir: küçük model adı bulamayınca
     Artemis'in ya da Brave'in penceresini seçip "doğrulandı" diyordu. İki ad söylendiyse ve seçilen ikisi de değilse
     sorulur.
   - Oturum içinde başlık çubuğundaki "Kapat" ve "Küçült" ile Alt+F4, öndeki pencere adı söylenen değilse çalışmaz: ilk
     pencere kapanınca model alttakini de kapatabilir.
   - "X'i öne getir" modele gitmez; iş kalmadıysa oturum açılmaz, çünkü oturumun bitişi Artemis'in penceresini öne getirir.
6. "Bir de ...", "sonra ..." ile başlayan sesli komut süren adımı kesmez, bitince başlar. "Dur", Esc ve
   Durdur düğmesi ikisini de durdurur.

## Sınır

Ekran değiştiren pencere büyütülür. İş sırasında öbür ekranda yazı yazan kullanıcının odağı geri alınır.
Ad sayılan yerde uygulamayı tarif eden söz ("müzik çaları öne getir") pencere adına uymuyorsa reddedilir; adını
söylemek gerekir. Çok bozulan ad ("Klot", "Zum") da eşleşmez, reddedilir. Söylenen uygulama kapalıysa okunuşu benzeyen açık
uygulama seçilebilir; 75 adda tek örnek Krita ile Armoury Crate.
Kesme işareti olmayan ad ("discordu kapat") ile "X'i tam ekran yap" kapalı uygulamada reddedilmez, öndeki pencerede
çalışılabilir. Kısaltma ("LoL'ü kapat") ve sayfa yakınlaştırması ("Zoom'u küçült") yanlışlıkla reddedilebilir.
Tek cümlede tek pencere taşınır ("Discord ve Brave'i 2. ekrana al" ikisini birden taşımaz).
"One Piece sekmesini 2. ekrana al" yalnız sekmeyi değil tarayıcı penceresini taşır. Seçilen ekran takılı değilse
öndeki pencerede çalışılır.
