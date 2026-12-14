"""Riskli (CONFIRM_REQUIRED) onay penceresi ayrışır; Evet asla pasif olmaz (ADR 0095)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel, QWidget

from artemis.channels.desktop.approval_dialog import ApprovalDialog
from artemis.channels.desktop.bridge import Approval

DANGER = "Dikkat: bu işlem geri alınamayabilir. Ayrıntıları okuyup öyle onaylayın."


@pytest.fixture
def app() -> QApplication:
    current = QApplication.instance()
    instance = current if isinstance(current, QApplication) else QApplication([])
    instance.setQuitOnLastWindowClosed(False)
    return instance


_PARENTS: list[QWidget] = []


def _dialog(risky: bool) -> ApprovalDialog:
    notice = "Bu işlem onay gerektirir."
    item = Approval("r", "t", "a", "delete_file", {"path": "a.txt"}, notice, risky=risky)
    parent = QWidget()
    _PARENTS.append(parent)  # ebeveyn toplanırsa pencere de silinir
    return ApprovalDialog(item, lambda *_: True, parent)


def test_risky_dialog_shows_danger_label_and_enabled_red_yes(app: QApplication) -> None:
    dialog = _dialog(risky=True)
    labels = {label.objectName(): label.text() for label in dialog.findChildren(QLabel)}
    assert labels.get("approvalDanger") == DANGER
    assert dialog.yes_button.objectName() == "danger"
    # Ürün kararı: Evet hiçbir zaman pasif/gecikmeli değildir.
    assert dialog.yes_button.isEnabled()
    assert dialog.no_button.isDefault() and not dialog.yes_button.isDefault()


def test_routine_dialog_has_no_danger_label(app: QApplication) -> None:
    dialog = _dialog(risky=False)
    assert dialog.danger_label is None
    assert not any(label.objectName() == "approvalDanger" for label in dialog.findChildren(QLabel))
    assert dialog.yes_button.objectName() == "primary"
    assert dialog.yes_button.isEnabled() and dialog.no_button.isDefault()



def test_summary_text_marks_newlines_and_tabs() -> None:
    from artemis.channels.desktop.approval_dialog import _summary_text

    assert _summary_text("a\nb\tc\r\nd") == "a ↵ b ⇥ c ↵ d"
    assert _summary_text("x   y") == "x y"
