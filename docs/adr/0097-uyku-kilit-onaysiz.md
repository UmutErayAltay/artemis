# ADR 0097 — Uyku ve kilit temiz turda onaysız

- Tarih: 2026-12-14 (karar tarihi: 2026-11-20, sahip Umut)
- Durum: Kabul edildi
- İlgili: [ADR 0031](0031-window-and-system-control.md), [ADR 0090](0090-oto-onay-kapsami-ve-lekeli-rutin-kaydi.md)

## Bağlam

ADR 0031 `sleep` işlemini CONFIRM_REQUIRED yazıyordu; kod (`tools/plugins/system.py`) ve
`tests/test_system_tools.py` ise 2026-11-20'de sahibin kararıyla `lock`, `sleep` ve
`cancel_shutdown` işlemlerini temiz turda onaysız çalıştırıyor. Belgeler koddan geri kaldı.

## Karar

- `power(action="lock" | "sleep" | "cancel_shutdown")` SIDE_EFFECT'tir; temiz turda onay istemez.
  Dış içerik bulaşmış turda 3. kural gereği yan etki olarak yine onay ister.
- `shutdown` ve `restart` CONFIRM_REQUIRED kalır; gecikme en az 30 sn'dir.
- Kod davranışı değişmedi; yalnız CLAUDE.md ve ADR 0031 bu karara hizalandı.
