"""Behaviour checks for stage-four visual editing."""

from pathlib import Path
import shutil

from PySide6.QtCore import QMimeData, QPointF, QTimer, Qt
from PySide6.QtGui import QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QApplication, QMessageBox

from componentpress.bootstrap import project_service
from componentpress.domain.component import ComponentDefinition, SizeMM
from componentpress.domain.nodes import GroupNode, HtmlNode, ImageNode, ShapeNode
from componentpress.i18n import language, set_language
from componentpress.domain.tree import (
    TreeOperationError,
    add_node,
    duplicate_nodes,
    drop_nodes,
    group_nodes,
    locations,
    move_nodes,
    place_nodes,
    reparent_nodes,
    ungroup_node,
    update_node,
)
from componentpress.editor.controllers import ProjectController
from componentpress.editor.main_window import MainWindow
from componentpress.editor.qt_models import ID_ROLE, LayerTreeView
from componentpress.project_io.repository import FileProjectRepository
from componentpress.project_io.yaml_codec import dump_yaml, parse_component, update_tree
from componentpress.rendering import render_component


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "demo-game"


def simple_component() -> ComponentDefinition:
    return ComponentDefinition(
        schema_version=10,
        id="card",
        name="Карта",
        size_mm=SizeMM(width=63, height=88),
        elements=(
            ImageNode(id="back", name="Фон", type="image", x_mm=5, y_mm=6, width_mm=20, height_mm=20, source="assets/images/a.png"),
            HtmlNode(id="front", name="Текст", type="html", x_mm=10, y_mm=12, width_mm=30, height_mm=10, font_family="Arial", font_size_pt=10, html="<p>Текст</p>"),
            HtmlNode(id="other", name="Другой", type="html", x_mm=1, y_mm=2, width_mm=10, height_mm=5, font_family="Arial", font_size_pt=8, html="x"),
        ),
    )


def test_grouping_rejects_a_single_node() -> None:
    try:
        group_nodes(simple_component(), ("back",), "group", "Group")
    except TreeOperationError:
        return
    raise AssertionError("grouping one node must be rejected")


def test_group_ungroup_move_and_reparent_preserve_global_geometry() -> None:
    component = simple_component()
    grouped = group_nodes(component, ("back", "front"), "pair", "Пара")
    index = locations(grouped)
    assert index["back"].global_x == 5
    assert index["back"].global_y == 6
    assert index["front"].global_x == 10
    assert index["front"].global_y == 12
    assert [node.id for node in grouped.elements] == ["pair", "other"]
    moved = move_nodes(grouped, ("pair",), 7, -2)
    moved_index = locations(moved)
    assert (moved_index["back"].global_x, moved_index["back"].global_y) == (12, 4)
    child_moved = move_nodes(moved, ("front",), 1, 3)
    assert locations(child_moved)["back"].global_x == 12
    assert locations(child_moved)["front"].global_x == 18
    root_again = reparent_nodes(child_moved, ("front",), None)
    assert locations(root_again)["front"].global_x == 18
    assert locations(root_again)["front"].global_y == 13
    ungrouped = ungroup_node(root_again, "pair")
    assert locations(ungrouped)["back"].global_x == 12
    assert all(not isinstance(node, GroupNode) for node in ungrouped.elements)


def test_layer_drop_changes_storage_order_used_by_painter() -> None:
    component = simple_component()
    changed = place_nodes(component, ("back",), "other")
    assert [node.id for node in changed.elements] == ["front", "back", "other"]


def test_duplicate_nodes_copy_subtrees_to_front_with_fresh_ids_and_positions() -> None:
    component = simple_component()
    grouped = group_nodes(component, ("back", "front"), "pair", "Пара")
    generated: set[str] = set()

    def new_id(node, _name):
        value = f"copy-{node.id}"
        assert value not in generated
        generated.add(value)
        return value

    duplicate = duplicate_nodes(grouped, ("other", "pair"), new_id, lambda _node: None)
    index = locations(duplicate)
    assert [node.id for node in duplicate.elements] == ["pair", "other", "copy-pair", "copy-other"]
    assert [node.id for node in duplicate.elements[-2:]] == ["copy-pair", "copy-other"]
    assert index["copy-pair"].parent_id is None
    assert index["copy-back"].parent_id == "copy-pair"
    assert index["copy-front"].parent_id == "copy-pair"
    assert (index["copy-back"].global_x, index["copy-back"].global_y) == (5, 6)
    assert (index["copy-front"].global_x, index["copy-front"].global_y) == (10, 12)
    assert duplicate.elements[-2].name == "Пара"


