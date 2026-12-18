"""Video sarma zaman ayrıştırıcısı (issue #120)."""

from __future__ import annotations

import pytest

from artemis.tools.media_time import format_position, parse_time_range


@pytest.mark.parametrize(
    ("text", "start"),
    [
        ("3.30", 210),
        ("3:30", 210),
        ("1:02:03", 3723),
        ("üç buçuk dakika", 210),
        ("3,5 dakika", 210),
        ("üç otuz", 210),
        ("on beş otuz", 930),
        ("3 dk 30 sn", 210),
        ("3dk30sn", 210),
        ("3 dakika 30", 210),
        ("1 saat 2 dakika", 3720),
        ("bir saat iki dakika", 3720),
        ("1.30 saat", 5400),
        ("3. dakika", 180),
        ("3. dakikaya", 180),
        ("üçüncü dakikaya", 180),
        ("dakika 3.30", 210),
        ("3.30'a", 210),
        ("3.30'dan", 210),
        ("otuz saniye", 30),
        ("yarım saat", 1800),
        ("3 minutes 30 seconds", 210),
        ("three and a half minutes", 210),
        ("an hour and 2 minutes", 3720),
        ("the 3rd minute", 180),
        ("three thirty", 210),
    ],
)
def test_single_time(text: str, start: int) -> None:
    assert parse_time_range(text) == (start, None)


@pytest.mark.parametrize(
    "text",
    [
        "3.30'dan 5.10'a kadar",
        "3.30 ile 5.10 arası",
        "3.30-5.10",
        "3.30–5.10",
        "from 3:30 to 5:10",
        "between 3:30 and 5:10",
        "3 dakika 30 saniyeden 5 dakika 10 saniyeye kadar",
    ],
)
def test_range(text: str) -> None:
    assert parse_time_range(text) == (210, 310)


@pytest.mark.parametrize(
    "text",
    [
        "", "3", "210", "3.75", "3.5", "10 saniye ileri", "2 dakika geri", "rewind 10 seconds",
        "5.10'dan 3.30'a", "30 saniye 2 dakika", "biraz", "99999 saat",
    ],
)
def test_unclear_or_relative_is_rejected(text: str) -> None:
    assert parse_time_range(text) is None


def test_format_position() -> None:
    assert format_position(210) == "3:30"
    assert format_position(3723) == "1:02:03"
