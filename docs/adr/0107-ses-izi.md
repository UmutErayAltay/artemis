# ADR 0107 — Ses izi: bilgisayar kipinde başka sesleri yok sayma

Tarih: 2026-12-26 · Durum: kabul

## Sorun

Bilgisayar kipinde ([ADR 0101](0101-bilgisayar-kipi.md), [ADR 0105](0105-soze-girince-susma.md))
Artemis uyandırma sözcüğü aramadan duyduğu konuşmayı komut olarak işler. Bu yüzden televizyon
veya odadaki başka bir kişinin konuşması istenmeden ekran işlemi tetikleyebilir.

## Karar

1. **İsteğe bağlı ve varsayılan kapalı.** `voice.speaker_print: false`,
   `voice.speaker_threshold: 0.4` (`0 < eşik < 1`). Kapalıyken hiçbir model içe aktarılmaz,
   indirilmez ve hesaplanmaz.
2. **Yerel model ve doğrulama.** `artemis/channels/voice/speaker.py` içinde
   `sherpa_onnx.SpeakerEmbeddingExtractor` (CPU, 1 iş parçacığı) kullanılır; sabitlenmiş
   `csukuangfj/speaker-embedding-models` (`3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx`,
   yaklaşık 28 MB) ilk açılışta bir kez indirilir ve yüklemeden önce SHA-256 özeti doğrulanır.
3. **Yalnız sayısal ses izi.** `SpeakerPrint` en çok 20 birim vektörü `state_dir/ses-izi.json`
   içinde Windows hesap korumasıyla (DPAPI, `artemis/memory/protect.py`) atomik yazar. Ham ses
   veya konuşma metni asla saklanmaz.
4. **Öğrenme ve hazırlık.** Yalnız aynı sözde uyandırma sözcüğü içeren, kabul edilmiş komutlardan
   (bas-konuş, yankı ve kendi çıktımız sırası hariç) komut gönderildikten sonra arka plan iş
   parçacığında öğrenilir (gecikme eklemez). 10 örnek toplanınca diğerlerinin ortalamasına eşikten
   uzak aykırılar elenir; 10 örnek kalırsa hazır olur. Hazır olduktan sonra yalnız eşik ve
   üzerindeki örnekler en eskisinin yerine eklenir. Bozuk veya çözülemeyen dosya sessizce
   değiştirilmez; sıfırlanana kadar kapalı kalır.
5. **Yalnız bilgisayar kipinde eleme.** Ses izi hazırken, yalnız bilgisayar kipinde uyandırma
   sözcüğü olmadan duyulan (`overheard`) ve durdurma sözü olmayan (`cancels_running` dışı) komutlar
   sınanır. Eşiğin altında kalan ses `other_speaker` nedeni ile düşürülür; benzerlik ölçüm için
   `speaker_similarity` olarak yayınlanır. Hazır değilse, ses kısaysa veya beklenen hata olursa
   mevcut davranış değişmez.
6. **Asla yetki vermez.** Ses izi hiçbir zaman onay, izin veya `needs_yes` atlaması sağlamaz;
   yalnızca bir komutu düşürebilir.
7. **Dosya doğrunun kaynağıdır.** Panel izi silince çalışan ses kanalı da belleğindekini bırakır;
   sıfırlama ses açılırken ya da öğrenme sürerken gelse de eski örnekler geri yazılmaz.
   Sınama ve öğrenme hataları kullanıcıya ayrı ayrı, oturumda birer kez söylenir.

## Sınırlar

- 1 saniyeden kısa konuşmalar değerlendirilmez (olduğu gibi geçer).
- Kullanıcının kendi sesinin hoparlörden veya kayıttan oynatılması (replay) ayırt edilmez.
- `0.4` eşiği 2026-12-26'da gerçek seslerle ölçüldü: kullanıcının 11 kaydıyla kurulan iz, ayrılan 27
  kaydın hepsini tanıdı (en düşük 0,522); Common Voice'tan 600 yabancı kaydın 48'i eşiği geçti (%8, en
  yüksek 0,543). `0.45` bunu 18'e indirir ama kayıtların hepsi aynı kulaklıkla yapıldığı ve başka
  mikrofon ölçülmediği için eşik düşük bırakıldı. Bilgisayar kipinde canlı ölçüm yapılmadı.
