# ADR 0105 — Söze girince Artemis susar; kipte "Artemis" denmez

Tarih: 2026-12-26 · Durum: kabul (Umut: "ben cümleye girdiğim gibi Artemis'in konuşmasını kesmesini istiyorum")

## Neden

Ses, cümle bitip yazıya dökülünce kesiliyordu (ölçülen ortanca 3,1-3,3 sn). Bilgisayar kipinde "yaz ve gönder" gibi
işler hâlâ "Artemis" istiyordu. Artemis'in sorduğu soruya "evet" denince soru unutulmuş oluyordu.

## Karar

1. Konuşma algılayıcısı `barge_in_ms` (180 ms) kesintisiz ses duyunca oynatma durur. İş iptal edilmez; cümle
   bitince olağan kurallar işler. ADR 0040 bunu gürültü yüzünden kaldırmıştı. Şimdi algılayıcı Silero (ADR 0067) ve
   kendini denetliyor: kestiği ses iki kez söz çıkmazsa (yankı, gürültü) canlı yazıda kendi sesimizde olmayan ilk
   sözcük beklenir. `barge_in_without_wake` kapalıysa söze girmek sesi kesmez.
   Ölçüm (38 gerçek söz, kulaklık mikrofonu): algılayıcı ortanca 0,20 sn, en geç 0,22 sn; canlı yazının ilk sözcüğü
   ortanca 1,5 sn. Konuşma olmayan 9 kayıtta algılayıcı hiç tetiklenmedi.
2. Kipte hiçbir söz "Artemis" istemez (ADR 0101 madde 3'ün son koşulu kalktı). Mesaj ve arama, açık emirse hemen
   yapılır. Silme, ödeme, paylaşma, onay ve hesap işi "Artemis" denmeden duyulduysa bir kez sorulur, "evet" yeter.
   Emir olmayan riskli söz ("kabul ediyorum") iş sayılmaz.
3. Modelin sorusu 60 saniye hatırlanır; sonraki yanıt aynı işi sürdürür. İzin yine kullanıcının kendi sözlerinden
   okunur, modelin sorusundan değil. Yalnız soru cümlesi okunur; emir olmayan söze uzun soru sorulmaz.
4. Kısa cümleler: "kontrol sende" açar (kapalıyken başına "Artemis" gerekir), "kontrol bende" kapatır.
   İngilizcesi "you have control" / "I have control".
5. Seçilen ekranla aynı cümledeki iş birlikte yapılır. "Brave'i 2. ekrana al" dendikten sonra kip boyunca orada
   çalışılır; ayar değişmez. "... sohbetine X yaz ve gönder" cümlesinde X tırnağa alınır.
6. Kip cümleleri, sekme/video kısa yolları (ADR 0104) ve pencere taşıma İngilizce de çalışır. İngilizce durdurma
   sözü ("wait") süren işi yalnız İngilizce arayüzde keser; "stop" ve "cancel" her zaman keser.
7. Süren işi yalnız "dur", "iptal", "vazgeç" gibi sözler ve kipi kapatmak keser; sıradakiler de düşer. Öteki
   her komut sıraya girer ve söylendiği sırayla yapılır. Önceden yeni emir süren işin yerine geçiyordu ve iş yarım
   kalıyordu (Umut: "dur-iptal demek işi iptal etsin, geri kalan komutlar sıraya eklensin").

## Sınır

Yankı giderici kapalı ve hoparlör açıkken Artemis oturum başında en çok iki kez kendini susturabilir.
Hoparlördeki bir dizinin "gönder" ya da "ara" demesi kipte komut sayılır; video izlerken kip kapatılmalıdır.
