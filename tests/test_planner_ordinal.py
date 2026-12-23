"""Hedefteki sıra ("en sağdan 2. sekme") listeye kodla yazılır."""

import pytest

from artemis.computer.planner import ordinal_marks, render_elements
from artemis.computer.windows import UiElement


def item(number: int, kind: str, x: int, y: int) -> UiElement:
    return UiElement(number, kind, f"ad{number}", (x, y, 90, 20), True, False)


# Liste sırası ekrandaki sıradan farklı; sol menünün iki satırı sohbet sütununa karışmamalı.
ELEMENTS = [
    item(1, "TabItem", 200, 5), item(2, "TabItem", 0, 5), item(3, "TabItem", 100, 5),
    item(4, "ListItem", 0, 40), item(5, "ListItem", 0, 80),
    item(6, "ListItem", 60, 300), item(7, "ListItem", 60, 100), item(8, "ListItem", 60, 200),
]


@pytest.mark.parametrize(("goal", "element", "mark"), [
    ("en sağdan 2. sekmeyi aç", 3, " {sağdan 2.}"),
    ("soldan 1. sekmeye geç", 2, " {soldan 1.}"),
    ("3. sıradaki sohbeti aç", 6, " {üstten 3.}"),
    ("ikinci sekmeyi aç", 3, " {soldan 2.}"),
    ("son sekmeyi aç", 1, " {sağdan 1.}"),
    ("en sondaki sekmeyi aç", 1, " {sağdan 1.}"),
    ("2. şarkıyı aç", 8, " {üstten 2.}"),
    ("open the 3rd tab", 1, " {soldan 3.}"),
])
def test_position_is_written_next_to_the_element(goal: str, element: int, mark: str) -> None:
    marks = ordinal_marks(ELEMENTS, goal)
    assert marks[element] == mark
    assert mark in render_elements(ELEMENTS, marks)
    assert 4 not in marks


@pytest.mark.parametrize("goal", ["one piece sekmesini aç", "1137. bölümü aç", "ayşe'ye yaz"])
def test_no_marks_without_an_ordinal(goal: str) -> None:
    assert ordinal_marks(ELEMENTS, goal) == {}
