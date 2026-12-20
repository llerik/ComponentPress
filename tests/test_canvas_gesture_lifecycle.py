import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage

from componentpress.domain.component import ComponentDefinition, SizeMM
from componentpress.domain.geometry import local_bounds
from componentpress.domain.nodes import GroupNode, HtmlNode, ImageNode, LineNode, ShapeNode
from componentpress.domain.tree import locations, resize_node
from componentpress.editor.canvas import ComponentCanvas


ANCHORS = tuple((x, y) for x in (0.0, 0.5, 1.0) for y in (0.0, 0.5, 1.0))


def _world_anchor(component, node_id, anchor):
    location = locations(component)[node_id]
    left, top, width, height = local_bounds(location.node)
    return location.world.point(left + width * anchor[0], top + height * anchor[1])


@pytest.mark.parametrize("anchor", ANCHORS)
def test_positioned_resize_keeps_world_anchor_with_shear(anchor):
    shape = ShapeNode(
        id="shape", name="Shape", type="rectangle", x_mm=10, y_mm=12,
        width_mm=8, height_mm=6,
        transform={"m11": 1.5, "m12": 0.4, "m21": 0.2, "m22": 1.2},
    )
    component = ComponentDefinition(
        schema_version=11, id="card", name="Card", size_mm=SizeMM(width=100, height=100),
        elements=(shape,),
    )

    resized = resize_node(component, "shape", 20, 14, anchor)

    assert _world_anchor(resized, "shape", anchor) == pytest.approx(_world_anchor(component, "shape", anchor))


@pytest.mark.parametrize("dx,dy", [(-10, 4), (10, -4), (-10, 0), (0, -10)])
@pytest.mark.parametrize("anchor", ANCHORS)
def test_line_resize_keeps_world_anchor_and_signed_direction(dx, dy, anchor):
    line = LineNode(
        id="line", name="Line", type="line", x_mm=10, y_mm=12,
        dx_mm=dx, dy_mm=dy,
        transform={"m11": 1.5, "m12": 0.4, "m21": 0.2, "m22": 1.2},
    )
    component = ComponentDefinition(
        schema_version=11, id="card", name="Card", size_mm=SizeMM(width=100, height=100),
        elements=(line,),
    )

    resized = resize_node(component, "line", 20, 8, anchor)
    result = locations(resized)["line"].node

    assert _world_anchor(resized, "line", anchor) == pytest.approx(_world_anchor(component, "line", anchor))
    assert result.dx_mm * dx >= 0
    assert result.dy_mm * dy >= 0 if dy else result.dy_mm >= 0
    assert abs(result.dx_mm) + abs(result.dy_mm) > 0


@pytest.mark.parametrize("anchor", ANCHORS)
def test_group_resize_keeps_world_anchor_with_shear(anchor):
    shape = ShapeNode(
        id="shape", name="Shape", type="rectangle", x_mm=1, y_mm=2,
        width_mm=8, height_mm=6,
    )
    group = GroupNode(
        id="group", name="Group", type="group", x_mm=10, y_mm=12,
        frame={"x_mm": 1, "y_mm": 2, "width_mm": 8, "height_mm": 6},
        transform={"m11": 1.5, "m12": 0.4, "m21": 0.2, "m22": 1.2},
        children=(shape,),
    )
    component = ComponentDefinition(
        schema_version=11, id="card", name="Card", size_mm=SizeMM(width=100, height=100),
        elements=(group,),
    )

    resized = resize_node(component, "group", 20, 14, anchor)

    assert _world_anchor(resized, "group", anchor) == pytest.approx(_world_anchor(component, "group", anchor))