def test_duplicate_nodes_reject_locked_selection() -> None:
    component = simple_component().model_copy(update={
        "elements": (simple_component().elements[0].model_copy(update={"locked": True}), *simple_component().elements[1:]),
    })
    try:
        duplicate_nodes(component, ("back",), lambda *_: "copy", lambda _node: None)
    except ValueError as error:
        assert "заблокирован" in str(error)
    else:
        raise AssertionError("locked nodes must not be duplicated")


def test_drop_into_group_preserves_world_position_and_sibling_drop_sets_order() -> None:
    component = simple_component()
    grouped = group_nodes(component, ("back", "front"), "pair", "Пара")
    moved = drop_nodes(grouped, ("other",), "pair")
    index = locations(moved)
    assert index["other"].parent_id == "pair"
    assert (index["other"].global_x, index["other"].global_y) == (1, 2)

    below = drop_nodes(component, ("back",), None, "other", before=True)
    above = drop_nodes(component, ("back",), None, "other", before=False)
    assert [node.id for node in below.elements] == ["front", "back", "other"]
    assert [node.id for node in above.elements] == ["front", "other", "back"]


def test_grouping_keeps_comments_attached_to_moved_nodes(tmp_path: Path) -> None:
    path = tmp_path / "card.yaml"
    text = """schema_version: 10
id: card
name: Card
size_mm: {width: 63, height: 88}
elements:
  # comment for back
  - id: back
    name: Back
    type: image
    x_mm: 5
    y_mm: 6
    width_mm: 20
    height_mm: 20
    source:
      mode: manual
      path: assets/images/a.png
  # comment for front
  - id: front
    name: Front
    type: html
    x_mm: 10
    y_mm: 12
    width_mm: 30
    height_mm: 10
    font_family: Arial
    font_size_pt: 10
    content:
      mode: manual
      html: text
"""
    model, tree = parse_component(text, path)
    grouped = group_nodes(model, ("back", "front"), "pair", "Pair")
    update_tree(tree, grouped)
    saved = dump_yaml(tree)
    reparsed, _ = parse_component(saved, path)
    assert isinstance(reparsed.elements[0], GroupNode)
    grouped_text = saved.split("children:", 1)[1]
    assert grouped_text.index("# comment for back") < grouped_text.index("- id: back")
    assert grouped_text.index("# comment for front") < grouped_text.index("- id: front")
    assert [node.id for node in reparsed.elements[0].children] == ["back", "front"]


def test_added_nodes_get_yaml_blank_lines_without_losing_comments_or_html() -> None:
    path = EXAMPLE / "components" / "forest-card.yaml"
    text = path.read_text(encoding="utf-8")
    model, tree = parse_component(text, path)
    added = ShapeNode(
        id="new-rectangle", name="Прямоугольник 1", type="rectangle",
        x_mm=1, y_mm=1, width_mm=8, height_mm=5,
    )
    updated = add_node(model, added)
    update_tree(tree, updated)
    saved = dump_yaml(tree)
    assert "\n\n- id: new-rectangle" in saved
    assert "# Статический макет с вложенной группой" in saved
    assert "{{ vars[\"edition\"] }}" in saved

    reparsed, same_tree = parse_component(saved, path)
    update_tree(same_tree, reparsed)
    assert dump_yaml(same_tree) == saved


def editor(tmp_path: Path, qtbot, monkeypatch) -> tuple[MainWindow, Path]:
    root = tmp_path / "Визуальный проект"
    shutil.copytree(EXAMPLE, root)
    service = project_service()
    window = MainWindow(ProjectController(service))
    monkeypatch.setattr(window, "_ask_unsaved_choice", lambda *_args: QMessageBox.StandardButton.Discard)
    window.load_session(service.open_session(root))
    qtbot.addWidget(window)
    window.show()
    tab = window.open_component("forest-card")
    assert tab is not None
    qtbot.waitUntil(lambda: tab.displayed_generation == tab.preview_generation, timeout=15000)
    return window, root


