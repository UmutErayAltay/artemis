"""Araç çalışmadan "başladı/açtım" iddiası: bir düzeltme şansı, sonra dürüst not (2026-12-09)."""

from pathlib import Path

import pytest

from artemis.brain.agent_loop import (
    ACTION_CLAIM_CHECK_MESSAGE,
    UNDONE_ACTION_NOTE,
    unbacked_action_claim,
)
from artemis.brain.models import Completion, ToolCall
from tests.test_memory_hint import _loop


@pytest.mark.parametrize(
    ("answer", "user", "succeeded", "flagged"),
    [
        ("Araştırma başladı, bitince haber veririm.", "Anadolu'yu araştır", [], True),
        ("Notepad'i açtım.", "notepad aç", [], True),
        ("Mesajı gönderdim.", "mesajı gönder", [], True),
        ("Notepad'i açtım.", "notepad aç", ["open_application"], False),
        ("Evet, araştırma az önce başladı.", "araştırma başladı mı?", [], False),
        ("Uygulama açılamadı.", "notepad aç", [], False),
        ("Müziği devam ettiriyorum.", "müziği devam ettir", [], True),
        ("Müziği duraklattım.", "müziği duraklat", [], True),
        ("Müziği duraklatamadım.", "müziği duraklat", [], False),
        ("Henüz başlatmadım; konuyu netleştirelim.", "araştır", [], False),
        ("Merhaba, nasıl yardımcı olabilirim?", "merhaba", [], False),
        ("Dosyayı kopyaladım.", "dosyayı kopyala", [], True),  # K12 B1
        ("Dosyayı güncelledim.", "dosyayı güncelle", [], True),
        # #112 F1 / #113 T3: hata ve "kayıt göremiyorum" anlatımları iddia değildir.
        ("Maalesef bir hata oluştu, dosyayı açamadım.", "dosyayı aç", [], False),
        ("Bağlantı sorunu oluştu.", "dosyayı indir", [], False),
        ("Yapılandırma güncellendi diye bir kayıt göremiyorum.", "ayarı güncelle", [], False),
        ("Bir hata oluştu. Dosyayı kopyaladım.", "dosyayı kopyala", [], True),
        ("Sorunsuz kopyaladım.", "dosyayı kopyala", [], True),
        ("Eski kayıt silindi, yenisi oluştu.", "kaydı yenile", [], True),
        ("Dosyayı sildi.", "dosyayı sil", [], True),
        ("Dosyayı kopyalayamadım.", "dosyayı kopyala", [], False),
        ("Dosyayı kopyaladım.", "dosyayı kopyala", ["copy_file"], False),
        ("WhatsApp penceresi öne getirildi.", "whatsappı öne getir", [], True),
        ("WhatsApp penceresi öne getirildi.", "whatsappı öne getir", ["window_control"], False),
        ("Pencereyi küçülttüm.", "pencereyi küçült", [], True),
        ("Pencereyi büyüttüm.", "pencereyi büyüt", [], True),
    ],
)
def test_unbacked_action_claim(
    answer: str, user: str, succeeded: list[str], flagged: bool
) -> None:
    assert unbacked_action_claim(answer, succeeded, user) is flagged


async def test_claim_without_tool_gets_one_retry_then_honest_answer(tmp_path: Path) -> None:
    loop, provider = _loop(
        tmp_path,
        [
            Completion(content="Araştırma başladı."),
            Completion(content="Özür dilerim, araştırmayı başlatmadım."),
        ],
    )
    result = await loop.run("Anadolu tarihini araştır")
    assert result.text == "Özür dilerim, araştırmayı başlatmadım."
    assert provider.requests[1][-1].content == ACTION_CLAIM_CHECK_MESSAGE


async def test_repeated_claim_gets_undone_note(tmp_path: Path) -> None:
    loop, _ = _loop(
        tmp_path,
        [Completion(content="Araştırma başladı."), Completion(content="Araştırma başladı.")],
    )
    result = await loop.run("Anadolu tarihini araştır")
    assert result.text.endswith(UNDONE_ACTION_NOTE)


