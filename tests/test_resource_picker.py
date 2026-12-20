from typing import Any
from pathlib import Path
from types import SimpleNamespace
import shutil

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QPixmap, QWheelEvent
from PySide6.QtWidgets import QApplication, QDialog, QListWidget

from componentpress.editor import dialogs
from componentpress.editor import main_window
from componentpress.editor.main_window import MainWindow
from componentpress.i18n import set_language
from componentpress.project_io.repository import FileProjectRepository
from componentpress.domain.project import ProjectDefinition
from componentpress.domain.project import IconDefinition


@pytest.mark.parametrize("language", ("ru", "en"))
def test_picker_selects_existing_image_and_double_click_matches_ok(tmp_path: Path, qtbot, language: str) -> None:
    set_language(language)
    root = tmp_path / "project"
    image_path = root / "assets" / "images" / "card.png"
    image_path.parent.mkdir(parents=True)
    assert QImage(2, 2, QImage.Format.Format_RGB32).save(str(image_path))
    for double_click in (False, True):
        picker = dialogs.ResourcePickerDialog(root, lambda *_: "")
        qtbot.addWidget(picker)
        index = picker.images.model().index(0, 0)
        picker.images.setCurrentIndex(index)
        if double_click:
            picker.images.itemDoubleClicked.emit(picker.images.item(0))
        else:
            picker._accept_selection()
        assert picker.result() == QDialog.DialogCode.Accepted
        assert picker.selected_path == "assets/images/card.png"
        picker.close()


def test_picker_import_cancel_success_and_error_do_not_leak_partial_selection(tmp_path: Path, qtbot, monkeypatch) -> None:
    root = tmp_path / "project"
    source = tmp_path / "source.png"
    calls = []
    picker = dialogs.ResourcePickerDialog(root, lambda paths: calls.append(paths) or ("assets/images/new.png", "assets/images/other.png"))
    qtbot.addWidget(picker)
    monkeypatch.setattr(dialogs.QFileDialog, "getOpenFileNames", lambda *args: ([], ""))
    picker._import()
    assert picker.result() == 0
    assert picker.selected_path == ""
    assert calls == []

    other = tmp_path / "other.png"
    monkeypatch.setattr(dialogs.QFileDialog, "getOpenFileNames", lambda *args: ([str(source), str(other)], ""))
    picker._import()
    assert calls == [(source, other)]
    assert picker.result() == QDialog.DialogCode.Accepted
    assert picker.selected_path == "assets/images/new.png"


def test_picker_shows_only_flat_registered_image_files(tmp_path: Path, qtbot, monkeypatch) -> None:
    root = tmp_path / "project"
    directory = root / "assets" / "images" / "nested"
    directory.mkdir(parents=True)
    picker = dialogs.ResourcePickerDialog(root, lambda *_: "")
    qtbot.addWidget(picker)
    notices = []
    monkeypatch.setattr(dialogs.QMessageBox, "information", lambda *args: notices.append(args[-1]))
    picker._accept_selection()
    assert picker.result() == 0
    assert picker.selected_path == ""
    assert picker.images.count() == 0


def test_picker_import_error_keeps_dialog_open_and_manager_still_constructs(tmp_path: Path, qtbot, monkeypatch) -> None:
    picker = dialogs.ResourcePickerDialog(tmp_path / "project", lambda *_: (_ for _ in ()).throw(ValueError("import failed")))
    project = ProjectDefinition(schema_version=11, id="game", name="Game", version="1.0")
    manager = dialogs.ImageManagerDialog(tmp_path / "project", project, lambda *_: "", lambda *_: None, lambda *_: None, lambda *_: None, lambda *_: None)
    qtbot.addWidget(picker)
    qtbot.addWidget(manager)
    monkeypatch.setattr(dialogs.QFileDialog, "getOpenFileNames", lambda *args: (["source.png"], ""))
    shown = []
    monkeypatch.setattr(dialogs.QMessageBox, "critical", lambda *args: shown.append(args[-1]))
    picker._import()
    assert picker.result() == 0
    assert picker.selected_path == ""
    assert shown == ["import failed"]
    assert manager.folderImportRequested is not None


