# ADR 0095 — Onay yorgunluğu: riskli onayın görsel ayrımı

- Tarih: 2026-12-10
- Durum: Kabul edildi
- İlgili: [ADR 0036](0036-site-acma-okuma-onayi.md) (site için bir daha sorma), [ADR 0039](0039-computer-use.md) (otomatik kip)

## Bağlam

Onay penceresi tam araç adını ve doğrulanmış argümanları gösteriyor. Dış bir geri bildirim, bunun
tek başına yetmediğini hatırlattı: kullanıcı uzun bir oturumda çok sayıda sıradan onay görürse
"Evet"e alışkanlıkla basar ve asıl tehlikeli onayı da okumadan geçer. Onay sisteminin değeri iki
sayıyla birlikte ölçülmeli: engellenen riskli eylem ve kullanıcının okumak zorunda kaldığı sıradan
onay.

## Karar

Kapı (`SafetyGate`) onay sorarken `pending_risk`'i bildirir; masaüstü `Approval.risky` alanı
`CONFIRM_REQUIRED` çağrılarda `True` olur. Bu pencerede:

- üstte kırmızı `approvalDanger` uyarısı: "Dikkat: bu işlem geri alınamayabilir. Ayrıntıları okuyup
  öyle onaylayın." (geri alınabilen silmeler de olduğu için "alınamayabilir");
- Evet düğmesi `primary` yerine kırmızı `danger` görünümündedir;
- varsayılan düğme ve odak yine "Hayır"dır; Evet **her zaman hemen etkindir**.

Politika değişmez: hangi çağrının sorulacağına yine yalnız kapı karar verir (değişmez kural 1);
bu değişiklik yalnız sunumdur.

## Reddedilen seçenekler

1. **Evet düğmesini birkaç saniye pasif tutmak.** Ürün sahibi reddetti: Evet hiçbir zaman pasif
   veya gecikmeli olmayacak.
2. **"Bu oturumda aynısı için bir daha sorma".** Bugün `READ_ONLY` çağrılar hiç sorulmuyor, temiz
   turdaki `SIDE_EFFECT` çağrılar sorulmuyor, siteler için zaten "bir daha sorma" var (ADR 0036).
   Geriye kalan onaylar `CONFIRM_REQUIRED` işlemler ve dış içerik sonrası yan etkiler; değişmez
   kural 3 ve 4 bunların her seferinde sorulmasını ister (prompt injection'a karşı asıl koruma).
   Oturumluk izin ya bu kuralları deler ya da hiç devreye girmez.

## Açık iş

Oturum başına gösterilen onay sayısı ile riskli onay oranını ölçen bir metrik ve uzun bir oturumun
sonunda riskli onayın fark edilip edilmediğini sınayan kullanıcı testi henüz yok.