def _canvas(qtbot, node=None):
    node = node or ShapeNode(
        id="shape", name="Shape", type="rectangle", x_mm=20, y_mm=20, width_mm=20, height_mm=20,
    )
    component = ComponentDefinition(
        schema_version=11, id="card", name="Card", size_mm=SizeMM(width=100, height=100),
        elements=(node,),
    )
    canvas = ComponentCanvas()
    qtbot.addWidget(canvas)
    canvas.resize(600, 500)
    canvas.show()
    image = QImage(1000, 1000, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    canvas.set_document(image, component, selected=(node.id,))
    return canvas, component


@pytest.mark.parametrize("node", [
    ImageNode(id="image", name="Image", type="image", x_mm=20, y_mm=20, width_mm=20, height_mm=20, source="assets/image.png"),
    HtmlNode(id="html", name="HTML", type="html", x_mm=20, y_mm=20, width_mm=20, height_mm=20,
             font_family="Arial", font_size_pt=10, html="Text"),
], ids=("image", "html"))
def test_drag_emits_move_request_with_document_context(qtbot, node):
    canvas, component = _canvas(qtbot, node)
    token = ("document", component.id)
    canvas.set_component_model(component, (node.id,), context=token)
    requests = []
    canvas.moveRequested.connect(lambda *args: requests.append((args, canvas.dispatch_context)))
    start = canvas.mapFromScene(canvas._overlays[node.id].sceneBoundingRect().center())
    qtbot.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(canvas.viewport(), pos=start + QPoint(15, 0))
    qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start + QPoint(15, 0))

    assert len(requests) == 1
    assert len(requests[0][0]) == 3
    assert requests[0][0][0] == (node.id,)
    assert requests[0][1] == token


def _start_move(qtbot, canvas):
    center = canvas._overlays["shape"].sceneBoundingRect().center().toPoint()
    start = canvas.mapFromScene(center)
    qtbot.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(canvas.viewport(), pos=start + QPoint(15, 0))
    assert canvas.gesture_active
    return start + QPoint(15, 0)


def test_external_model_revision_cancels_uncommitted_move(qtbot):
    canvas, component = _canvas(qtbot)
    requests = []
    canvas.moveRequested.connect(lambda *args: requests.append(args))
    release_at = _start_move(qtbot, canvas)
    changed = component.model_copy(update={
        "elements": (component.elements[0].model_copy(update={"locked": True}),),
    })

    canvas.set_component_model(changed, ("shape",))
    qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=release_at)

    assert requests == []
    assert canvas._component == changed
    assert not canvas.gesture_active


def test_escape_cancels_move_and_restores_overlay(qtbot):
    canvas, _component = _canvas(qtbot)
    requests = []
    canvas.moveRequested.connect(lambda *args: requests.append(args))
    original = canvas._overlays["shape"].pos()
    release_at = _start_move(qtbot, canvas)

    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=release_at)

    assert requests == []
    assert canvas._overlays["shape"].pos() == original
    assert not canvas.gesture_active


def test_escape_cancels_draw_preview(qtbot):
    canvas, _component = _canvas(qtbot)
    requests = []
    canvas.drawRequested.connect(lambda *args: requests.append(args))
    canvas.set_tool("rectangle")
    start = canvas.mapFromScene(canvas._pixmap_item.sceneBoundingRect().topLeft() + QPoint(30, 30))
    end = start + QPoint(40, 40)
    qtbot.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(canvas.viewport(), pos=end)
    assert canvas.gesture_active

    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=end)

    assert requests == []
    assert canvas.active_tool is None
    assert not canvas.gesture_active


def test_releasing_preview_cancels_uncommitted_move_and_late_release(qtbot):
    canvas, _component = _canvas(qtbot)
    requests = []
    canvas.moveRequested.connect(lambda *args: requests.append(args))
    release_at = _start_move(qtbot, canvas)

    canvas.release_preview()
    qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=release_at)

    assert requests == []
    assert not canvas.gesture_active


def _mouse(canvas, kind, pos, modifiers=Qt.KeyboardModifier.NoModifier):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    button = Qt.MouseButton.LeftButton
    buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    event_button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else button
    local = QPointF(pos)
    event = QMouseEvent(kind, local, canvas.viewport().mapToGlobal(local), event_button, buttons, modifiers)
    QApplication.sendEvent(canvas.viewport(), event)