def test_image_manager_reveals_properties_and_keys_for_selected_tile(tmp_path: Path, qtbot) -> None:
    root = tmp_path / "project"
    image_path = root / "assets" / "images" / "magic.png"
    image_path.parent.mkdir(parents=True)
    image = QImage(8, 8, QImage.Format.Format_ARGB32)
    image.fill(0xFFFF00FF)
    assert image.save(str(image_path), "PNG")
    project = ProjectDefinition(
        schema_version=11, id="game", name="Game", version="1.0",
        images=("assets/images/magic.png",),
        icons={"image_2": IconDefinition(path="assets/images/magic.png")},
    )
    manager = dialogs.ImageManagerDialog(root, project, lambda *_: "", lambda *_: None, lambda *_: None, lambda *_: None, lambda *_: None)
    qtbot.addWidget(manager)
    assert manager.images.count() == 1
    original_height = manager.details.height()
    manager.show()
    manager.images.setCurrentRow(0)
    assert manager.key_name.text() == "image_2"
    assert manager.key_name.isReadOnly()
    assert manager.keys is None
    assert manager.primary_key_button.text() == "Переименовать ключ…"
    qtbot.waitUntil(lambda: manager.dimensions.text() == "8 × 8 px", timeout=3000)
    assert manager.dimensions.text() == "8 × 8 px"

    manager.images.clearSelection()
    assert manager.details.height() == original_height
    assert manager.key_name.text() == ""
    manager.refresh()
    assert not manager.images.selectedItems()
    assert manager.details.height() == original_height
    manager.images.setCurrentRow(0)
    assert manager.key_name.text() == "image_2"
    assert manager.images.verticalScrollMode() == QListWidget.ScrollMode.ScrollPerPixel
    assert manager.images.verticalScrollBar().singleStep() == 20


def test_image_manager_searches_files_and_keys_without_reloading_tiles(tmp_path: Path, qtbot, monkeypatch) -> None:
    root = tmp_path / "project"
    image_dir = root / "assets" / "images"
    image_dir.mkdir(parents=True)
    for filename in ("card.png", "marker.png"):
        image = QImage(8, 8, QImage.Format.Format_ARGB32)
        image.fill(0xFF000000)
        assert image.save(str(image_dir / filename), "PNG")
    project = ProjectDefinition(
        schema_version=11, id="game", name="Game", version="1.0",
        images=("assets/images/card.png", "assets/images/marker.png"),
        icons={
            "card_face": IconDefinition(path="assets/images/card.png"),
            "old_card_face": IconDefinition(path="assets/images/card.png"),
        },
    )
    decoded = []
    read_thumbnail = dialogs._read_thumbnail
    monkeypatch.setattr(dialogs, "_read_thumbnail", lambda *args: decoded.append(args[0]) or read_thumbnail(*args))
    manager = dialogs.ImageManagerDialog(root, project, lambda *_: "", lambda *_: None,
                                         lambda *_: None, lambda *_: None, lambda *_: None)
    qtbot.addWidget(manager)
    manager.show()
    manager.images.setCurrentRow(0)
    qtbot.waitUntil(lambda: manager.primary_key_button.isEnabled(), timeout=3000)
    qtbot.waitUntil(lambda: len(manager._thumbnails) == 2, timeout=3000)
    item_identity = {path: id(item) for path, item in manager._items.items()}
    decoded_count = len(decoded)
    assert manager.images.currentItem().text().endswith("{card_face}")
    manager.search.setText("{old_card}")
    assert manager._visible_count == 1
    assert {path: id(item) for path, item in manager._items.items()} == item_identity
    assert len(decoded) == decoded_count
    assert not manager._items["assets/images/card.png"].isHidden()
    assert manager._items["assets/images/marker.png"].isHidden()
    manager.search.setText("missing")
    assert manager._visible_count == 0
    assert manager.empty_state.text() == "Изображения не найдены"
    assert manager.key_name.text() == ""
    manager.search.clear()
    manager.filter.setCurrentIndex(manager.filter.findData("unkeyed"))
    assert manager._visible_count == 1
    assert not manager._items["assets/images/marker.png"].isHidden()
    assert manager._items["assets/images/marker.png"].text().endswith("Без ключа")
    assert len(decoded) == decoded_count


def test_image_thumbnail_preview_preserves_transparency_on_checkerboard(qtbot) -> None:
    source = QImage(8, 8, QImage.Format.Format_ARGB32)
    source.fill(0x00000000)
    preview = dialogs.ImageManagerDialog._preview_pixmap(QPixmap.fromImage(source)).toImage()

    assert preview.pixelColor(0, 0).alpha() == 255
    assert preview.pixelColor(0, 0) != preview.pixelColor(12, 0)


