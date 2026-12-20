"""Property panel size fields, vertical text alignment and focus return to the canvas."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from test_stage14_ui import make_window as _make_window


def make_window(tmp_path: Path, qtbot: Any) -> tuple[Path, Any, Any]:
    root, window, service = _make_window(tmp_path, qtbot)
    # Closing the test window must not wait on the unsaved-changes question.
    window._ask_unsaved_choice = lambda *_args: QMessageBox.StandardButton.Discard
    return root, window, service


def _model(window: Any) -> Any:
    return window.session.documents["forest-card"].model


def _rectangle(window: Any) -> str:
    window._draw_element("rectangle", 1, 1, 8, 6)
    node = next(node for node in _model(window).elements if node.type == "rectangle")
    window._set_selection((node.id,), source="tree")
    return str(node.id)


def _node(window: Any, node_id: str) -> Any:
    from componentpress.domain.tree import locations

    return locations(_model(window))[node_id].node


def test_shape_size_fields_resize_rectangle_with_undo(tmp_path: Path, qtbot: Any) -> None:
    _root, window, _service = make_window(tmp_path, qtbot)
    window.open_component("forest-card")
    node_id = _rectangle(window)
    before = _node(window, node_id)
    properties = window.element_properties
    assert properties.width_spin.isVisible() and properties.height_spin.isVisible()
    properties.width_spin.setValue(20)
    properties.height_spin.setValue(12)
    properties.width_spin.editingFinished.emit()
    node = _node(window, node_id)
    assert (node.width_mm, node.height_mm, node.x_mm, node.y_mm) == pytest.approx((20, 12, before.x_mm, before.y_mm))
    window.active_tab.undo_stack.undo()
    assert (_node(window, node_id).width_mm, _node(window, node_id).height_mm) == (before.width_mm, before.height_mm)


@pytest.mark.parametrize("value", ("center", "bottom", "top"))
def test_vertical_alignment_buttons_change_text_block(tmp_path: Path, qtbot: Any, value: str) -> None:
    _root, window, _service = make_window(tmp_path, qtbot)
    window.open_component("forest-card")
    window._set_selection(("heading",), source="tree")
    properties = window.element_properties
    assert all(button.isVisible() for button in properties.valign_buttons.values())
    assert properties.valign_buttons["top"].isChecked()
    properties.valign_buttons[value].click()
    assert _node(window, "heading").text_valign == value
    assert properties.valign_buttons[value].isChecked()
    assert f"text_valign: {value}" in window.session.documents["forest-card"].current_text or value == "top"


def test_vertical_alignment_buttons_are_hidden_for_shapes(tmp_path: Path, qtbot: Any) -> None:
    _root, window, _service = make_window(tmp_path, qtbot)
    window.open_component("forest-card")
    _rectangle(window)
    assert not any(button.isVisible() for button in window.element_properties.valign_buttons.values())


def test_enter_in_property_field_moves_focus_to_canvas_keeping_selection(tmp_path: Path, qtbot: Any) -> None:
    _root, window, _service = make_window(tmp_path, qtbot)
    window.activateWindow()
    window.open_component("forest-card")
    node_id = _rectangle(window)
    field = window.element_properties.x_spin
    field.setFocus()
    qtbot.waitUntil(field.hasFocus)
    field.lineEdit().selectAll()
    qtbot.keyClicks(field, "3")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    canvas = window.active_tab.canvas
    qtbot.waitUntil(canvas.hasFocus)
    assert _node(window, node_id).x_mm == pytest.approx(3)
    assert window._selected_ids() == (node_id,)


def test_moving_between_property_fields_keeps_focus_in_new_field(tmp_path: Path, qtbot: Any) -> None:
    _root, window, _service = make_window(tmp_path, qtbot)
    window.activateWindow()
    window.open_component("forest-card")
    _rectangle(window)
    first, second = window.element_properties.x_spin, window.element_properties.y_spin
    first.setFocus()
    qtbot.waitUntil(first.hasFocus)
    second.setFocus()
    qtbot.wait(50)
    assert QApplication.focusWidget() in (second, second.lineEdit())


def test_leaving_field_for_panel_button_moves_focus_to_canvas(tmp_path: Path, qtbot: Any) -> None:
    _root, window, _service = make_window(tmp_path, qtbot)
    window.activateWindow()
    window.open_component("forest-card")
    _rectangle(window)
    field = window.element_properties.x_spin
    field.setFocus()
    qtbot.waitUntil(field.hasFocus)
    window.element_properties.lock_button.setFocus()
    qtbot.waitUntil(window.active_tab.canvas.hasFocus)