def test_gui_add_group_undo_redo_save_and_export(tmp_path: Path, qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Discard))
    window, root = editor(tmp_path, qtbot, monkeypatch)
    assert window.add_html("<p>Новый текст</p>", 2, 3, node_id="new-title")
    assert window.add_image("assets/images/leaf.png", 8, 9, node_id="new-art")
    assert window.session is not None and window.active_tab is not None
    model = window.session.documents["forest-card"].model
    assert locations(model)["new-title"].node.width_mm == 40
    assert window.active_tab.undo_stack.count() == 2

    window._set_selection(("new-title", "new-art"), source="tree")
    assert window.group_selected("new-group", "Новая группа")
    grouped = window.session.documents["forest-card"].model
    assert locations(grouped)["new-title"].global_x == 2
    assert window.active_tab.undo_stack.count() == 3
    assert window._index_for_id("new-group").isValid()
    window._set_selection(("new-group",), source="tree")
    group_before = locations(grouped)["new-group"].node
    window._move_selected(("new-group",), 3.0, 4.0)
    moved = window.session.documents["forest-card"].model
    group_after = locations(moved)["new-group"].node
    assert (group_after.x_mm, group_after.y_mm) == (group_before.x_mm + 3, group_before.y_mm + 4)
    group_overlay = window.active_tab.canvas._overlays["new-group"]
    title_overlay = window.active_tab.canvas._overlays["new-title"]
    assert window.active_tab.canvas._overlay_at(title_overlay.sceneBoundingRect().center()) is group_overlay
    window.undo_group.undo()
    assert locations(window.session.documents["forest-card"].model)["new-group"].node.x_mm == group_before.x_mm
    window.undo_group.undo()
    assert "new-group" not in locations(window.session.documents["forest-card"].model)
    window.undo_group.redo()
    window.undo_group.redo()
    assert "new-group" in locations(window.session.documents["forest-card"].model)

    assert window.save_active()
    reopened = FileProjectRepository().open(root)
    assert "new-group" in locations(reopened.documents["forest-card"].model)
    assert "# Статический макет с вложенной группой" in (root / "components/forest-card.yaml").read_text(encoding="utf-8")
    output = tmp_path / "visual.png"
    render_component(reopened, "forest-card", output, dpi=96)
    image = QImage(str(output))
    assert not image.isNull()
    # Export contains only the renderer output; editor overlays live in a separate scene layer.
    assert image.size().width() == 238


def test_default_names_reuse_freed_numbers_and_renumber_duplicate_subtrees(tmp_path: Path, qtbot, monkeypatch) -> None:
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *args: warnings.append(args)))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Discard))
    previous = language()
    set_language("ru")
    try:
        window, _root = editor(tmp_path, qtbot, monkeypatch)
        window._draw_element("rectangle", 1, 1, 8, 6)
        window._draw_element("rectangle", 2, 2, 9, 7)
        assert not warnings, warnings
        model = window.session.documents["forest-card"].model
        rectangles = [node for node in model.elements if node.type == "rectangle"]
        assert [node.name for node in rectangles] == ["Прямоугольник 1", "Прямоугольник 2"]
        window._apply_tree("Переименовать", update_node, rectangles[1].id, name="Фигура")
        window._draw_element("rectangle", 3, 3, 10, 8)
        model = window.session.documents["forest-card"].model
        rectangles = [node for node in model.elements if node.type == "rectangle"]
        assert [node.name for node in rectangles] == ["Прямоугольник 1", "Фигура", "Прямоугольник 2"]

        window._set_selection((rectangles[0].id, rectangles[2].id), source="tree")
        assert window.duplicate_selected()
        model = window.session.documents["forest-card"].model
        clones = [node for node in model.elements if node.id not in {item.id for item in rectangles} and node.type == "rectangle"]
        assert [node.name for node in clones] == ["Прямоугольник 3", "Прямоугольник 4"]
        clone_ids = tuple(node.id for node in clones)
        window.undo_group.undo()
        window.undo_group.redo()
        assert tuple(node.id for node in window.session.documents["forest-card"].model.elements if node.id in clone_ids) == clone_ids
        assert [locations(window.session.documents["forest-card"].model)[node_id].node.name for node_id in clone_ids] == ["Прямоугольник 3", "Прямоугольник 4"]

        window._set_selection((rectangles[0].id, rectangles[1].id), source="tree")
        assert window.group_selected("default-group", "Группа 1")
        window._set_selection(("default-group",), source="tree")
        assert window.duplicate_selected()
        copied_group = locations(window.session.documents["forest-card"].model)[window._selected_ids()[0]].node
        assert copied_group.name == "Группа 2"
        assert [child.name for child in copied_group.children] == ["Прямоугольник 5", "Фигура"]
    finally:
        set_language(previous)