def test_image_grid_wheel_moves_by_a_fraction_of_one_row(tmp_path: Path, qtbot) -> None:
    image_dir = tmp_path / "assets" / "images"
    image_dir.mkdir(parents=True)
    paths = tuple(f"assets/images/image-{index:03}.png" for index in range(60))
    for relative in paths:
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(0xFF000000)
        assert image.save(str(tmp_path / relative), "PNG")
    project = ProjectDefinition(schema_version=11, id="game", name="Game", version="1.0", images=paths)
    manager = dialogs.ImageManagerDialog(tmp_path, project, lambda *_: "", lambda *_: None,
                                         lambda *_: None, lambda *_: None, lambda *_: None)
    qtbot.addWidget(manager)
    manager.show()
    qtbot.waitUntil(lambda: manager.images.viewport().height() > 100, timeout=1000)
    bar = manager.images.verticalScrollBar()
    before = bar.value()
    position = manager.images.viewport().rect().center()
    event = QWheelEvent(QPointF(position), QPointF(manager.images.viewport().mapToGlobal(position)),
                        QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollUpdate, False)
    QApplication.sendEvent(manager.images.viewport(), event)
    qtbot.waitUntil(lambda: bar.value() > before, timeout=1000)
    assert 0 < bar.value() - before < manager.images.gridSize().height()


def test_key_filter_change_keeps_nearby_selection_and_visible_anchor(tmp_path: Path, qtbot) -> None:
    image_dir = tmp_path / "assets" / "images"
    image_dir.mkdir(parents=True)
    paths = tuple(f"assets/images/image-{index:03}.png" for index in range(60))
    for relative in paths:
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(0xFF000000)
        assert image.save(str(tmp_path / relative), "PNG")
    project = ProjectDefinition(schema_version=11, id="game", name="Game", version="1.0", images=paths)
    manager = dialogs.ImageManagerDialog(tmp_path, project, lambda *_: "", lambda *_: None,
                                         lambda *_: None, lambda *_: None, lambda *_: None)
    qtbot.addWidget(manager)
    manager.show()
    manager.filter.setCurrentIndex(manager.filter.findData("unkeyed"))
    manager.images.setCurrentRow(20)
    anchor = manager._first_visible_path()
    before = manager.images.visualItemRect(manager._items[anchor]).top()

    updated = project.model_copy(update={"icons": {"image_020": IconDefinition(path=paths[20])}})
    manager.refresh(updated, keep_neighbor=True)

    assert manager._selected_relative() == paths[21]
    assert manager.images.visualItemRect(manager._items[anchor]).top() == before


def test_typing_search_keeps_scroll_anchor_and_matching_selection(tmp_path: Path, qtbot) -> None:
    paths = tuple(f"assets/images/image-{index:03}.png" for index in range(120))
    project = ProjectDefinition(schema_version=11, id="game", name="Game", version="1.0", images=paths)
    manager = dialogs.ImageManagerDialog(tmp_path, project, lambda *_: "", lambda *_: None,
                                         lambda *_: None, lambda *_: None, lambda *_: None)
    qtbot.addWidget(manager)
    manager.show()
    manager.images.setCurrentRow(40)
    anchor = manager._first_visible_path()
    original_top = manager.images.visualItemRect(manager._items[anchor]).top()

    manager.search.setText("image-0")

    assert manager._selected_relative() == paths[40]
    assert manager.images.visualItemRect(manager._items[anchor]).top() == original_top


def test_key_dialog_keeps_input_open_for_duplicate_name(qtbot, monkeypatch) -> None:
    dialog = dialogs.ImageKeyDialog("new", existing_names=("used",))
    qtbot.addWidget(dialog)
    shown = []
    monkeypatch.setattr(dialogs.QMessageBox, "information", lambda *_args: shown.append(True))
    dialog.name.setText("USED")

    dialog._accept()

    assert dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.name.text() == "USED"
    assert shown == [True]


