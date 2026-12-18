# ADR 0098 — Bench küme ayrımı (dev/heldout/taze), parametreli varyantlar ve güven aralığı

- Tarih: 2026-12-16
- Durum: Kabul edildi (Faz 1)
- İlgili: [ADR 0045](0045-evaluation-corpora.md), [ADR 0055](0055-model-kademesi-onbellek-model-testi.md)

## Bağlam

Metin ve model bench'leri (`bench/senaryolar.yaml`, `bench/model_testi.yaml`) uzun süredir aynı
küçük ve sabit senaryo kümesiyle ölçülüyor. Sistem istemi, hızlı yol kuralları ve model ayarları
aynı senaryolara bakılarak geliştirildiği için ölçülen başarı gerçek kullanımdan yüksek
görünebilir (overfit). Ayrıca çoğu senaryo tek ifade, sabit dosya adı ve sabit içerik taşır;
tek koşuluk "geçti/kaldı" sonucu rastgele oynaklığı gizler.

Konuşma corpus'u ([ADR 0045](0045-evaluation-corpora.md)) kimlik özetinden türetilen kalıcı
konuşmacı ayrımı ve sızıntı denetimi ile doğru örneği kurmuştur; metin bench'inde bu karşılık
yoktu.

## Karar

### 1. Üç küme ve aile bazlı kalıcı ayrım

Metin bench senaryoları üç ayrık kümeye ayrılır (`bench/eval_sets.py`):

- **`dev`**: İstem ve kural ayarında serbestçe incelenebilir. Mevcut `bench/senaryolar.yaml`
  (60 senaryo) ve `bench/model_testi.yaml` (23 senaryo) olduğu gibi `dev` kümesinde kalır;
  mevcut senaryolar `heldout`'a taşınmaz (onlara zaten ayarlanmış istemi ödüllendirmemek için).
- **`heldout`**: Sıfırdan ayrı bir dosyada (`bench/senaryolar_heldout.yaml`) yazılır. Yalnız
  sürüm öncesi koşulur; başarısızlıklarına bakılarak istem veya kurallar değiştirilmez, sürüm
  raporunda yalnız toplu oran (ve güven aralığı) yayımlanır (`redact_heldout=True` / `--surum`
  kipi bireysel heldout senaryo ayrıntılarını gizler).
- **`taze`**: Her ay yeni yazılan senaryolar için ayrı kümedir (`--taze`); bir sürüm döngüsü
  sonra `heldout`'a aktarılır.

Ayrım birimi tekil varyant değil **senaryo ailesidir** (`family`). Yeni etiketlenmemiş aileler
için ayrım, [ADR 0045](0045-evaluation-corpora.md) desenindeki gibi süreçten bağımsız SHA-256
özetinden türetilir (`persistent_split(family_id)` — Python `hash()` kullanılmaz). Bir ailenin
tüm varyantları aynı kümede yer alır; `validate_family_splits` yükleme ve koşu başında herhangi
bir ailenin birden çok kümeye sızmasını veya kimlik çakışmasını hata vererek reddeder.

### 2. Deterministik tohumlu varyant üretimi

Aile şablonları (`ScenarioFamily`, `bench/eval_sets.py`) tek bir görev ailesinden 3–5 varyant
üretir:

- **İfade varyantları:** `resmi`, `gundelik`, `yazim_hatali`, `stt` (küçük harf, noktalama
  işaretsiz, sayılar Türkçe yazıyla — `to_stt_style` / `turkish_number_words`), `ingilizce`.
- **Parametreli veri:** Dosya adları, içerikler, sayılar, tarihler ve türetilmiş değerler
  (toplam, benzer ad, yazı biçimi, birleşik yol) her `(tohum, aile, varyant)` üçlüsünün SHA-256
  özetinden türetilen sabit tohumla üretilir; `setup`, `expected`, `approvals` ve `responses`
  aynı somut parametrelerden kurulur.
- **Dikkat dağıtıcılar:** Benzer adlı dosyalar (`distractor_files`, beklenen durumda değişmeden
  korunduğu doğrulanır) ve alakasız ama ilgili görünen web sonuçları (`distractor_web_results`,
  tohumla deterministik karıştırılır).

Faz 1 mekanizmasını kanıtlamak için `bench/senaryolar_heldout.yaml` 10 sıfırdan yazılmış aile ×
3 varyant (30 senaryo) ile başlatılır; hiçbir senaryo `dev`'den taşınmaz.

### 3. Tekrarlı ölçüm, güven aralığı ve dev–heldout farkı

`bench/eval_stats.py` ve `bench/run.py`:

- Her senaryo `N` kez (`--tekrar`, karar eşiği `MIN_DECISION_REPEATS = 5`) koşulabilir. Tek
  koşuluk "geçti/kaldı" karar için kullanılmaz: `repeats < 5` iken rapor `decision_ready: false`
  ve açık bir `repeat_warning` alanı üretir.
- Başarı oranları senaryo, kategori, küme ve genel düzeyde **%95 Wilson skor güven aralığı**
  (`ci95`) ile raporlanır (uç değerlerde 0/N veya N/N iken Wald'ın sıfır genişlik yanılgısını
  vermez, her zaman `[0, 1]` içinde kalır).
- Rapor her kümeyi (`dev`, `heldout`, `taze`) `by_split` ve `split_rows` içinde kendi satırında
  gösterir; hem `dev` hem `heldout` ölçüldüğünde `dev-heldout` farkını ayrı satırda ve
  Newcombe–Wilson %95 güven aralığıyla raporlar (`dev_heldout_gap`). Alt sınır sıfırın üstündeyse
  `overfit_signal: true` işaretlenir. `format_split_report` bu satırları okunabilir tablo olarak
  üretir.

## Sınırlar (Faz 1 kapsam dışı)

- `heldout` kümesinin ≈80 aileye büyütülmesi, aylık `taze` senaryo akışı, bilgisayar bench
  yerleşim rastgeleleştirmesi (#121 madde 3), yeni konu genişletmesi (madde 4), denetim
  günlüğünden aday senaryo üretimi (madde 5) ve `artemis-4b` eğitim verisi sızıntı kontrolü
  (madde 7) sonraki fazlardadır.
- Bu aşama `artemis/` üretim çekirdeğine veya `bench/model_testi.yaml` kataloğuna dokunmaz;
  mevcut `python -m bench.run --sahte` davranışı `dev` kümesiyle geriye dönük uyumlu kalır.