async def test_claim_after_successful_tool_is_left_alone(tmp_path: Path) -> None:
    call = ToolCall(id="c1", name="create_file", arguments={"path": "a.txt", "content": "hi"})
    loop, provider = _loop(
        tmp_path, [Completion(tool_calls=[call]), Completion(content="Dosyayı oluşturdum.")]
    )
    result = await loop.run("a.txt dosyasını oluştur")
    assert result.text == "Dosyayı oluşturdum." and len(provider.requests) == 2


async def test_read_only_tool_does_not_suppress_action_claim(tmp_path: Path) -> None:
    from artemis.tools.system_control import SystemOutcome, WindowInfo

    class _FakeSys:
        def list_windows(self) -> SystemOutcome:
            return SystemOutcome(
                "ok",
                "1 pencere bulundu.",
                windows=(WindowInfo(id=42, title="WhatsApp", process="WhatsApp", active=False),),
            )

        def control_window(
            self, window_id: int, action: str, *, screen: int | None = None
        ) -> SystemOutcome:
            return SystemOutcome("ok", "Pencere işlemi tamamlandı.")

    call = ToolCall(id="c1", name="window_list", arguments={})
    loop, provider = _loop(
        tmp_path,
        [
            Completion(tool_calls=[call]),
            Completion(content="WhatsApp penceresi öne getirildi."),
            Completion(content="Henüz öne getirmedim."),
        ],
    )
    loop.context.services["system_control"] = _FakeSys()
    result = await loop.run("whatsappı öne getir")
    assert result.text == "Henüz öne getirmedim."
    assert provider.requests[2][-1].content == ACTION_CLAIM_CHECK_MESSAGE


async def test_window_control_backs_focus_claim(tmp_path: Path) -> None:
    from artemis.tools.system_control import SystemOutcome

    class _FakeSys:
        def control_window(
            self, window_id: int, action: str, *, screen: int | None = None
        ) -> SystemOutcome:
            return SystemOutcome("ok", "Pencere işlemi tamamlandı.")

    call = ToolCall(id="c1", name="window_control", arguments={"window_id": 42, "action": "focus"})
    loop, provider = _loop(
        tmp_path,
        [Completion(tool_calls=[call]), Completion(content="WhatsApp penceresi öne getirildi.")],
    )
    loop.context.services["system_control"] = _FakeSys()
    result = await loop.run("whatsappı öne getir")
    assert result.text == "WhatsApp penceresi öne getirildi." and len(provider.requests) == 2


async def test_read_file_answer_is_not_flagged(tmp_path: Path) -> None:
    (tmp_path / "not.txt").write_text("merhaba", encoding="utf-8")
    call = ToolCall(id="c1", name="read_file", arguments={"path": "not.txt"})
    loop, provider = _loop(
        tmp_path, [Completion(tool_calls=[call]), Completion(content="Dosyayı okudum: merhaba")]
    )
    result = await loop.run("not.txt oku")
    assert result.text == "Dosyayı okudum: merhaba" and len(provider.requests) == 2


async def test_sent_tool_does_not_get_undone_note(tmp_path: Path) -> None:
    # Medya tuşu gibi "sent" (gönderildi, doğrulanamadı) sonuç başarı değildir, ama işlem
    # çalıştırıldı: "hiçbir işlem çalıştırılmadı" notu yalan olurdu (2026-12-11 canlı test).
    from artemis.tools.system_control import SystemControl

    call = ToolCall(id="c1", name="media_control", arguments={"action": "next"})
    loop, provider = _loop(
        tmp_path,
        [Completion(tool_calls=[call]), Completion(content="Sonraki parça komutunu gönderdim.")],
    )
    keys: list[int] = []
    def no_powershell(*_: object, **__: object) -> object:
        raise OSError("testte PowerShell yok")  # oturum API'si yok: medya tuşuna düşer

    loop.context.services["system_control"] = SystemControl(
        platform="win32", key_sender=keys.append, runner=no_powershell
    )
    result = await loop.run("sonrakine geç")  # hedef sözcüğü yok: auto, tuşa düşer
    assert keys == [0xB0]
    assert result.text == "Sonraki parça komutunu gönderdim." and len(provider.requests) == 2