def test_adding_image_key_prefills_file_stem(tmp_path: Path, qtbot, monkeypatch) -> None:
    root = tmp_path / "project"
    image_path = root / "assets" / "images" / "card-face.png"
    image_path.parent.mkdir(parents=True)
    image = QImage(8, 8, QImage.Format.Format_ARGB32)
    image.fill(0xFFFFFFFF)
    assert image.save(str(image_path), "PNG")
    project = ProjectDefinition(schema_version=11, id="game", name="Game", version="1.0",
                                images=("assets/images/card-face.png",))
    created = []
    manager = dialogs.ImageManagerDialog(root, project, lambda *_: "", lambda *_: None,
                                         lambda name, path: created.append((name, path)), lambda *_: None,
                                         lambda *_: None)
    qtbot.addWidget(manager)
    manager.show()
    manager.images.setCurrentRow(0)
    qtbot.waitUntil(lambda: manager.primary_key_button.isEnabled(), timeout=3000)
    names = []

    class KeyDialog:
        def __init__(self, name, *_args, **_kwargs):
            names.append(name)
            self.name = SimpleNamespace(text=lambda: "card_face")

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogs, "ImageKeyDialog", KeyDialog)
    manager._save_key()
    assert names == ["card-face"]
    assert created == [("card_face", "assets/images/card-face.png")]


@pytest.mark.parametrize("language, title", (("ru", "Редактировать ключ изображения"), ("en", "Edit image key")))
def test_image_key_double_click_opens_populated_editor(tmp_path: Path, qtbot, monkeypatch, language: str, title: str) -> None:
    from componentpress.i18n import set_language

    set_language(language)
    root = tmp_path / "project"
    image_path = root / "assets" / "images" / "magic.png"
    image_path.parent.mkdir(parents=True)
    image = QImage(8, 8, QImage.Format.Format_ARGB32)
    image.fill(0xFFFF00FF)
    assert image.save(str(image_path), "PNG")
    project = ProjectDefinition(
        schema_version=11, id="game", name="Game", version="1.0",
        images=("assets/images/magic.png",),
        icons={
            "image_1": IconDefinition(path="assets/images/magic.png"),
            "image_2": IconDefinition(path="assets/images/magic.png"),
        },
    )
    updates = []
    manager = dialogs.ImageManagerDialog(
        root, project, lambda *_: "", lambda *_: None, lambda *_: None,
        lambda *args: updates.append(args), lambda *_: None,
    )
    qtbot.addWidget(manager)
    manager.show()
    manager.images.setCurrentRow(0)
    assert manager.aliases_button.isEnabled()
    alias_names = []

    def open_aliases(dialog):
        keys = dialog.findChild(QListWidget, "imageKeys")
        alias_names.extend(keys.item(row).text() for row in range(keys.count()))
        key = keys.item(0)
        monkeypatch.setattr(dialogs.ImageKeyDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)
        keys.itemDoubleClicked.emit(key)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", open_aliases)
    manager._show_aliases()
    assert alias_names == ["image_2"]
    assert updates == [("image_2", "image_2")]

    editor = dialogs.ImageKeyDialog("image_2", editing=True)
    qtbot.addWidget(editor)
    assert editor.windowTitle() == title
    assert editor.name.text() == "image_2"
@pytest.mark.parametrize("language", ("ru", "en"))
def test_image_and_html_add_dialogs_only_apply_accepted_picker_results(tmp_path: Path, qtbot, monkeypatch, language: str) -> None:
    from componentpress.i18n import set_language

    set_language(language)
    image = dialogs.ImageAddDialog(tmp_path, lambda *_: ())
    html = dialogs.HtmlAddDialog(tmp_path, lambda *_: ())
    qtbot.addWidget(image)
    qtbot.addWidget(html)
    image.source.setText("existing.png")
    original_html = html.html.toPlainText()
    monkeypatch.setattr(dialogs, "ResourcePickerDialog", lambda *_, **__: SimpleNamespace(
        selected_path="picked.png", exec=lambda: QDialog.DialogCode.Rejected,
    ))
    image._choose()
    html._insert_image()
    assert image.source.text() == "existing.png"
    assert html.html.toPlainText() == original_html

    monkeypatch.setattr(dialogs, "ResourcePickerDialog", lambda *_, **__: SimpleNamespace(
        selected_path="picked.png", exec=lambda: QDialog.DialogCode.Accepted,
    ))
    image._choose()
    assert image.source.text() == "picked.png"
    responses = iter(((24, True), (18, True), ("middle", True)))
    monkeypatch.setattr(dialogs.QInputDialog, "getInt", lambda *_args: next(responses))
    monkeypatch.setattr(dialogs.QInputDialog, "getItem", lambda *_args: next(responses))
    html._insert_image()
    assert 'src="picked.png" width="24" height="18" align="middle"' in html.html.toPlainText()


