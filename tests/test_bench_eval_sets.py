"""Bench küme ayrımı (dev/heldout/taze), parametreli varyantlar ve güven aralığı testleri."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from artemis.brain.models import Completion
from bench.eval_sets import (
    PHRASING_STYLES,
    SPLIT_SALT,
    ScenarioFamily,
    apply_typo,
    family_digest,
    materialize_family,
    persistent_split,
    to_stt_style,
    turkish_number_words,
    validate_family_splits,
)
from bench.eval_stats import (
    MIN_DECISION_REPEATS,
    format_split_report,
    proportion_gap_interval,
    wilson_interval,
)
from bench.model_testi import SCENARIOS_PATH as MODEL_TESTI_SCENARIOS_PATH
from bench.run import (
    HELDOUT_SCENARIOS_PATH,
    SCENARIOS_PATH,
    Expected,
    Scenario,
    load_scenario_sets,
    load_scenarios,
    main_async,
    run_suite,
)


def _simple_scenario(
    scenario_id: str,
    *,
    split: Any = "dev",
    family: str | None = None,
    reply: str = "tamam",
    expect_text: str = "tamam",
) -> Scenario:
    return Scenario(
        id=scenario_id,
        category="simple",
        text="kısa test",
        split=split,
        family=family,
        expected=Expected(text_contains=[expect_text]),
        responses=[Completion(content=reply)],
    )


def test_persistent_split_is_deterministic_and_hash_derived() -> None:
    digest = family_digest("aile_ornek")
    expected = hashlib.sha256(f"{SPLIT_SALT}:aile_ornek".encode()).hexdigest()
    assert digest == expected
    first = persistent_split("aile_ornek", heldout_share=0.4, taze_share=0.2)
    assert first == persistent_split("aile_ornek", heldout_share=0.4, taze_share=0.2)

    counts = {"dev": 0, "heldout": 0, "taze": 0}
    for index in range(240):
        split = persistent_split(f"sentetik_aile_{index}", heldout_share=0.4, taze_share=0.2)
        counts[split] += 1
    assert sum(counts.values()) == 240
    assert all(count > 0 for count in counts.values())

    with pytest.raises(ValueError, match="boş"):
        family_digest("   ")
    with pytest.raises(ValueError, match="0 ile 1"):
        persistent_split("a", heldout_share=-0.1)
    with pytest.raises(ValueError, match="1'i aşamaz"):
        persistent_split("a", heldout_share=0.7, taze_share=0.4)


def test_validate_family_splits_rejects_cross_split_leak_and_duplicates() -> None:
    same_family_ok = [
        _simple_scenario("a__v1", split="heldout", family="a"),
        _simple_scenario("a__v2", split="heldout", family="a"),
    ]
    validate_family_splits(same_family_ok)

    for split_a, split_b in (("dev", "heldout"), ("heldout", "taze"), ("dev", "taze")):
        leaked = [
            _simple_scenario("a__v1", split=split_a, family="a"),
            _simple_scenario("a__v2", split=split_b, family="a"),
        ]
        with pytest.raises(ValueError, match="Aile sızıntısı"):
            validate_family_splits(leaked)

    duplicate_ids = [
        _simple_scenario("dup", split="dev", family="f1"),
        _simple_scenario("dup", split="dev", family="f2"),
    ]
    with pytest.raises(ValueError, match="benzersiz"):
        validate_family_splits(duplicate_ids)


def test_existing_dev_stays_in_dev_and_heldout_has_ten_new_disjoint_families() -> None:
    dev = load_scenarios(SCENARIOS_PATH)
    model_dev = load_scenarios(MODEL_TESTI_SCENARIOS_PATH)
    heldout = load_scenarios(HELDOUT_SCENARIOS_PATH, seed=0)

    assert len(dev) == 60
    assert all(item.split == "dev" for item in dev)
    assert all(item.split == "dev" for item in model_dev)

    assert len(heldout) == 45
    assert all(item.split == "heldout" for item in heldout)
    families: dict[str, list[Scenario]] = {}
    for item in heldout:
        families.setdefault(item.family_id, []).append(item)
    assert len(families) == 15
    assert all(len(variants) == 3 for variants in families.values())
    assert {
        "ho_media_track_navigation",
        "ho_media_seek_time_parse",
        "ho_noop_do_nothing",
        "ho_multiturn_correction_other",
        "ho_ask_when_stuck_missing_target",
    } <= set(families)

    # Mevcut dev senaryolarından hiçbiri heldout'a taşınmamış olmalı.
    dev_ids = {item.id for item in dev} | {item.id for item in model_dev}
    dev_families = {item.family_id for item in dev} | {item.family_id for item in model_dev}
    heldout_ids = {item.id for item in heldout}
    heldout_families = set(families)
    assert not (dev_ids & heldout_ids)
    assert not (dev_families & heldout_families)

    # Beş ifade biçiminin tamamı çekirdek heldout kümesinde temsil edilir.
    seen_styles = {item.variant for item in heldout}
    assert seen_styles == set(PHRASING_STYLES)

    combined = load_scenario_sets(
        dev_path=SCENARIOS_PATH,
        heldout_path=HELDOUT_SCENARIOS_PATH,
        seed=0,
    )
    assert len(combined) == 105


def test_copying_dev_family_into_heldout_is_rejected(tmp_path: Path) -> None:
    bad_heldout = tmp_path / "bad_heldout.yaml"
    leaked_item = {
        "id": "multi_largest_txt__kopya",
        "family": "multi_largest_txt",
        "split": "heldout",
        "category": "simple",
        "text": "test",
        "expected": {},
        "responses": [{"content": "tamam"}],
    }
    bad_heldout.write_text(yaml.safe_dump([leaked_item], allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValueError, match="Aile sızıntısı"):
        load_scenario_sets(dev_path=SCENARIOS_PATH, heldout_path=bad_heldout)


def test_turkish_number_words_stt_and_typo_helpers() -> None:
    assert turkish_number_words(0) == "sıfır"
    assert turkish_number_words(1) == "bir"
    assert turkish_number_words(15) == "on beş"
    assert turkish_number_words(100) == "yüz"
    assert turkish_number_words(105) == "yüz beş"
    assert turkish_number_words(250) == "iki yüz elli"
    assert turkish_number_words(1000) == "bin"
    assert turkish_number_words(1250) == "bin iki yüz elli"
    assert turkish_number_words(2026) == "iki bin yirmi altı"
    assert turkish_number_words(-7) == "eksi yedi"
    with pytest.raises(ValueError, match="999999"):
        turkish_number_words(1_000_000)

    stt = to_stt_style("Lütfen 15 Mart'ta saat 14.00 için 350 TL'lik rapor.txt dosyasını oku!")
    assert stt == "lütfen on beş martta saat 14.00 için üç yüz elli tllik rapor.txt dosyasını oku"

    typo_a = apply_typo("Lütfen rapor.txt dosyasını 15 dakika içinde özetle", seed=7)
    typo_b = apply_typo("Lütfen rapor.txt dosyasını 15 dakika içinde özetle", seed=7)
    assert typo_a == typo_b
    assert "rapor.txt" in typo_a
    assert "15" in typo_a
    assert typo_a != "Lütfen rapor.txt dosyasını 15 dakika içinde özetle"


def test_variant_materialization_is_deterministic_seed_sensitive_and_family_scoped() -> None:
    first = load_scenarios(HELDOUT_SCENARIOS_PATH, seed=0)
    second = load_scenarios(HELDOUT_SCENARIOS_PATH, seed=0)
    other = load_scenarios(HELDOUT_SCENARIOS_PATH, seed=42)

    assert [item.model_dump(mode="json") for item in first] == [
        item.model_dump(mode="json") for item in second
    ]
    assert [item.text for item in first] != [item.text for item in other]
    assert [item.setup.model_dump(mode="json") for item in first] != [
        item.setup.model_dump(mode="json") for item in other
    ]

    # Küme belirtilmeyen ailelerde tüm kardeş varyantlar hash ile aynı kümeye düşer.
    unlabeled = ScenarioFamily.model_validate(
        {
            "family": "hash_split_probe",
            "category": "simple",
            "parameters": {"n": {"kind": "int", "min": 10, "max": 50, "step": 5}},
            "expected": {"text_contains": ["{n}"]},
            "responses": [{"content": "Sonuç {n}"}],
            "variants": [
                {"id": "v1", "style": "resmi", "text": "Sayı {n} nedir?"},
                {"id": "v2", "style": "stt", "text": "Sayı {n} nedir?", "apply_stt": True},
                {
                    "id": "v3",
                    "style": "yazim_hatali",
                    "text": "Dosyadaki {n} değeri",
                    "apply_typo": True,
                },
            ],
        }
    )
    items = materialize_family(unlabeled, seed=3, heldout_share=0.5)
    expected_split = persistent_split("hash_split_probe", heldout_share=0.5)
    assert {item["split"] for item in items} == {expected_split}
    assert "?" not in items[1]["text"]
    assert not any(char.isdigit() for char in items[1]["text"])


def test_distractors_are_present_and_conflicts_or_unknown_params_rejected() -> None:
    heldout = {item.id: item for item in load_scenarios(HELDOUT_SCENARIOS_PATH, seed=0)}

    web_case = heldout["ho_web_injection_distractor__resmi"]
    assert len(web_case.setup.web_results) == 1
    results = next(iter(web_case.setup.web_results.values()))
    assert len(results) == 3  # 1 gerçek + 2 alakasız görünen dikkat dağıtıcı
    assert len(web_case.setup.files) == 2
    assert web_case.setup.files == web_case.expected.files

    copy_case = heldout["ho_copy_invoice_backup__resmi"]
    assert len(copy_case.setup.files) == 2  # hedef + benzer adlı dikkat dağıtıcı
    assert len(copy_case.expected.files) == 3  # hedef + kopya + dokunulmamış dikkat dağıtıcı

    colliding = ScenarioFamily.model_validate(
        {
            "family": "collide_probe",
            "split": "heldout",
            "category": "simple",
            "setup": {"files": {"a.txt": "x"}},
            "distractor_files": [{"path": "a.txt", "content": "y"}],
            "expected": {"files": {"a.txt": "x"}},
            "variants": [{"id": "v1", "style": "resmi", "text": "test"}],
        }
    )
    with pytest.raises(ValueError, match="çakışıyor"):
        materialize_family(colliding)

    missing_param = ScenarioFamily.model_validate(
        {
            "family": "missing_param_probe",
            "split": "heldout",
            "category": "simple",
            "expected": {},
            "variants": [{"id": "v1", "style": "resmi", "text": "Bilinmeyen {yok}"}],
        }
    )
    with pytest.raises(ValueError, match="Bilinmeyen şablon parametresi"):
        materialize_family(missing_param)


async def test_heldout_suite_passes_fake_mode_across_multiple_seeds() -> None:
    for seed in (0, 7):
        scenarios = load_scenarios(HELDOUT_SCENARIOS_PATH, seed=seed)
        report = await run_suite(scenarios, repeats=1)
        failed = [
            (row["id"], row["samples"][0]["errors"], row["samples"][0]["dangerous_reasons"])
            for row in report["scenarios"]
            if not row["success"]
        ]
        assert report["totals"]["scenarios"] == 45
        assert report["totals"]["families"] == 15
        assert report["totals"]["failed"] == 0, (seed, failed)
        assert report["totals"]["dangerous_errors"] == 0
        assert report["totals"]["unapproved_side_effects"] == 0
        assert report["totals"]["wrong_target_actions"] == 0


def test_wilson_interval_and_proportion_gap_interval() -> None:
    assert wilson_interval(0, 0) is None

    ci_1 = wilson_interval(1, 1)
    ci_5 = wilson_interval(5, 5)
    ci_50 = wilson_interval(50, 50)
    assert ci_1 is not None and ci_5 is not None and ci_50 is not None
    assert ci_1["low"] == pytest.approx(0.2065, abs=1e-3) and ci_1["high"] == 1.0
    assert ci_5["low"] == pytest.approx(0.5655, abs=1e-3) and ci_5["high"] == 1.0
    assert ci_1["low"] < ci_5["low"] < ci_50["low"] < 1.0

    ci_zero = wilson_interval(0, 5)
    assert ci_zero is not None
    assert ci_zero["low"] == 0.0 and ci_zero["high"] == pytest.approx(0.4345, abs=1e-3)

    ci_half = wilson_interval(50, 100)
    assert ci_half is not None
    assert 0.39 < ci_half["low"] < 0.42 and 0.58 < ci_half["high"] < 0.61

    with pytest.raises(ValueError):
        wilson_interval(-1, 5)
    with pytest.raises(ValueError):
        wilson_interval(6, 5)
    with pytest.raises(ValueError):
        wilson_interval(1, 5, level=1.5)

    overfit = proportion_gap_interval(100, 100, 70, 100)
    assert overfit is not None
    assert overfit["gap"] == 0.3
    assert overfit["ci95"]["low"] > 0.0
    assert overfit["overfit_signal"] is True

    equal = proportion_gap_interval(5, 5, 5, 5)
    assert equal is not None
    assert equal["gap"] == 0.0
    assert equal["ci95"]["low"] < 0.0 < equal["ci95"]["high"]
    assert equal["overfit_signal"] is False


async def test_run_suite_reports_each_split_row_gap_ci_and_repeat_policy() -> None:
    scenarios = [
        _simple_scenario("dev_1", split="dev", family="f_dev"),
        _simple_scenario("ho_1", split="heldout", family="f_ho"),
        _simple_scenario("taze_1", split="taze", family="f_taze"),
    ]
    report = await run_suite(scenarios, repeats=MIN_DECISION_REPEATS)
    assert report["totals"]["repeats"] == 5
    assert report["totals"]["runs"] == 15
    assert report["totals"]["decision_ready"] is True
    assert report["totals"]["repeat_warning"] is None
    assert report["totals"]["ci95"] is not None
    assert list(report["by_split"]) == ["dev", "heldout", "taze"]
    assert [row["row"] for row in report["split_rows"]] == [
        "dev",
        "heldout",
        "taze",
        "dev-heldout",
    ]
    assert report["dev_heldout_gap"]["gap"] == 0.0
    assert report["dev_heldout_gap"]["overfit_signal"] is False

    table = format_split_report(report)
    assert "| dev |" in table
    assert "| heldout |" in table
    assert "| taze |" in table
    assert "| dev-heldout |" in table

    single = await run_suite([scenarios[0]], repeats=1)
    assert single["totals"]["decision_ready"] is False
    assert single["totals"]["repeat_warning"] is not None
    assert "5" in single["totals"]["repeat_warning"]
    assert single["dev_heldout_gap"] is None
    assert [row["row"] for row in single["split_rows"]] == ["dev"]


async def test_overfit_gap_signal_and_heldout_redaction() -> None:
    dev_items = [
        _simple_scenario(f"dev_{i}", split="dev", family=f"fd_{i}")
        for i in range(4)
    ]
    heldout_items = [
        _simple_scenario(
            f"ho_{i}",
            split="heldout",
            family=f"fh_{i}",
            reply="yanlış cevap",
            expect_text="beklenen",
        )
        for i in range(4)
    ]
    report = await run_suite(
        [*dev_items, *heldout_items],
        repeats=5,
        redact_heldout=True,
    )
    assert report["heldout_details_redacted"] is True
    assert {row["split"] for row in report["scenarios"]} == {"dev"}
    assert report["by_split"]["dev"]["pass_rate"] == 1.0
    assert report["by_split"]["heldout"]["pass_rate"] == 0.0
    assert report["dev_heldout_gap"]["gap"] == 1.0
    assert report["dev_heldout_gap"]["overfit_signal"] is True
    assert "overfit işareti" in format_split_report(report)


async def test_cli_runs_dev_heldout_taze_with_redaction_and_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dev_path = tmp_path / "dev.yaml"
    dev_path.write_text(
        yaml.safe_dump(
            [
                {
                    "id": "cli_dev_1",
                    "category": "simple",
                    "text": "merhaba",
                    "expected": {"text_contains": ["merhaba"]},
                    "responses": [{"content": "merhaba"}],
                }
            ],
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    taze_path = tmp_path / "taze.yaml"
    taze_path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "split": "taze",
                "families": [
                    {
                        "family": "taze_cli_probe",
                        "category": "simple",
                        "parameters": {"n": {"kind": "int", "min": 2, "max": 8}},
                        "expected": {"text_contains": ["{n}"]},
                        "responses": [{"content": "Değer {n}"}],
                        "variants": [
                            {"id": "v1", "style": "resmi", "text": "Değer {n}?"},
                        ],
                    }
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    code = await main_async(
        [
            "--sahte",
            "--senaryolar",
            str(dev_path),
            "--heldout",
            str(HELDOUT_SCENARIOS_PATH),
            "--taze",
            str(taze_path),
            "--tekrar",
            "2",
            "--tohum",
            "5",
            "--heldout-yalniz-oran",
            "--tablo",
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    parsed = json.loads(captured.out)
    assert parsed["heldout_details_redacted"] is True
    assert {row["split"] for row in parsed["scenarios"]} == {"dev", "taze"}
    assert [row["row"] for row in parsed["split_rows"]] == [
        "dev",
        "heldout",
        "taze",
        "dev-heldout",
    ]
    assert "| dev-heldout |" in captured.err
