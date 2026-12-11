# ADR 0096 — Kod imzalama yolu kaldırıldı

- Tarih: 2026-12-11
- Durum: Kabul edildi
- Değiştirdiği: [ADR 0088](0088-ses-modeli-saglik-yoneticisi-ve-windows-dagitim-hatti.md) (SignPath imza yolu)

## Bağlam

ADR 0088 kurucu ve EMA yan süreç yürütücüsü için tek imza yolu olarak SignPath Foundation'ı
seçmişti; workflow'lar sırlar tanımlanınca imzalayacak, yoksa imzasız devam edecek şekilde
kuruluydu. SignPath başvurusu onaylanmadı ve depoda SignPath sırrı hiç tanımlanmadı. Her sürümde
çalışmayan dallar, "başvuru beklemede" diyen notlar ve kullanılmayan bir politika belgesi kaldı.

## Karar

- `release-windows.yml` ve `release-ema-addon.yml`'dan imza modu, imzasız yükleme, SignPath
  imzalama, imza doğrulama ve "imzasız devam" adımları kaldırıldı. Sürüm notu kurucunun imzasız
  olduğunu sabit metinle söyler.
- `docs/CODE_SIGNING_POLICY.md` silindi; README, kılavuz ve güvenlik belgesi imzasız dağıtımı ve
  `SHA256SUMS.txt` doğrulamasını anlatır.
- Güvenlik değişmez: güncelleyici indirdiğini GitHub API'sindeki SHA-256 özetiyle doğrular
  (ADR 0081, 0094). Testler workflow'a PFX/signtool gibi ikinci bir imza yolu girmediğini denetler.

## Sonuç

SmartScreen "bilinmeyen yayıncı" uyarısı sürer. İleride imza gelirse yeni ADR ile eklenir.
