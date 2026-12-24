# ADR 0101 — Bilgisayar kipi: kullanıcı ekranı adım adım yönlendirir

**Bağlam:** Umut (2026-12-24): "bilgisayar kontrolünü aldığında benim onu yönlendirerek işlem yaptırmamı
sağlayabilir miyiz? One Piece sekmesini aç, animeyi başlat, tam ekrana al gibi". Aynı günkü sesli denemede
7 ekran isteğinin hiçbiri tam bitmedi: metin modeli hedefi yeniden yazdı, isteği soruya çevirdi, her cümle
ayrı tur olduğu için açık sekme unutuldu.

## Karar

1. Kip açıkken söz metin modeline gitmez; kullanıcının cümlesi tek `computer_use` çağrısının hedefi olur
   (`artemis/channels/steering.py`). Çağrı SafetyGate'ten geçer; onay kipi, yıkıcı/mesaj/kapatma engelleri ve
   Esc'e iki kez basma aynen geçerlidir. Biten önceki komut modele not olarak
   verilir; durdurulan komut ne not ne de izin olarak taşınır.
2. Açma: "bilgisayarı kontrol et", pet'e tek sol tık ya da pet menüsü. Kapama: "bitti", "kontrolü bırak", aynı
   tık ya da 5 dakika komutsuz kalma. Tek tık önceden hızlı kutuyu açıyordu (ADR 0048); kutu menüye taşındı.
3. Sesli komut uyandırma sözcüğü istemez. Hoparlördeki sesin komut olmaması için çağrılmadan gelen söz yalnız
   kısa ve emirle bitiyorsa kabul edilir; gerisi süren adımı kesmeden atlanır. Silme, mesaj, arama, ödeme,
   onay ve hesap işleri için "Artemis" demek gerekir (`strict_rules.grants_risk`). Yeni komut süren adımı keser.
4. Kip açıkken görsel model yüklü, ana pencere küçük kalır; pet üstünde sarı nokta görünür.
5. Yalnız masaüstü köprüsü kurar. Telegram, CLI, rutin ve dış içerikten gelen metin ekranı yönlendiremez.

## Sınır

Kip açıkken mikrofonun duyduğu her söz, seçili bulut tanıyıcıya gidebilir (kesintisiz kipteki gibi).
Türkçe dublajlı bir videodaki kısa emir ("kapıyı aç") komut sanılabilir; "Artemis" zorunluluğu Umut'un
isteğiyle konmadı.