def _drag(canvas, start, end, modifiers=Qt.KeyboardModifier.NoModifier):
    from PySide6.QtCore import QEvent

    _mouse(canvas, QEvent.Type.MouseButtonPress, start, modifiers)
    _mouse(canvas, QEvent.Type.MouseMove, end, modifiers)
    _mouse(canvas, QEvent.Type.MouseButtonRelease, end, modifiers)


def _two_shapes(qtbot):
    second = ShapeNode(id="second", name="Second", type="rectangle", x_mm=60, y_mm=60, width_mm=20, height_mm=20)
    canvas, component = _canvas(qtbot)
    component = component.model_copy(update={"elements": (*component.elements, second)})
    canvas.set_component_model(component, ("shape",), context="doc")
    return canvas


def _center(canvas, node_id):
    return canvas.mapFromScene(canvas._overlays[node_id].sceneBoundingRect().center())


def test_shift_click_toggles_canvas_selection_without_starting_move(qtbot):
    canvas = _two_shapes(qtbot)
    moves = []
    canvas.moveRequested.connect(lambda *args: moves.append(args))
    shift = Qt.KeyboardModifier.ShiftModifier
    _drag(canvas, _center(canvas, "second"), _center(canvas, "second"), shift)
    assert set(canvas.selected_ids) == {"shape", "second"}
    _drag(canvas, _center(canvas, "second"), _center(canvas, "second") + QPoint(20, 0), shift)
    assert canvas.selected_ids == ("shape",)
    assert not moves and not canvas.gesture_active


def test_ctrl_click_selects_like_plain_click(qtbot):
    canvas = _two_shapes(qtbot)
    _drag(canvas, _center(canvas, "second"), _center(canvas, "second"), Qt.KeyboardModifier.ControlModifier)
    assert canvas.selected_ids == ("second",)


def test_ctrl_drag_moves_along_dominant_axis_only(qtbot):
    canvas, _component = _canvas(qtbot)
    moves = []
    canvas.moveRequested.connect(lambda *args: moves.append(args))
    start = _center(canvas, "shape")
    _drag(canvas, start, start + QPoint(30, 8), Qt.KeyboardModifier.ControlModifier)
    assert len(moves) == 1
    _ids, dx, dy = moves[0]
    assert dx > 0 and dy == 0


def test_ctrl_corner_resize_keeps_proportions(qtbot):
    canvas, _component = _canvas(qtbot)
    resizes = []
    canvas.resizeRequested.connect(lambda *args: resizes.append(args))
    overlay = canvas._overlays["shape"]
    corner = canvas.mapFromScene(overlay.mapToScene(overlay.rect().bottomRight()))
    _drag(canvas, corner, corner + QPoint(40, 5), Qt.KeyboardModifier.ControlModifier)
    assert len(resizes) == 1
    _node, width, height, anchor_x, anchor_y = resizes[0]
    assert width == pytest.approx(height, rel=1e-3) and width > 20
    assert (anchor_x, anchor_y) == (0.0, 0.0)


def test_ctrl_line_resize_keeps_direction_ratio():
    from componentpress.editor.canvas.view import _proportional_line

    line = LineNode(id="line", name="Line", type="line", x_mm=0, y_mm=0, dx_mm=10, dy_mm=-5)
    width, height = _proportional_line(line, 30, 6)
    assert (width, height) == pytest.approx((30, 15))
    flat = LineNode(id="flat", name="Flat", type="line", x_mm=0, y_mm=0, dx_mm=10, dy_mm=0)
    assert _proportional_line(flat, 30, 0) == (30, 0)


def test_clearing_document_with_selected_overlay_is_quiet(qtbot):
    canvas, _component = _canvas(qtbot)
    assert canvas.selected_ids == ("shape",)
    emitted: list[tuple[str, ...]] = []
    canvas.selectionChanged.connect(emitted.append)
    canvas.clear_document()
    assert emitted == [()]
    assert canvas.selected_ids == ()