@pytest.mark.parametrize("language", ("ru", "en"))
def test_main_window_html_insert_uses_picker_path_and_updates_only_after_acceptance(
    tmp_path: Path, monkeypatch, language: str
) -> None:
    set_language(language)
    root = tmp_path / "project"
    shutil.copytree(
        Path(__file__).resolve().parents[1] / "examples" / "demo-game",
        root,
        ignore=shutil.ignore_patterns("output", "archive", ".componentpress"),
    )
    document = FileProjectRepository().open(root).documents["forest-card"]
    calls = []
    fake_window = SimpleNamespace(
        _selected_ids=lambda: ("heading",),
        _user_editing_allowed=lambda: True,
        session=SimpleNamespace(snapshot=SimpleNamespace(root=root, model=SimpleNamespace(images=())), documents={"forest-card": document}),
        active_tab=SimpleNamespace(component_id="forest-card"),
        element_properties=SimpleNamespace(
            insert_html_image=lambda *args: calls.append(args),
            html_edit=SimpleNamespace(toPlainText=lambda: "<img>"),
        ),
        _import_images=lambda *_args: (),
        _edit_selected_node=lambda *_args: None,
    )
    monkeypatch.setattr(main_window, "ResourcePickerDialog", lambda *_, **__: SimpleNamespace(
        selected_path="assets/images/picked.png", DialogCode=QDialog.DialogCode,
        exec=lambda: QDialog.DialogCode.Accepted,
    ))
    responses = iter(((32, True), (16, True), ("", True)))
    monkeypatch.setattr(main_window.QInputDialog, "getInt", lambda *_args: next(responses))
    monkeypatch.setattr(main_window.QInputDialog, "getItem", lambda *_args: next(responses))
    MainWindow.insert_html_image(fake_window)
    assert calls == [("assets/images/picked.png", 32, 16, "")]


def test_main_window_html_insert_cancel_preserves_html_and_history(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "project"
    shutil.copytree(
        Path(__file__).resolve().parents[1] / "examples" / "demo-game",
        root,
        ignore=shutil.ignore_patterns("output", "archive", ".componentpress"),
    )
    document = FileProjectRepository().open(root).documents["forest-card"]
    model = document.model
    original = (root / "components" / "forest-card.yaml").read_bytes()
    original_html = "original html"
    commits = []
    edits = []
    fake_window = SimpleNamespace(
        _selected_ids=lambda: ("heading",),
        _user_editing_allowed=lambda: True,
        session=SimpleNamespace(snapshot=SimpleNamespace(root=root, model=SimpleNamespace(images=())), documents={"forest-card": document}),
        active_tab=SimpleNamespace(component_id="forest-card"),
        element_properties=SimpleNamespace(
            insert_html_image=lambda *args: commits.append(args),
            html_edit=SimpleNamespace(toPlainText=lambda: original_html),
        ),
        _import_images=lambda *_args: (),
        _edit_selected_node=lambda *args: edits.append(args),
    )
    monkeypatch.setattr(main_window, "ResourcePickerDialog", lambda *_, **__: SimpleNamespace(
        selected_path="assets/images/unused.png", DialogCode=QDialog.DialogCode,
        exec=lambda: QDialog.DialogCode.Rejected,
    ))
    MainWindow.insert_html_image(fake_window)
    assert commits == []
    assert edits == []
    assert fake_window.element_properties.html_edit.toPlainText() == original_html
    assert document.model is model
    assert (root / "components" / "forest-card.yaml").read_bytes() == original


def test_image_manager_adds_every_selected_file_in_one_call(tmp_path: Path, qtbot: Any, monkeypatch: Any) -> None:
    project = ProjectDefinition(schema_version=11, id="game", name="Game", version="1.0")
    calls: list[tuple[Path, ...]] = []

    def importer(paths: tuple[Path, ...]) -> tuple[str, ...]:
        calls.append(paths)
        return ()

    manager = dialogs.ImageManagerDialog(tmp_path, project, importer, lambda *_: None,
                                         lambda *_: None, lambda *_: None, lambda *_: None)
    qtbot.addWidget(manager)
    monkeypatch.setattr(dialogs.QFileDialog, "getOpenFileNames", lambda *args: (["a.png", "b.jpg"], ""))
    manager._add_image()
    assert calls == [(Path("a.png"), Path("b.jpg"))]
