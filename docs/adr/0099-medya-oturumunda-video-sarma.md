# ADR 0099: Video sarma Windows medya oturumuyla (issue #120 faz 1)

## Karar

`media_control` aracına `seek` eylemi eklendi. Model yalnız kullanıcının zaman ifadesini
`position` olarak verir; saniyeye çevirme `artemis/tools/media_time.py` içindedir ("3.30" =
3 dk 30 sn). Sarma, mevcut hedefli oturum betiğinde `TryChangePlaybackPositionAsync`
ile yapılır; `IsPlaybackPositionEnabled` kapalıysa sarılmaz. Başarı yalnız komuttan sonra
güncellenen zaman çizelgesi istenen anı gösteriyorsa bildirilir, aksi halde `sent`.

## Neden

Küçük model zaman çubuğunda koordinat hesaplayamıyor. Yeni araç yerine eylem: aynı hedefleme,
kapı ve araç grubu kullanılır; `auto_mode_ok` eklenmez.

## Kapsam dışı

Bitiş anında duraklatma (aralıkta yalnız başa sarılır ve bu kullanıcıya söylenir), göreli
sarma, tarayıcı `currentTime`, uygulama kısayolları ve zaman çubuğuna tıklama.
