"""Bilgisayar kipinde konuşmacı tanıma (ses izi, ADR 0107).

Bilgisayar kipinde ("bilgisayar kipi") Artemis uyandırma sözcüğü olmadan konuşmaya
tepki verir; televizyon veya odadaki başka bir kişinin sesi istenmeden komut
tetikleyebilir. Bu modül kullanıcının sesini zamanla öğrenir ve yalnızca bilgisayar
kipinde başka sesleri yok sayar.

Güvenlik sınırı: ses izi hiçbir zaman yetki vermez; hiçbir onay, izin veya
``needs_yes`` atlaması buna bağlanamaz. Yalnızca bir komutu düşürebilir.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import logging
import math
import os
import tempfile
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from artemis.memory.protect import Protector, UnreadableMemory, protector_for

logger = logging.getLogger(__name__)

MODEL_REPO = "csukuangfj/speaker-embedding-models"
MODEL_REVISION = "7829dca2f727a909e19d85983779c16db91a8f98"
MODEL_FILE = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
MODEL_SIZE = 29596979
MODEL_SHA256 = "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"

SAMPLE_RATE = 16000
MIN_SECONDS = 1.0
MIN_SAMPLES = int(SAMPLE_RATE * MIN_SECONDS)

PRINT_FILENAME = "ses-izi.json"
READY_SAMPLES = 10
MAX_SAMPLES = 20
DEFAULT_THRESHOLD = 0.4
_FORMAT_VERSION = 1


def speaker_print_path(state_dir: Path) -> Path:
    """Ses izinin saklandığı dosya yolunu döndürür."""
    return state_dir / PRINT_FILENAME


def verify_speaker_model(
    path: Path,
    *,
    expected_sha256: str = MODEL_SHA256,
    expected_size: int | None = MODEL_SIZE,
) -> None:
    """Model dosyasının sha256 özetini ve boyutunu yüklemeden önce doğrular."""
    hasher = hashlib.sha256()
    total = 0
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(65536):
                total += len(chunk)
                hasher.update(chunk)
    except OSError as error:
        raise RuntimeError(f"Konuşmacı modeli okunamadı: {path}") from error
    actual = hasher.hexdigest()
    if actual != expected_sha256:
        raise RuntimeError(
            "Konuşmacı modeli sha256 doğrulamasından geçmedi "
            f"(beklenen {expected_sha256[:12]}…, bulunan {actual[:12]}…)."
        )
    if expected_size is not None and total != expected_size:
        raise RuntimeError(
            "Konuşmacı modeli boyutu beklenenle eşleşmiyor "
            f"(beklenen {expected_size}, bulunan {total})."
        )


def _normalize(values: Iterable[Any]) -> tuple[float, ...] | None:
    """Sonlu sayı dizisini birim vektöre çevirir; geçersiz veya sıfır vektörde None döner."""
    nums: list[float] = []
    for item in values:
        if isinstance(item, bool):
            return None
        try:
            val = float(item)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(val):
            return None
        nums.append(val)
    if not nums:
        return None
    norm = math.sqrt(sum(val * val for val in nums))
    if norm <= 0.0 or not math.isfinite(norm):
        return None
    return tuple(val / norm for val in nums)


def _dot(first: tuple[float, ...], second: tuple[float, ...]) -> float:
    raw = sum(a * b for a, b in zip(first, second, strict=True))
    return max(-1.0, min(1.0, raw))


def _unit_mean(vectors: Sequence[tuple[float, ...]]) -> tuple[float, ...] | None:
    if not vectors:
        return None
    totals = [0.0] * len(vectors[0])
    for vector in vectors:
        for index, value in enumerate(vector):
            totals[index] += value
    return _normalize(totals)


class SpeakerEmbedder:
    """sherpa-onnx SpeakerEmbeddingExtractor (CPU, tek iş parçacığı) sarmalayıcısı."""

    def __init__(
        self,
        model_repo: str = MODEL_REPO,
        model_revision: str = MODEL_REVISION,
        model_file: str = MODEL_FILE,
        *,
        expected_sha256: str = MODEL_SHA256,
        expected_size: int | None = MODEL_SIZE,
        num_threads: int = 1,
        modules: tuple[Any, Any, Any] | None = None,
    ) -> None:
        self.model_repo = model_repo
        self.model_revision = model_revision
        self.model_file = model_file
        self.expected_sha256 = expected_sha256
        self.expected_size = expected_size
        self.num_threads = num_threads
        self._modules = modules
        self._extractor: Any = None
        self._np: Any = None

    def prepare(self) -> None:
        """Engelleyici: paketleri içe aktarır, modeli doğrular ve çıkarıcıyı kurar."""
        try:
            if self._modules is not None:
                numpy, sherpa, download = self._modules
            else:
                numpy = importlib.import_module("numpy")
                sherpa = importlib.import_module("sherpa_onnx")
                download = importlib.import_module("huggingface_hub").hf_hub_download
        except ImportError as error:
            raise RuntimeError(
                "Konuşmacı tanıma için `pip install .[stream]` gerekli."
            ) from error
        model_path = Path(
            download(
                repo_id=self.model_repo,
                filename=self.model_file,
                revision=self.model_revision,
            )
        )
        verify_speaker_model(
            model_path,
            expected_sha256=self.expected_sha256,
            expected_size=self.expected_size,
        )
        config = sherpa.SpeakerEmbeddingExtractorConfig(
            model=str(model_path),
            num_threads=self.num_threads,
            debug=False,
            provider="cpu",
        )
        validate = getattr(config, "validate", None)
        if callable(validate) and not validate():
            raise RuntimeError("Konuşmacı modeli yapılandırması geçersiz.")
        self._extractor = sherpa.SpeakerEmbeddingExtractor(config)
        self._np = numpy

    def embed(self, pcm16: bytes) -> tuple[float, ...] | None:
        """16 kHz int16 PCM'den birim vektör üretir; MIN_SECONDS'tan kısaysa None döner."""
        if self._extractor is None or self._np is None:
            raise RuntimeError("SpeakerEmbedder.prepare() çağrılmadan embed() çağrılamaz.")
        sample_count = len(pcm16) // 2
        if sample_count < MIN_SAMPLES:
            return None
        samples = self._np.frombuffer(pcm16[: sample_count * 2], dtype=self._np.int16)
        waveform = samples.astype(self._np.float32) / 32768.0
        stream = self._extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, waveform)
        stream.input_finished()
        if not self._extractor.is_ready(stream):
            return None
        raw = self._extractor.compute(stream)
        return _normalize(raw)

    def close(self) -> None:
        self._extractor = None
        self._np = None


class SpeakerPrint:
    """En çok 20 birim vektör tutar; yalnız sayı saklar, ham ses veya metin yazmaz."""

    def __init__(
        self,
        path: Path,
        *,
        threshold: float = DEFAULT_THRESHOLD,
        protector: Protector | None = None,
    ) -> None:
        if not 0.0 < threshold < 1.0:
            raise ValueError("Eşik (threshold) 0 ile 1 arasında olmalıdır.")
        self.path = path
        self.threshold = threshold
        # Windows'ta kullanıcı hesabına bağlı DPAPI; diğer platformlarda PlainProtector.
        self._protector: Protector = protector if protector is not None else protector_for(True)
        self._lock = threading.Lock()
        self._vectors: list[tuple[float, ...]] = []
        self._ready = False
        self._corrupt = False
        self._error: str | None = None
        self._stored = False  # bellekteki iz diskte var; sonradan yoksa panelden sıfırlanmıştır
        self._epoch = 0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            envelope = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(envelope, dict) or envelope.get("version") != _FORMAT_VERSION:
                raise ValueError("Ses izi sürümü geçersiz.")
            protected = envelope.get("data")
            if not isinstance(protected, str):
                raise ValueError("Ses izi verisi metin değil.")
            plain = self._protector.unprotect(protected)
            payload = json.loads(plain)
            if not isinstance(payload, dict) or payload.get("version") != _FORMAT_VERSION:
                raise ValueError("Ses izi içeriği geçersiz.")
            ready = payload.get("ready")
            raw_vectors = payload.get("vectors")
            if not isinstance(ready, bool) or not isinstance(raw_vectors, list):
                raise ValueError("Ses izi alanları geçersiz.")
            if len(raw_vectors) > MAX_SAMPLES:
                raise ValueError("Ses izi örnek sayısı sınırı aşıyor.")
            loaded: list[tuple[float, ...]] = []
            dim: int | None = None
            for entry in raw_vectors:
                if not isinstance(entry, list):
                    raise ValueError("Vektör listesi bekleniyor.")
                unit = _normalize(entry)
                if unit is None:
                    raise ValueError("Geçersiz veya sıfır vektör.")
                if dim is None:
                    dim = len(unit)
                elif len(unit) != dim:
                    raise ValueError("Vektör boyutları uyuşmuyor.")
                loaded.append(unit)
            if ready and len(loaded) < READY_SAMPLES:
                raise ValueError("Hazır işareti örnek sayısıyla uyuşmuyor.")
        except (
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            UnreadableMemory,
            ValueError,
            TypeError,
        ) as error:
            # Bozuk/çözülemeyen dosya sessizce ezilmez; sıfırlanana kadar hazır olmaz.
            self._vectors = []
            self._ready = False
            self._corrupt = True
            self._error = "Ses izi dosyası okunamadı veya bu hesapla çözülemedi."
            logger.warning(
                "Ses izi dosyası okunamadı (%s); sıfırlanana kadar kullanılmayacak.",
                type(error).__name__,
            )
            return
        self._vectors = loaded
        self._ready = ready
        self._stored = True

    def _drop_if_erased_locked(self) -> None:
        """Dosya doğrunun kaynağıdır: ayar paneli silmişse bellekteki iz de bırakılır.

        Panel ayrı bir nesne kullanır ve sıfırlama ses açılırken de gelebilir; yalnız iletiye
        güvenmek eski izi geri yazardı."""
        if self._stored and not self.path.exists():
            self._forget_locked()

    def _forget_locked(self) -> None:
        self._vectors = []
        self._ready = self._corrupt = self._stored = False
        self._error = None
        self._epoch += 1

    @property
    def epoch(self) -> int:
        """Her sıfırlamada artar; sıfırlamadan önce söylenen söz sonrasına öğretilmez."""
        with self._lock:
            self._drop_if_erased_locked()
            return self._epoch

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "version": _FORMAT_VERSION,
                "ready": self._ready,
                "vectors": [list(vector) for vector in self._vectors],
            },
            separators=(",", ":"),
            allow_nan=False,
        )
        envelope = json.dumps(
            {"version": _FORMAT_VERSION, "data": self._protector.protect(payload)},
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        fd, tmp_name = tempfile.mkstemp(
            dir=self.path.parent, prefix=".ses-izi-", suffix=".tmp"
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(envelope)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
            self._stored = True
        finally:
            tmp_path.unlink(missing_ok=True)

    @property
    def count(self) -> int:
        with self._lock:
            return 0 if self._corrupt else len(self._vectors)

    @property
    def ready(self) -> bool:
        with self._lock:
            return self._ready and not self._corrupt

    @property
    def corrupt(self) -> bool:
        with self._lock:
            return self._corrupt

    @property
    def error(self) -> str | None:
        with self._lock:
            return self._error

    def similarity(self, vector: Iterable[float]) -> float | None:
        """Hazır ses iziyle kosinüs benzerliği; hazır değilse veya geçersizse None."""
        with self._lock:
            self._drop_if_erased_locked()
            if self._corrupt or not self._ready or not self._vectors:
                return None
            unit = _normalize(vector)
            if unit is None or len(unit) != len(self._vectors[0]):
                return None
            mean = _unit_mean(self._vectors)
            if mean is None:
                return None
            return _dot(unit, mean)

    def matches(self, vector: Iterable[float]) -> bool | None:
        """Eşik üstü ise True, altı ise False; hazır değilse veya belirsizse None."""
        score = self.similarity(vector)
        return None if score is None else score >= self.threshold

    def learn(self, vector: Iterable[float], epoch: int | None = None) -> bool:
        """Yeni birim vektörü ses izine işler; kabul edilip saklandıysa True döner."""
        with self._lock:
            self._drop_if_erased_locked()
            if self._corrupt or (epoch is not None and epoch != self._epoch):
                return False
            unit = _normalize(vector)
            if unit is None:
                return False
            if self._vectors and len(unit) != len(self._vectors[0]):
                return False
            if self._ready:
                mean = _unit_mean(self._vectors)
                if mean is None or _dot(unit, mean) < self.threshold:
                    return False
                if len(self._vectors) >= MAX_SAMPLES:
                    self._vectors.pop(0)
                self._vectors.append(unit)
                self._save_locked()
                return True
            self._vectors.append(unit)
            survived = True
            if len(self._vectors) >= READY_SAMPLES:
                kept: list[tuple[float, ...]] = []
                last_index = len(self._vectors) - 1
                survived = False
                for index, candidate in enumerate(self._vectors):
                    others = [
                        item for pos, item in enumerate(self._vectors) if pos != index
                    ]
                    mean_others = _unit_mean(others)
                    if (
                        mean_others is not None
                        and _dot(candidate, mean_others) >= self.threshold
                    ):
                        kept.append(candidate)
                        if index == last_index:
                            survived = True
                self._vectors = kept
                self._ready = len(self._vectors) >= READY_SAMPLES
            self._save_locked()
            return survived

    def reset(self) -> None:
        """Ses izini bellekten ve diskten temizler; bozuk durum da sıfırlanır."""
        with self._lock:
            self.path.unlink(missing_ok=True)  # silinemezse bellek de "silindi" demez
            self._forget_locked()


class SpeakerVerifier:
    """Gömme çıkarıcı ile kayıtlı ses izini birleştiren ses kanalı bileşeni."""

    def __init__(self, embedder: SpeakerEmbedder, speaker_print: SpeakerPrint) -> None:
        self.embedder = embedder
        self.print = speaker_print

    @property
    def ready(self) -> bool:
        return self.print.ready

    @property
    def count(self) -> int:
        return self.print.count

    def prepare(self) -> None:
        self.embedder.prepare()

    def check(self, pcm16: bytes) -> tuple[bool | None, float | None]:
        """(eşleşti_mi, benzerlik); hazır değilse veya ses kısaysa (None, None)."""
        if not self.print.ready:
            return None, None
        vector = self.embedder.embed(pcm16)
        if vector is None:
            return None, None
        score = self.print.similarity(vector)
        if score is None:
            return None, None
        return score >= self.print.threshold, score

    def learn(self, pcm16: bytes) -> bool:
        """Sesten gömme çıkarıp ses izine ekler; bozuksa veya kısaysa False."""
        if self.print.corrupt:
            return False
        epoch = self.print.epoch
        vector = self.embedder.embed(pcm16)
        if vector is None:
            return False
        return self.print.learn(vector, epoch)

    def reset(self) -> None:
        self.print.reset()

    def close(self) -> None:
        self.embedder.close()