def test_right_click_on_selected_layer_keeps_multiselection_and_shows_actions(tmp_path: Path, qtbot, monkeypatch) -> None:
    window, _root = editor(tmp_path, qtbot, monkeypatch)
    captured = []
    def close_menu():
        menu = QApplication.activePopupWidget()
        if menu is not None:
            captured.append(([action.text() for action in menu.actions()], window._selected_ids()))
            menu.close()

    window._set_selection(("heading", "caption"), source="tree")
    index = window._index_for_id("heading")
    point = window.element_tree.visualRect(index).center()
    QTimer.singleShot(0, close_menu)
    QTest.mouseClick(window.element_tree.viewport(), Qt.MouseButton.RightButton, pos=point)
    actions, selected = captured[-1]
    assert selected == ("heading", "caption")
    assert actions == ["Дублировать", "Удалить", "Сгруппировать"]

    canvas = window.active_tab.canvas
    window._set_selection(("heading", "caption"), source="tree")
    overlay = canvas._overlays["heading"]
    point = canvas.mapFromScene(overlay.sceneBoundingRect().center())
    QTimer.singleShot(0, close_menu)
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.RightButton, pos=point)
    assert captured[-1][1] == ("heading", "caption")

    group_index = window._index_for_id("text-group")
    group_point = window.element_tree.visualRect(group_index).center()
    QTimer.singleShot(0, close_menu)
    QTest.mouseClick(window.element_tree.viewport(), Qt.MouseButton.RightButton, pos=group_point)
    assert captured[-1] == (["Дублировать", "Удалить", "Разгруппировать"], ("text-group",))


def test_tree_and_canvas_selection_stay_synchronised(tmp_path: Path, qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Discard))
    window, _root = editor(tmp_path, qtbot, monkeypatch)
    heading = window._index_for_id("heading")
    window.element_tree.selectionModel().select(
        heading,
        window.element_tree.selectionModel().SelectionFlag.ClearAndSelect
        | window.element_tree.selectionModel().SelectionFlag.Rows,
    )
    assert window.active_tab is not None
    assert window.active_tab.canvas.selected_ids == ("heading",)
    window.active_tab.canvas.select_ids(("caption",))
    window.active_tab.canvas.selectionChanged.emit(("caption",))
    selected = [index.data(ID_ROLE) for index in window.element_tree.selectionModel().selectedRows(0)]
    assert selected == ["caption"]
    assert window.element_properties.html_edit.toPlainText().startswith("<p>")


