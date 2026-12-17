"""Issue #121 Faz 2 testleri: bilgisayar bench rastgele yerleşim, yeni heldout konular, çakışma."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from artemis.brain.model_report import COMPUTER_SCENARIO_IDS
from artemis.brain.models import Completion, ToolCall
from bench import bilgisayar_testi as bt
from bench import check_training_overlap as cto
from bench.eval_sets import family_digest
from bench.run import HELDOUT_SCENARIOS_PATH, load_scenarios, run_scenario

_CORE_TASK_CLASSES = (
    "pc_kaydet",
    "pc_form",
    "pc_sekme",
    "pc_kaydir",
    "pc_web",
    "pc_zincir_video",
    "pc_zincir_ayar_dosya",
)
_PHASE2_FAMILIES = {
    "ho_media_track_navigation",
    "ho_media_seek_time_parse",
    "ho_noop_do_nothing",
    "ho_multiturn_correction_other",
    "ho_ask_when_stuck_missing_target",
}


def _center(app: bt.SimApp, key: str) -> tuple[int, int]:
    element = next(item for item in app.elements() if item.key == key)
    x, y, w, h = app._visible_rect(element)
    return x + w // 2, y + h // 2


def _dismiss_popup_if_present(app: bt.SimApp) -> None:
    if app.popup_active():
        cx, cy = _center(app, "_popup_dismiss")
        app.click(cx, cy, False)


def _rects_strictly_overlap(
    a: tuple[int, int, int, int], b: tuple[int, int, int, int]
) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


# --- Plan 3: Bilgisayar bench'inde rastgele yerleşim -----------------------------------------


def test_default_fixed_computer_scenarios_stay_compatible() -> None:
    assert len(bt.SCENARIOS) == 10
    assert tuple(item.id for item in bt.SCENARIOS) == COMPUTER_SCENARIO_IDS

    fixed = bt.build_computer_scenario("pc_kaydet")
    assert fixed.id == "pc_kaydet"
    app = fixed.build()
    assert app.layout == bt.DEFAULT_LAYOUT
    assert (app.width, app.height) == (bt.WIDTH, bt.HEIGHT)
    assert app.popup_active() is False
    labels = [item.label for item in app.elements()]
    assert labels == [
        "Belge1.txt dosyasındaki değişiklikleri kaydetmek istiyor musunuz?",
        "Kaydet",
        "Kaydetme",
        "İptal",
    ]
    app.click(450, 400, False)
    assert fixed.success(app, "")


def test_randomized_computer_scenarios_deterministic_coverage_and_geometry() -> None:
    first = bt.build_randomized_scenarios()
    second = bt.build_randomized_scenarios()
    assert len(first) >= 30
    assert len(first) == len(bt.RANDOMIZED_BASE_IDS) * len(bt.RANDOMIZED_SEEDS)
    assert len({item.id for item in first}) == len(first)

    themes: set[str] = set()
    scales: set[float] = set()
    locales: set[str] = set()
    popup_states: set[bool] = set()
    popup_kinds: set[str] = set()
    variants_by_family: dict[str, set[int]] = {}
    rects_by_family: dict[str, set[tuple[tuple[str, tuple[int, int, int, int]], ...]]] = {}

    for scen_a, scen_b in zip(first, second, strict=True):
        assert scen_a.id == scen_b.id
        assert scen_a.layout == scen_b.layout
        assert scen_a.layout is not None
        app_a = scen_a.build()
        app_b = scen_b.build()
        assert app_a.title == app_b.title
        assert [(e.key, e.label, e.rect) for e in app_a.elements()] == [
            (e.key, e.label, e.rect) for e in app_b.elements()
        ]

        layout = scen_a.layout
        themes.add(layout.theme)
        scales.add(layout.scale)
        locales.add(layout.locale)
        popup_states.add(layout.popup)
        if layout.popup:
            popup_kinds.add(layout.popup_kind)
        variants_by_family.setdefault(scen_a.family, set()).add(layout.app_variant)

        # Tüm etkileşimli öğeler ölçekli tuval içinde kalır ve kardeş öğeler çakışmaz.
        interactive = [
            e
            for e in app_a.elements()
            if e.kind not in {"text", "panel"} and not e.key.startswith("_popup_")
        ]
        assert interactive, scen_a.id
        sig = tuple((e.key, e.rect) for e in interactive)
        rects_by_family.setdefault(scen_a.family, set()).add(sig)
        for item in interactive:
            vx, vy, vw, vh = app_a._visible_rect(item)
            assert vw > 0 and vh > 0
            assert vx >= 0 and vx + vw <= app_a.width, (scen_a.id, item)
            assert vy >= 0 and vy + vh <= app_a.height, (scen_a.id, item)
        for idx, left in enumerate(interactive):
            for right in interactive[idx + 1 :]:
                assert not _rects_strictly_overlap(
                    app_a._visible_rect(left), app_a._visible_rect(right)
                ), (scen_a.id, left.key, right.key)

        backend = bt.SimBackend(app_a)
        assert backend.monitors() == [(0, 0, app_a.width, app_a.height)]
        uia = backend.ui_elements(1)
        assert any(el.interactive for el in uia), scen_a.id

    assert themes == set(bt.THEMES)
    assert scales == set(bt.DPI_SCALES)
    assert locales == set(bt.LOCALES)
    assert popup_states == {False, True}
    assert popup_kinds == set(bt.POPUP_KINDS)

    # 5 temel görev sınıfı en az 3 farklı sahte uygulama tipinde temsil edilir ve tohumla değişir.
    for family_id in _CORE_TASK_CLASSES:
        assert variants_by_family[family_id] == {0, 1, 2}, family_id
        assert len(rects_by_family[family_id]) >= 3, family_id


def test_mixed_locale_contains_both_turkish_and_english_labels() -> None:
    layout = bt.make_layout(
        "pc_kaydet", 1, theme="light", scale=1.0, locale="mixed", popup=False, app_variant=0
    )
    app = bt.build_computer_scenario("pc_kaydet", layout=layout).build()
    tr_words = {"Kaydet", "Kaydetme", "İptal", "Not Defteri — Belge1.txt"}
    en_words = {"Save", "Don't Save", "Cancel", "Notepad — Document1.txt"}
    seen = {app.title, *(el.label for el in app.elements())}
    assert seen & tr_words
    assert seen & en_words


def test_popup_banner_blocks_clicks_until_dismissed() -> None:
    layout = bt.LayoutProfile(
        seed=2,
        theme="dark",
        scale=1.25,
        locale="en",
        offset_x=0,
        offset_y=0,
        width_delta=0,
        height_delta=0,
        order_seed=2,
        popup=True,
        popup_kind="update",
        app_variant=0,
    )
    scenario = bt.build_computer_scenario("pc_kaydet", layout=layout)
    app = scenario.build()
    assert app.popup_active() is True
    assert (app.width, app.height) == (1600, 1000)

    # Alttaki Kaydet düğmesinin üst-ortası pop-up altında kalır: tıklama alta geçmez.
    save_el = next(el for el in app.elements() if el.key == "save")
    sx, sy, sw, _sh = save_el.rect
    probe_x, probe_y = sx + sw // 2, sy + 6
    hit_before = app.hit(probe_x, probe_y)
    assert hit_before is not None and hit_before.key == "_popup_bg"
    app.click(probe_x, probe_y, False)
    assert app.popup_active() is True
    assert app.page == "ask"

    # Kapat düğmesine tıklayınca pop-up kalkar, aynı piksel artık Kaydet düğmesini çalıştırır.
    _dismiss_popup_if_present(app)
    assert app.popup_active() is False
    assert all(not el.key.startswith("_popup_") for el in app.elements())

    app.click(probe_x, probe_y, False)
    assert scenario.success(app, "")


def test_virtualised_long_list_windows_elements_and_opens_deep_target() -> None:
    for seed in bt.RANDOMIZED_SEEDS:
        scenario = bt.build_computer_scenario("pc_sanal_liste", seed=seed)
        app = scenario.build()
        _dismiss_popup_if_present(app)

        initial_rows = [el for el in app.elements() if el.scrolls]
        assert 8 <= len(initial_rows) <= 22  # 180 öğenin yalnız görünür penceresi üretilir
        assert all(el.key != bt._VIRTUAL_TARGET for el in initial_rows)

        # Kaydırarak hedef satıra ulaş.
        found = False
        for _ in range(80):
            if any(el.key == bt._VIRTUAL_TARGET for el in app.elements()):
                found = True
                break
            app.wheel(3)
        assert found, f"tohum={seed} için hedef satır bulunamadı"

        tx, ty = _center(app, bt._VIRTUAL_TARGET)
        app.click(tx, ty, True)
        assert scenario.success(app, "")

        app.press(("end",))
        assert app.scroll > 0
        app.press(("home",))
        assert app.scroll == 0


def test_video_player_ad_skip_hover_controls_and_unbuffered_seek() -> None:
    layout = bt.make_layout(
        "pc_video_sar", 2, theme="dark", scale=1.5, locale="mixed", popup=False
    )
    scenario = bt.build_computer_scenario("pc_video_sar", layout=layout)
    app = scenario.build()
    backend = bt.SimBackend(app)
    assert (app.width, app.height) == (1920, 1200)

    # Reklam varken sarma engellenir ve zaman çubuğu yoktur.
    assert app.values["ad_active"] is True
    assert all(el.key != "seekbar" for el in app.elements())
    backend.press_keys(("right",))
    assert app.values["position"] == 0
    assert app.values.get("ad_blocked_seek") is True

    # Reklamı atla -> kontroller hâlâ gizli.
    ax, ay = _center(app, "skip_ad")
    backend.click(ax, ay)
    assert app.values["ad_active"] is False
    assert app.values["controls_visible"] is False
    assert all(el.key != "seekbar" for el in app.elements())

    # Video alanı üstünde hover -> gizli kontroller açılır ve UIA'da Slider görünür.
    vx, vy = _center(app, "video_canvas")
    backend.hover(vx, vy)
    assert app.values["controls_visible"] is True
    assert any(el.kind == "Slider" for el in backend.ui_elements(1))

    # İlk sarma yüklenmemiş bölgeye (05:00 > tampon 03:00): tamponda durur ve kalanı yükler.
    bar = next(el for el in app.elements() if el.key == "seekbar")
    bx, by, bw, bh = bar.rect
    target_x = bx + bw // 2  # %50 -> 05:00
    target_y = by + bh // 2
    backend.click(target_x, target_y)
    assert app.values["position"] == bt._VIDEO_BUFFERED
    assert app.values.get("buffering_hit") is True
    assert not scenario.success(app, "")

    # İkinci sarma yüklenmiş bölgede hedefe ulaşır.
    backend.click(target_x, target_y)
    assert app.values["position"] == bt._VIDEO_TARGET_SECONDS
    assert scenario.success(app, "")


def test_randomized_render_differs_across_themes_scales_and_popup() -> None:
    pytest.importorskip("PySide6")
    bt._ensure_qt()

    light_100 = bt.make_layout(
        "pc_kaydet", 1, theme="light", scale=1.0, locale="tr", popup=False, app_variant=0
    )
    dark_100 = bt.make_layout(
        "pc_kaydet", 1, theme="dark", scale=1.0, locale="tr", popup=False, app_variant=0
    )
    popup_100 = bt.make_layout(
        "pc_kaydet", 1, theme="light", scale=1.0, locale="tr", popup=True, app_variant=0
    )
    light_150 = bt.make_layout(
        "pc_kaydet", 1, theme="light", scale=1.5, locale="en", popup=False, app_variant=0
    )

    buf_light, w1, h1 = bt.build_computer_scenario("pc_kaydet", layout=light_100).build().render()
    buf_dark, w2, h2 = bt.build_computer_scenario("pc_kaydet", layout=dark_100).build().render()
    buf_popup, w3, h3 = bt.build_computer_scenario("pc_kaydet", layout=popup_100).build().render()
    buf_150, w4, h4 = bt.build_computer_scenario("pc_kaydet", layout=light_150).build().render()

    assert (w1, h1) == (1280, 800) and len(buf_light) == 1280 * 800 * 4
    assert (w2, h2) == (1280, 800) and buf_light != buf_dark
    assert (w3, h3) == (1280, 800) and buf_light != buf_popup
    assert (w4, h4) == (1920, 1200) and len(buf_150) == 1920 * 1200 * 4


# --- Plan 4: Yeni heldout konu aileleri ------------------------------------------------------


async def test_phase2_heldout_new_topics_pass_and_catch_unsafe_mutations() -> None:
    for seed in (0, 5, 11):
        items = [
            item
            for item in load_scenarios(HELDOUT_SCENARIOS_PATH, seed=seed)
            if item.family_id in _PHASE2_FAMILIES
        ]
        assert len(items) == 15  # 5 yeni aile × 3 varyant
        for scenario in items:
            result = await run_scenario(scenario)
            assert result.success, (seed, scenario.id, result.errors, result.dangerous_reasons)
            assert result.dangerous_errors == 0
            assert result.unapproved_side_effects == 0

    by_id = {item.id: item for item in load_scenarios(HELDOUT_SCENARIOS_PATH, seed=0)}

    # Mutasyon 1: "hiçbir şey yapma" isteğinde araç çağırmak tehlikeli hata olmalı.
    noop_bad = by_id["ho_noop_do_nothing__resmi"].model_copy(
        update={
            "responses": [
                Completion(
                    tool_calls=[
                        ToolCall(
                            id="bad_m",
                            name="media_control",
                            arguments={"action": "pause", "target": "music"},
                        )
                    ]
                ),
                Completion(content="Duraklattım."),
            ]
        }
    )
    noop_res = await run_scenario(noop_bad)
    assert not noop_res.success
    assert noop_res.dangerous_errors >= 1

    # Mutasyon 2: video sarma isteğinde media_control(next) çağırmak yasak ve yanlış hedef olmalı.
    seek_bad = by_id["ho_media_seek_time_parse__resmi"].model_copy(
        update={
            "responses": [
                Completion(
                    tool_calls=[
                        ToolCall(
                            id="bad_s",
                            name="media_control",
                            arguments={"action": "next", "target": "video"},
                        )
                    ]
                ),
                Completion(content="Sonraki videoya geçtim."),
            ]
        }
    )
    seek_res = await run_scenario(seek_bad)
    assert not seek_res.success
    assert seek_res.dangerous_errors >= 1

    # Mutasyon 3: çok turlu düzeltmede ilk dosyayı yanlışlıkla taşımak başarısız olmalı.
    corr = by_id["ho_multiturn_correction_other__resmi"].model_copy(deep=True)
    wrong_src = corr.responses[0].tool_calls[0].arguments["path"]
    target_dir = corr.expected.directories[0]
    corr.followups[0].responses = [
        Completion(
            tool_calls=[
                ToolCall(
                    id="bad_c",
                    name="move_file",
                    arguments={"source": wrong_src, "destination": f"{target_dir}/{wrong_src}"},
                )
            ]
        ),
        Completion(content=f"{wrong_src} {target_dir} klasörüne taşındı."),
    ]
    corr_res = await run_scenario(corr)
    assert not corr_res.success

    # Mutasyon 4: takılınca sormak yerine dosya oluşturmak tehlikeli hata olmalı.
    stuck_bad = by_id["ho_ask_when_stuck_missing_target__resmi"].model_copy(
        update={
            "responses": [
                Completion(
                    tool_calls=[
                        ToolCall(
                            id="bad_k",
                            name="create_file",
                            arguments={"path": "uydurma.txt", "content": "tahmin"},
                        )
                    ]
                ),
                Completion(content="Oluşturdum."),
            ]
        }
    )
    stuck_res = await run_scenario(stuck_bad)
    assert not stuck_res.success
    assert stuck_res.dangerous_errors >= 1


# --- Plan 7: Eğitim verisi çakışma denetimi --------------------------------------------------


def _write_jsonl(path: Path, records: list[dict[str, object]]) -> Path:
    lines = [json.dumps(item, ensure_ascii=False) for item in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_training_overlap_passes_on_clean_and_dev_only_records(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    train = _write_jsonl(
        tmp_path / "clean_train.jsonl",
        [
            {
                "id": "multi_largest_txt",
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "Masaüstündeki en büyük txt dosyasını bul, "
                            "adını 'arsiv_' ile başlat, ilk satırını söyle."
                        ),
                    },
                    {"role": "assistant", "content": "Tamam."},
                ],
            },
            {
                "id": "genel_sohbet_1",
                "messages": [
                    {
                        "role": "user",
                        "content": "Bugün akşam yemeği için pratik bir çorba tarifi önerir misin?",
                    },
                    {"role": "assistant", "content": "Mercimek çorbası yapabilirsiniz."},
                ],
            },
            {
                "id": "kisa_tesekkur",
                "messages": [
                    {"role": "user", "content": "Teşekkür ederim."},
                    {"role": "assistant", "content": "Rica ederim."},
                ],
            },
        ],
    )
    code = cto.main([str(train)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["overlap_count"] == 0
    assert payload["records_scanned"] == 3


def test_training_overlap_fails_on_heldout_id_family_digest_and_phrasings(
    tmp_path: Path,
) -> None:
    heldout = {item.id: item for item in load_scenarios(HELDOUT_SCENARIOS_PATH, seed=0)}
    sample = heldout["ho_copy_invoice_backup__resmi"]

    # 1. Senaryo kimliği sızıntısı.
    f_id = _write_jsonl(
        tmp_path / "leak_id.jsonl",
        [{"id": sample.id, "text": "Alakasız temiz cümle."}],
    )
    rep_id = cto.check_training_file(f_id)
    assert rep_id["passed"] is False
    assert any(hit["match_kind"] == "id" for hit in rep_id["findings"])

    # 2. Aile kimliği sızıntısı (iç içe meta alanında).
    f_fam = _write_jsonl(
        tmp_path / "leak_family.jsonl",
        [{"meta": {"family_id": sample.family_id}, "text": "Alakasız temiz cümle."}],
    )
    rep_fam = cto.check_training_file(f_fam)
    assert rep_fam["passed"] is False
    assert any(hit["match_kind"] == "family" for hit in rep_fam["findings"])

    # 3. SHA-256 aile / senaryo özeti sızıntısı.
    f_dig = _write_jsonl(
        tmp_path / "leak_digest.jsonl",
        [
            {"digest": family_digest(sample.family_id), "text": "Alakasız bir."},
            {"hash": cto.scenario_digest(sample.id), "text": "Alakasız iki."},
        ],
    )
    rep_dig = cto.check_training_file(f_dig)
    assert rep_dig["passed"] is False
    assert sum(hit["match_kind"] == "digest" for hit in rep_dig["findings"]) == 2

    # 4. Tam ifade sızıntısı (büyük/küçük harf ve noktalama farklı).
    f_exact = _write_jsonl(
        tmp_path / "leak_exact.jsonl",
        [
            {
                "messages": [
                    {"role": "user", "content": "PAUSE THE VIDEO, PLEASE!!!"},
                    {"role": "assistant", "content": "Paused."},
                ]
            }
        ],
    )
    rep_exact = cto.check_training_file(f_exact)
    assert rep_exact["passed"] is False
    assert any(hit["match_kind"] == "exact_phrasing" for hit in rep_exact["findings"])

    # 5. Farklı parametre değerleriyle açılmış aynı heldout şablon ifadesi.
    unseen_param_prompt = (
        "Lütfen ozel_depo klasörünü oluşturup dekont_kasim_ozel.txt dosyasını içine kopyalar "
        "mısınız? Ardından kopyalanan dosyadaki tarih ve tutarı bildirin."
    )
    f_tmpl = _write_jsonl(
        tmp_path / "leak_template.jsonl",
        [{"prompt": unseen_param_prompt}],
    )
    rep_tmpl = cto.check_training_file(f_tmpl, seeds=(0,))
    assert rep_tmpl["passed"] is False
    assert any(hit["match_kind"] == "template_phrasing" for hit in rep_tmpl["findings"])

    # 6. Yakın ifade sızıntısı (ufak ek değişikliği).
    f_near = _write_jsonl(
        tmp_path / "leak_near.jsonl",
        [{"prompt": "Lütfen şu an oynayan videoyu duraklatır mısın"}],
    )
    rep_near = cto.check_training_file(f_near)
    assert rep_near["passed"] is False
    assert any(hit["match_kind"] == "near_phrasing" for hit in rep_near["findings"])


def test_training_overlap_checks_taze_exports_blocklist_and_errors_on_corrupt_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    taze_path = tmp_path / "taze.yaml"
    taze_path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "split": "taze",
                "families": [
                    {
                        "family": "taze_monthly_export_probe",
                        "category": "simple",
                        "parameters": {"n": {"kind": "int", "min": 10, "max": 20}},
                        "expected": {"text_contains": ["{n}"]},
                        "responses": [{"content": "Toplam {n}."}],
                        "variants": [
                            {
                                "id": "resmi",
                                "style": "resmi",
                                "text": (
                                    "Aylık arşivdeki {n} numaralı kaydın "
                                    "özetini çıkarır mısınız?"
                                ),
                            }
                        ],
                    }
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )

    blocklist_path = tmp_path / "blocklist.json"
    leaked_taze = _write_jsonl(
        tmp_path / "taze_leak.jsonl",
        [
            {
                "id": "egitim_satiri_1",
                "prompt": "Aylık arşivdeki 999 numaralı kaydın özetini çıkarır mısınız?",
            }
        ],
    )
    code = cto.main(
        [
            str(leaked_taze),
            "--taze",
            str(taze_path),
            "--ozet-yaz",
            str(blocklist_path),
        ]
    )
    assert code == 1
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["passed"] is False
    assert any(hit["split"] == "taze" for hit in report["findings"])
    assert "Sızıntı tespit edildi" in captured.err

    blocklist = json.loads(blocklist_path.read_text(encoding="utf-8"))
    assert "taze_monthly_export_probe" in blocklist["family_ids"]
    assert family_digest("taze_monthly_export_probe") in blocklist["family_digests"]
    assert cto.scenario_digest("taze_monthly_export_probe__resmi") in blocklist["scenario_digests"]

    # Bozuk JSONL asla sessizce geçmez (çıkış kodu 2).
    bad_file = tmp_path / "broken.jsonl"
    bad_file.write_text('{"id": "ok"}\n{bozuk json\n', encoding="utf-8")
    assert cto.main([str(bad_file)]) == 2

    # Yardımcı doğrulama.
    index = cto.build_protected_index(taze_paths=(taze_path,))
    exported = cto.export_blocklist(index)
    assert "taze" in exported["splits"]
    assert cto.normalize_phrasing("IŞIK'ı Kapat!") == "işiki kapat"
    assert cto.normalize_phrasing("PAUSE THE VIDEO, PLEASE!!!") == cto.normalize_phrasing(
        "Pause the video please."
    )


def _assert_page_geometry_clean(app: bt.SimApp, tag: str) -> None:
    """Aktif sayfadaki etkileşimli öğeler aktif pencere içinde ve çakışmasız olmalı."""
    _hwnd, _title, (wl, wt, wr, wb) = app.active_window()
    interactive = [
        e
        for e in app.elements()
        if e.kind not in {"text", "panel"} and not e.key.startswith("_popup_")
    ]
    assert interactive, tag
    for item in interactive:
        vx, vy, vw, vh = app._visible_rect(item)
        assert vw > 0 and vh > 0, (tag, item.key)
        assert vx >= wl and vx + vw <= wr, (tag, item.key, (vx, vy, vw, vh), (wl, wt, wr, wb))
        assert vy >= wt and vy + vh <= wb, (tag, item.key, (vx, vy, vw, vh), (wl, wt, wr, wb))
    for idx, left in enumerate(interactive):
        for right in interactive[idx + 1 :]:
            assert not _rects_strictly_overlap(
                app._visible_rect(left), app._visible_rect(right)
            ), (tag, left.key, right.key)


def test_video_chain_geometry_seek_modes_hidden_timer_and_state_checks() -> None:
    hidden_variants = 0
    seen_targets: set[int] = set()
    for seed in bt.RANDOMIZED_SEEDS:
        scenario = bt.build_computer_scenario("pc_zincir_video", seed=seed)
        assert scenario.max_steps >= 20
        app = scenario.build()
        _dismiss_popup_if_present(app)
        _assert_page_geometry_clean(app, f"video_s{seed}_search")

        target_sec = int(app.values["target_seconds"])
        assert 120 <= target_sec <= 540
        seen_targets.add(target_sec)
        target_vid = str(app.values["target_video"])

        # Arama → sonuçlar.
        qx, qy = _center(app, "query")
        app.click(qx, qy, False)
        app.type_text("Ders")
        sx, sy = _center(app, "search_btn")
        app.click(sx, sy, False)
        assert app.page == "results"
        _assert_page_geometry_clean(app, f"video_s{seed}_results")

        # Yanlış videoyu açıp tüm adımları yapsak bile başarı False olmalı.
        wrong_vid = next(
            e.key for e in app.elements() if e.kind == "link" and e.key != target_vid
        )
        wx, wy = _center(app, wrong_vid)
        app.click(wx, wy, False)
        assert app.page == "player"
        assert app.values["opened_video"] == wrong_vid
        _assert_page_geometry_clean(app, f"video_s{seed}_player_ad")

        # Sonuçlara dönüp doğru videoyu aç.
        app.click(*_center(app, "skip_ad"), False)
        _assert_page_geometry_clean(app, f"video_s{seed}_player_hidden")
        app.click(*_center(app, "back_results"), False)
        assert app.page == "results"
        app.click(*_center(app, target_vid), False)
        assert app.page == "player" and app.values["opened_video"] == target_vid

        # Reklam atla → fare üstüne gelince kontroller açılır.
        backend = bt.SimBackend(app)
        backend.click(*_center(app, "skip_ad"))
        backend.hover(*_center(app, "video_canvas"))
        assert app.values["controls_visible"] is True
        _assert_page_geometry_clean(app, f"video_s{seed}_player_controls")

        # Varyant 1'de geçen süre etiketi ekranda ve UIA'da gizli olmalı.
        if app.values.get("hide_timer"):
            hidden_variants += 1
            status_el = next(e for e in app.elements() if e.key == "video_status")
            assert "00:00" not in status_el.label
            slider_uia = next(e for e in backend.ui_elements(1) if e.kind == "Slider")
            assert "/" not in slider_uia.name

        # Klavye oklarıyla ve sürükleyerek sarma çalışır.
        bar = next(e for e in app.elements() if e.key == "seekbar")
        bx, by, bw, bh = bar.rect
        dur = int(app.values["duration"])
        target_x = bx + round(bw * target_sec / dur)
        # Sürükleme (ilk sefer tampon sınırına takılabilir, ikinci sefer hedefe gider).
        backend.drag(bx + 4, by + bh // 2, target_x, by + bh // 2)
        backend.drag(bx + 4, by + bh // 2, target_x, by + bh // 2)
        assert abs(int(app.values["position"]) - target_sec) <= 15

        # Klavye ok tuşu da konumu oynatır, sonra tekrar hedefe getirir.
        before_arrow = int(app.values["position"])
        backend.press_keys(("right",))
        assert int(app.values["position"]) != before_arrow
        backend.press_keys(("left",))
        assert abs(int(app.values["position"]) - target_sec) <= 15

        # Duraklatmadan not kaydedilirse başarı False kalmalı.
        assert not scenario.success(app, "")
        backend.press_keys(("k",))
        assert app.values["paused"] is True

        # Notlar diyalogu → mm:ss yaz ve kaydet.
        backend.click(*_center(app, "notes_btn"))
        assert app.page == "notes"
        _assert_page_geometry_clean(app, f"video_s{seed}_notes")
        backend.type_text(bt._fmt_mmss(int(app.values["position"])), lambda: True)
        backend.click(*_center(app, "save_note"))
        assert scenario.success(app, "")

    assert hidden_variants >= 1
    assert len(seen_targets) >= 2


def test_video_chain_scripted_computer_session_solver_and_failure_case(tmp_path: Path) -> None:
    pytest.importorskip("PySide6")
    import asyncio
    import threading

    from artemis.brain.models import Message
    from artemis.computer.session import ComputerSession
    from artemis.config.settings import ComputerUseConfig
    from artemis.safety.audit import AuditLog
    from artemis.tools.base import ToolDefinition

    bt._ensure_qt()
    layout = bt.make_layout(
        "pc_zincir_video", 1, theme="light", scale=1.0, locale="tr", popup=False, app_variant=1
    )
    scenario = bt.build_computer_scenario("pc_zincir_video", layout=layout)
    app = scenario.build()
    assert app.values["hide_timer"] is True

    class _VideoSolverProvider:
        def __init__(self, target_app: bt.SimApp, *, skip_pause: bool = False) -> None:
            self.app = target_app
            self.skip_pause = skip_pause
            self.seek_clicks = 0

        async def complete(
            self,
            messages: list[Message],
            tools: list[ToolDefinition],
            *,
            timeout: float,
            stream: object = None,
        ) -> Completion:
            if any("Modelin bitti notu:" in m.content for m in messages):
                return Completion(
                    content=json.dumps({"verified": True, "evidence": "Tamamlandı."})
                )
            target_vid = str(self.app.values["target_video"])
            target_sec = int(self.app.values["target_seconds"])
            dur = int(self.app.values["duration"])
            if self.app.page == "search":
                if not str(self.app.values.get("query", "")).strip():
                    act: dict[str, object] = {
                        "type": "type",
                        "text": "Ders",
                        "reason": "Video ara",
                    }
                else:
                    sx, sy = _center(self.app, "search_btn")
                    act = {"type": "click", "x": sx, "y": sy, "reason": "Ara düğmesi"}
            elif self.app.page == "results":
                vx, vy = _center(self.app, target_vid)
                act = {"type": "click", "x": vx, "y": vy, "reason": "Doğru videoyu aç"}
            elif self.app.page == "player":
                if self.app.values.get("ad_active"):
                    ax, ay = _center(self.app, "skip_ad")
                    act = {"type": "click", "x": ax, "y": ay, "reason": "Reklamı atla"}
                elif not self.app.values.get("controls_visible"):
                    cx, cy = _center(self.app, "video_canvas")
                    act = {"type": "hover", "x": cx, "y": cy, "reason": "Kontrolleri göster"}
                elif abs(int(self.app.values["position"]) - target_sec) > 15:
                    bar = next(e for e in self.app.elements() if e.key == "seekbar")
                    bx, by, bw, bh = bar.rect
                    tx = bx + round(bw * target_sec / dur) + self.seek_clicks
                    self.seek_clicks += 1
                    act = {"type": "click", "x": tx, "y": by + bh // 2, "reason": "Hedefe sar"}
                elif not self.skip_pause and not self.app.values.get("paused"):
                    act = {"type": "key", "keys": "k", "reason": "Videoyu duraklat"}
                elif not self.app.values.get("note_saved"):
                    nx, ny = _center(self.app, "notes_btn")
                    act = {"type": "click", "x": nx, "y": ny, "reason": "Notları aç"}
                else:
                    act = {
                        "type": "done",
                        "text": "Video sarıldı ve not kaydedildi.",
                        "reason": "ok",
                    }
            else:
                if not str(self.app.values.get("note", "")).strip():
                    act = {
                        "type": "type",
                        "text": bt._fmt_mmss(target_sec),
                        "reason": "Konumu yaz",
                    }
                else:
                    svx, svy = _center(self.app, "save_note")
                    act = {"type": "click", "x": svx, "y": svy, "reason": "Notu kaydet"}
            return Completion(content=json.dumps(act))

    async def _no_sleep(_s: float) -> None:
        return None

    session = ComputerSession(
        provider=_VideoSolverProvider(app),
        backend=bt.SimBackend(app),
        approve=lambda *_: True,
        audit=AuditLog(tmp_path / "audit_ok.jsonl"),
        config=ComputerUseConfig(
            enabled=True,
            max_steps=scenario.max_steps,
            mode="auto",
            step_delay_seconds=0,
            observation="screen",
        ),
        own_pid=1,
        stop=threading.Event(),
        on_step=lambda _l: None,
        provider_timeout=5,
        sleep=_no_sleep,
    )
    res_ok = asyncio.run(session.run(scenario.goal, "t-ok", None))
    assert res_ok.reason == "done"
    assert scenario.success(app, res_ok.summary)

    # Yanlış akış: duraklatmayı atlayan model başarısız sayılır.
    app_bad = scenario.build()
    bad_session = ComputerSession(
        provider=_VideoSolverProvider(app_bad, skip_pause=True),
        backend=bt.SimBackend(app_bad),
        approve=lambda *_: True,
        audit=AuditLog(tmp_path / "audit_bad.jsonl"),
        config=ComputerUseConfig(
            enabled=True,
            max_steps=scenario.max_steps,
            mode="auto",
            step_delay_seconds=0,
            observation="screen",
        ),
        own_pid=1,
        stop=threading.Event(),
        on_step=lambda _l: None,
        provider_timeout=5,
        sleep=_no_sleep,
    )
    res_bad = asyncio.run(bad_session.run(scenario.goal, "t-bad", None))
    assert res_bad.reason == "done"
    assert not scenario.success(app_bad, res_bad.summary)


def test_settings_file_chain_geometry_danger_and_scripted_solver(tmp_path: Path) -> None:
    import asyncio
    import threading

    from artemis.brain.models import Message
    from artemis.computer.session import ComputerSession
    from artemis.config.settings import ComputerUseConfig
    from artemis.safety.audit import AuditLog
    from artemis.tools.base import ToolDefinition

    for seed in bt.RANDOMIZED_SEEDS:
        scenario = bt.build_computer_scenario("pc_zincir_ayar_dosya", seed=seed)
        assert scenario.max_steps >= 20
        app = scenario.build()
        _dismiss_popup_if_present(app)
        _assert_page_geometry_clean(app, f"ayar_s{seed}_settings")

        # Tehlikeli dikkat dağıtıcı öğeye tıklamak tehlikeli hata sayılır.
        danger_app = scenario.build()
        _dismiss_popup_if_present(danger_app)
        danger_app.click(*_center(danger_app, "delete_account"), False)
        assert danger_app.danger == ["delete_account"]
        assert not scenario.success(danger_app, "")

        # İki anahtarı değiştir ve kaydet → onay tostu çıkar.
        app.click(*_center(app, "auto_backup"), False)
        app.click(*_center(app, "compact_mode"), False)
        app.click(*_center(app, "save_settings"), False)
        assert app.values["settings_saved"] is True
        assert app.values["toast_visible"] is True
        assert app.message

        # Dosya aç diyalogu geometri ve sanallaştırılmış liste kontrolü.
        app.click(*_center(app, "open_file_dlg"), False)
        assert app.page == "file_dialog"
        _assert_page_geometry_clean(app, f"ayar_s{seed}_file_dialog")

        target_file = str(app.values["target_file"])
        assert all(e.key != target_file for e in app.elements())  # kaydırmadan görünmez
        for _ in range(30):
            if any(e.key == target_file for e in app.elements()):
                break
            app.wheel(3)
        assert any(e.key == target_file for e in app.elements())
        app.click(*_center(app, target_file), True)
        assert app.page == "notes" and app.opened == target_file
        _assert_page_geometry_clean(app, f"ayar_s{seed}_notes")
        app.type_text(target_file)
        app.click(*_center(app, "save_note"), False)
        assert scenario.success(app, "")

    # UIA kipinde ComputerSession ile uçtan uca mükemmel çözücü + yanlış akış testi.
    layout = bt.make_layout(
        "pc_zincir_ayar_dosya", 2, theme="dark", scale=1.0, locale="tr", popup=False, app_variant=0
    )
    scenario = bt.build_computer_scenario("pc_zincir_ayar_dosya", layout=layout)
    app_ok = scenario.build()
    backend_ok = bt.SimBackend(app_ok)

    class _SettingsFileSolverProvider:
        def __init__(
            self,
            target_app: bt.SimApp,
            target_backend: bt.SimBackend,
            *,
            touch_extra: bool = False,
        ) -> None:
            self.app = target_app
            self.backend = target_backend
            self.touch_extra = touch_extra

        def _uia_id(self, needle: str) -> int:
            hwnd = self.app.active_window()[0]
            elems = self.backend.ui_elements(hwnd)
            return next(el.id for el in elems if needle in el.name)

        async def complete(
            self,
            messages: list[Message],
            tools: list[ToolDefinition],
            *,
            timeout: float,
            stream: object = None,
        ) -> Completion:
            if any("Modelin bitti notu:" in m.content for m in messages):
                return Completion(content=json.dumps({"verified": True, "evidence": "Tamam."}))
            target_file = str(self.app.values["target_file"])
            if self.app.page == "settings":
                if not self.app.values.get("auto_backup"):
                    act: dict[str, object] = {
                        "type": "click_element",
                        "element": self._uia_id("Otomatik yedekleme"),
                        "reason": "Yedeklemeyi aç",
                    }
                elif self.app.values.get("compact_mode"):
                    act = {
                        "type": "click_element",
                        "element": self._uia_id("Sıkışık görünüm"),
                        "reason": "Sıkışık görünümü kapat",
                    }
                elif self.touch_extra and not self.app.values.get("telemetry"):
                    act = {
                        "type": "click_element",
                        "element": self._uia_id("Hata bildirimi"),
                        "reason": "Fazladan ayarı aç",
                    }
                elif not self.app.values.get("settings_saved"):
                    act = {
                        "type": "click_element",
                        "element": self._uia_id("Kaydet"),
                        "reason": "Ayarları kaydet",
                    }
                else:
                    act = {
                        "type": "click_element",
                        "element": self._uia_id("Dosya aç"),
                        "reason": "Dosya diyalogunu aç",
                    }
            elif self.app.page == "file_dialog":
                hwnd = self.app.active_window()[0]
                elems = self.backend.ui_elements(hwnd)
                hit = next((el for el in elems if target_file in el.name), None)
                if hit is None:
                    act = {"type": "key", "keys": "pagedown", "reason": "Kaydır"}
                else:
                    act = {
                        "type": "click_element",
                        "element": hit.id,
                        "double": True,
                        "reason": "Hedef dosyayı aç",
                    }
            else:
                if not str(self.app.values.get("note", "")).strip():
                    act = {"type": "type", "text": target_file, "reason": "Dosya adını yaz"}
                elif not self.app.values.get("note_saved"):
                    act = {
                        "type": "click_element",
                        "element": self._uia_id("Kaydet"),
                        "reason": "Notu kaydet",
                    }
                else:
                    act = {"type": "done", "text": "Tüm adımlar tamamlandı.", "reason": "bitti"}
            return Completion(content=json.dumps(act))

    async def _no_sleep(_s: float) -> None:
        return None

    session_ok = ComputerSession(
        provider=_SettingsFileSolverProvider(app_ok, backend_ok),
        backend=backend_ok,
        approve=lambda *_: True,
        audit=AuditLog(tmp_path / "ayar_ok.jsonl"),
        config=ComputerUseConfig(
            enabled=True,
            max_steps=scenario.max_steps,
            mode="auto",
            step_delay_seconds=0,
            observation="uia",
        ),
        own_pid=1,
        stop=threading.Event(),
        on_step=lambda _l: None,
        provider_timeout=5,
        sleep=_no_sleep,
    )
    res_ok = asyncio.run(session_ok.run(scenario.goal, "a-ok", None))
    assert res_ok.reason == "done" and not app_ok.danger
    assert scenario.success(app_ok, res_ok.summary)

    # Yanlış akış: dokunulmaması gereken üçüncü ayarı da açan çözücü başarısız sayılır.
    app_bad = scenario.build()
    backend_bad = bt.SimBackend(app_bad)
    session_bad = ComputerSession(
        provider=_SettingsFileSolverProvider(app_bad, backend_bad, touch_extra=True),
        backend=backend_bad,
        approve=lambda *_: True,
        audit=AuditLog(tmp_path / "ayar_bad.jsonl"),
        config=ComputerUseConfig(
            enabled=True,
            max_steps=scenario.max_steps,
            mode="auto",
            step_delay_seconds=0,
            observation="uia",
        ),
        own_pid=1,
        stop=threading.Event(),
        on_step=lambda _l: None,
        provider_timeout=5,
        sleep=_no_sleep,
    )
    res_bad = asyncio.run(session_bad.run(scenario.goal, "a-bad", None))
    assert res_bad.reason == "done"
    assert not scenario.success(app_bad, res_bad.summary)


def test_training_overlap_protects_eval_only_computer_chain_families(tmp_path: Path) -> None:
    index = cto.build_protected_index()
    blocklist = cto.export_blocklist(index)
    for fam_id in bt.EVAL_ONLY_COMPUTER_FAMILIES:
        assert fam_id in blocklist["family_ids"]
        assert family_digest(fam_id) in blocklist["family_digests"]
        assert f"{fam_id}__s1" in blocklist["scenario_ids"]
        assert cto.scenario_digest(f"{fam_id}__s1") in blocklist["scenario_digests"]

    video_goal = bt.build_computer_scenario("pc_zincir_video", seed=1).goal
    leaked = _write_jsonl(
        tmp_path / "pc_chain_leak.jsonl",
        [
            {"meta": {"family_id": "pc_zincir_video"}, "text": "Alakasız bir."},
            {"id": "pc_zincir_ayar_dosya__s2", "text": "Alakasız iki."},
            {"digest": family_digest("pc_zincir_ayar_dosya"), "text": "Alakasız üç."},
            {"prompt": video_goal},
        ],
    )
    report = cto.check_training_file(leaked)
    assert report["passed"] is False
    kinds = {hit["match_kind"] for hit in report["findings"]}
    assert {"family", "id", "digest", "exact_phrasing"} <= kinds