def test_layer_tree_uses_non_destructive_drop_mode(tmp_path: Path, qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Discard))
    window, _root = editor(tmp_path, qtbot, monkeypatch)
    assert window.element_tree.dragDropMode() == QAbstractItemView.DragDropMode.DragDrop
    assert window.element_tree.defaultDropAction() == Qt.DropAction.CopyAction
    before = locations(window.session.documents["forest-card"].model)
    source = window._index_for_id("leaf-art")
    target = window._index_for_id("text-group")
    window.element_tree.selectionModel().select(
        source,
        window.element_tree.selectionModel().SelectionFlag.ClearAndSelect
        | window.element_tree.selectionModel().SelectionFlag.Rows,
    )
    target_center = window.element_tree.visualRect(target).center()
    monkeypatch.setattr(
        window.element_tree,
        "dropIndicatorPosition",
        lambda: LayerTreeView.DropIndicatorPosition.OnItem,
    )
    event = QDropEvent(
        QPointF(target_center),
        Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
        QMimeData(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.element_tree.dropEvent(event)
    # The presentation model is never edited by Qt itself during the drop.
    assert window._index_for_id("leaf-art").isValid()
    qtbot.wait(1)
    after = locations(window.session.documents["forest-card"].model)
    assert after["leaf-art"].parent_id == "text-group"
    assert (after["leaf-art"].global_x, after["leaf-art"].global_y) == (
        before["leaf-art"].global_x,
        before["leaf-art"].global_y,
    )
    assert window._index_for_id("leaf-art").isValid()
    assert window.active_tab.undo_stack.canUndo()
    window.active_tab.undo_stack.undo()
    assert locations(window.session.documents["forest-card"].model)["leaf-art"].parent_id == before["leaf-art"].parent_id
    window.active_tab.undo_stack.redo()
    assert locations(window.session.documents["forest-card"].model)["leaf-art"].parent_id == "text-group"


def test_deferred_layer_drop_is_discarded_after_switching_models(tmp_path: Path, qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Discard))
    window, _root = editor(tmp_path, qtbot, monkeypatch)
    tab = window.active_tab
    assert tab is not None
    original = window.session.documents[tab.component_id].model
    assert window.add_component("second", "Вторая карта")
    second_tab = window.active_tab
    assert second_tab is not None
    window.controller.update_component("second", elements=original.elements)
    window.tabs.setCurrentWidget(tab)
    source = window._index_for_id("leaf-art")
    target = window._index_for_id("text-group")
    window.element_tree.selectionModel().select(
        source,
        window.element_tree.selectionModel().SelectionFlag.ClearAndSelect
        | window.element_tree.selectionModel().SelectionFlag.Rows,
    )
    monkeypatch.setattr(
        window.element_tree,
        "dropIndicatorPosition",
        lambda: LayerTreeView.DropIndicatorPosition.OnItem,
    )
    center = window.element_tree.visualRect(target).center()
    event = QDropEvent(
        QPointF(center), Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
        QMimeData(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    )
    before_original = window.session.documents[tab.component_id].model
    before_second = window.session.documents[second_tab.component_id].model
    history_index = tab.undo_stack.index()
    window.element_tree.dropEvent(event)
    window.tabs.setCurrentWidget(second_tab)
    qtbot.wait(1)
    assert window.session.documents[tab.component_id].model == before_original
    assert window.session.documents[second_tab.component_id].model == before_second
    assert tab.undo_stack.index() == history_index


def test_drop_outside_group_moves_element_to_root(tmp_path: Path, qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Discard))
    window, _root = editor(tmp_path, qtbot, monkeypatch)
    tab = window.active_tab
    assert tab is not None
    component = window.session.documents[tab.component_id].model
    source_id = "caption"
    assert locations(component)[source_id].parent_id is not None
    source = window._index_for_id(source_id)
    window.element_tree.selectionModel().select(
        source,
        window.element_tree.selectionModel().SelectionFlag.ClearAndSelect
        | window.element_tree.selectionModel().SelectionFlag.Rows,
    )
    monkeypatch.setattr(
        window.element_tree,
        "dropIndicatorPosition",
        lambda: LayerTreeView.DropIndicatorPosition.OnViewport,
    )
    event = QDropEvent(
        QPointF(-5, -5), Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
        QMimeData(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    )
    window.element_tree.dropEvent(event)
    qtbot.wait(1)
    assert locations(window.session.documents[tab.component_id].model)[source_id].parent_id is None


def test_one_shot_tool_is_cancelled_by_escape_and_tab_switch(tmp_path: Path, qtbot, monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *args, **kwargs: QMessageBox.StandardButton.Discard))
    window, _root = editor(tmp_path, qtbot, monkeypatch)
    first = window.active_tab
    assert first is not None
    window._begin_tool("image")
    assert first.canvas.active_tool == "image"
    qtbot.keyClick(first.canvas, Qt.Key.Key_Escape)
    assert first.canvas.active_tool is None
    window._begin_tool("image")
    qtbot.mouseClick(window.element_tree.viewport(), Qt.MouseButton.LeftButton)
    assert first.canvas.active_tool is None
    assert window.add_component("second", "Вторая карта")
    second = window.active_tab
    assert second is not None
    window.tabs.setCurrentWidget(first)
    window._begin_tool("html")
    window.tabs.setCurrentWidget(second)
    assert first.canvas.active_tool is None
