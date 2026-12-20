"""Element editors and the nested project resource picker."""

from __future__ import annotations

from collections import OrderedDict, deque
from pathlib import Path
from collections.abc import Callable
from uuid import uuid4

from PySide6.QtCore import QRunnable, QSize, Qt, QThreadPool, QTimer, Signal, QObject
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QColorDialog,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from componentpress.i18n import tr
from componentpress.i18n.diagnostics import format_diagnostic, format_project_error
from componentpress.domain.diagnostics import Diagnostic, ProjectError
from componentpress.domain.project import IconDefinition
from componentpress.resources.repository import ResourceRepository
from componentpress.rendering.fonts import available_font_families
from componentpress.editor.numeric import NumericSpinBox


def format_error(error: Exception) -> str:
    if isinstance(error, Diagnostic):
        return format_diagnostic(error)
    if isinstance(error, ProjectError):
        return format_project_error(error)
    message = str(error).strip()
    return message or tr("ui.operation_failed", error=type(error).__name__)


class ResourcePickerDialog(QDialog):
    def __init__(self, root: Path, importer: Callable, parent=None, *, images: tuple[str, ...] | None = None):
        super().__init__(parent)
        self.root = root
        self.importer = importer
        self.selected_path = ""
        self.setWindowTitle(tr("ui.resource_picker"))
        self.resize(700, 480)
        layout = QVBoxLayout(self)
        image_root = root / "assets" / "images"
        image_root.mkdir(parents=True, exist_ok=True)
        available = ResourceRepository.list_images(root) if images is None else tuple(image_root / Path(item).name for item in images)
        self.images = QListWidget()
        self.images.setObjectName("resourceTiles")
        self.images.setViewMode(QListWidget.ViewMode.IconMode)
        self.images.setIconSize(QSize(72, 72))
        for path in available:
            pixmap = QPixmap(str(path))
            item = QListWidgetItem(path.name)
            item.setData(Qt.ItemDataRole.UserRole, f"assets/images/{path.name}")
            if not pixmap.isNull():
                item.setIcon(QIcon(pixmap.scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)))
            self.images.addItem(item)
        layout.addWidget(self.images)
        import_button = QPushButton(tr("ui.import_png_jpeg"))
        layout.addWidget(import_button)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(buttons)
        import_button.clicked.connect(self._import)
        buttons.accepted.connect(self._accept_selection)
        buttons.rejected.connect(self.reject)
        self.images.itemDoubleClicked.connect(lambda _item: self._accept_selection())

    def _accept_selection(self) -> None:
        item = self.images.currentItem()
        if item is None:
            return
        self.selected_path = item.data(Qt.ItemDataRole.UserRole)
        self.accept()

    def _import(self) -> None:
        sources, _ = QFileDialog.getOpenFileNames(self, tr("ui.image_import_one"), "", tr("ui.image_filter"))
        if not sources:
            return
        try:
            self.selected_path = self.importer(tuple(map(Path, sources)))[0]
        except Exception as exc:
            QMessageBox.critical(self, tr("ui.image_import_error"), format_error(exc))
            return
        self.accept()


class ImageKeyDialog(QDialog):
    def __init__(self, name: str, parent=None, *, editing=False, existing_names=(), original_name=""):
        super().__init__(parent)
        self.editing = editing
        self.existing_names = {value.casefold() for value in existing_names if value.casefold() != original_name.casefold()}
        self.setWindowTitle(tr("ui.image_key_edit_title" if editing else "ui.image_key_add_title"))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(name)
        self.name.setObjectName("imageKeyName")
        form.addRow(tr("ui.image_key_name"), self.name)
        layout.addLayout(form)
        if editing:
            notice = QLabel(tr("ui.image_key_rename_warning"))
            notice.setWordWrap(True)
            layout.addWidget(notice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(buttons)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

    def _accept(self) -> None:
        value = self.name.text()
        if not value or not all(character.isascii() and (character.isalnum() or character in "_-") for character in value):
            QMessageBox.information(
                self, tr("ui.image_key_edit_title" if self.editing else "ui.image_key_add_title"),
                tr("ui.image_key_name_invalid"),
            )
            return
        value = value.lower()
        if value.casefold() in self.existing_names:
            QMessageBox.information(self, tr("ui.image_key_edit_title" if self.editing else "ui.image_key_add_title"),
                                    tr("error.image_key_exists", name=value))
            return
        self.name.setText(value)
        self.accept()


class _ElidedLabel(QLabel):
    def setFullText(self, value: str) -> None:
        self._full_text = value
        self.setToolTip(value)
        self._update_text()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_text()

    def _update_text(self) -> None:
        value = getattr(self, "_full_text", "")
        QLabel.setText(self, self.fontMetrics().elidedText(value, Qt.TextElideMode.ElideMiddle, max(0, self.width() - 8)))


class _ThumbnailSignals(QObject):
    finished = Signal(object)


class _ThumbnailTask(QRunnable):
    def __init__(self, owner: str, relative: str, generation: int, signals: _ThumbnailSignals, path: Path):
        super().__init__()
        self.owner, self.relative, self.generation, self.signals, self.path = owner, relative, generation, signals, path

    def run(self) -> None:
        self.signals.finished.emit(_read_thumbnail(self.path, self.owner, self.relative, self.generation))


class _ImageGrid(QListWidget):
    def __init__(self):
        super().__init__()
        self._wheel_remainder = 0.0

    def wheelEvent(self, event) -> None:
        pixels = event.pixelDelta().y()
        if pixels:
            distance = pixels
        else:
            distance = event.angleDelta().y() * 0.5 + self._wheel_remainder
            self._wheel_remainder = distance - int(distance)
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(distance))
        event.accept()


def _read_thumbnail(path: Path, owner: str, relative: str, generation: int):
    try:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        dimensions = reader.size()
        reader.setScaledSize(dimensions.scaled(QSize(112, 76), Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            return owner, relative, generation, image, 0, 0, reader.errorString()
        return owner, relative, generation, image, dimensions.width(), dimensions.height(), ""
    except OSError as exc:
        return owner, relative, generation, QImage(), 0, 0, type(exc).__name__


class ImageManagerDialog(QDialog):
    folderImportRequested = Signal(object)

    def __init__(self, root: Path, project, importer: Callable, unregisterer: Callable,
                 key_creator: Callable, key_editor: Callable, key_remover: Callable, parent=None):
        super().__init__(parent)
        self.root = root
        self.project = project
        self.importer = importer
        self.unregisterer = unregisterer
        self.key_creator, self.key_editor, self.key_remover = key_creator, key_editor, key_remover
        self.setWindowTitle(tr("ui.image_manager_title"))
        self._records, self._items = {}, {}
        self._thumbnails, self._dimensions, self._pending = OrderedDict(), {}, deque()
        self._failed = set()
        self._thumbnail_owner = uuid4().hex
        self._inflight, self._generation, self._active_thumbnails, self._visible_count = {}, 0, 0, 0
        self._placeholder = self._make_placeholder()
        self._thumbnail_pool = QThreadPool.globalInstance()
        self._thumbnail_signals = _ThumbnailSignals(QApplication.instance())
        self._thumbnail_signals.finished.connect(self._thumbnail_finished, Qt.ConnectionType.QueuedConnection)
        self._schedule_timer = QTimer(self)
        self._schedule_timer.setSingleShot(True)
        self._schedule_timer.timeout.connect(self._schedule_thumbnails)
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        layout.addWidget(self._build_image_list(), 1)
        self._build_details(layout)
        self._build_actions(layout)
        self._connect_manager_signals()
        self.refresh()

    def _build_image_list(self):
        self._build_image_search()
        self._build_image_filters()
        self._build_image_grid()
        browser = QWidget()
        layout = QVBoxLayout(browser)
        layout.setContentsMargins(0, 0, 0, 0)
        filters = QHBoxLayout()
        filters.addWidget(self.filter)
        filters.addWidget(self.image_count, 1)
        layout.addWidget(self.search)
        layout.addLayout(filters)
        layout.addWidget(self.images, 1)
        layout.addWidget(self.empty_state, 1)
        self.empty_state.hide()
        return browser

    def _build_image_search(self):
        self.search = QLineEdit()
        self.search.setObjectName("imageSearch")
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("ui.image_search_placeholder"))

    def _build_image_filters(self):
        self.filter = QComboBox()
        self.filter.setObjectName("imageKeyFilter")
        for key in ("all", "keyed", "unkeyed"):
            self.filter.addItem(tr(f"ui.image_filter.{key}"), key)
        self.image_count = QLabel()
        self.image_count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def _build_image_grid(self):
        self.images = _ImageGrid()
        self.images.setObjectName("projectImages")
        self.images.setViewMode(QListWidget.ViewMode.IconMode)
        self.images.setMovement(QListWidget.Movement.Static)
        self.images.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.images.setWrapping(True)
        self.images.setIconSize(QSize(96, 64))
        self.images.setGridSize(QSize(154, 126))
        self.images.setWordWrap(True)
        self.images.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.images.verticalScrollBar().setSingleStep(20)
        self.images.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.empty_state = QLabel()
        self.empty_state.setObjectName("imageSearchEmpty")
        self.empty_state.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def _build_details(self, layout):
        self.details = QFrame()
        self.details.setObjectName("imageDetails")
        details_layout = QVBoxLayout(self.details)
        details_layout.setContentsMargins(8, 4, 8, 4)
        self._build_primary_key_controls(details_layout)
        self._build_alias_key_controls(details_layout)
        self.details.setFixedHeight(self.details.sizeHint().height())
        layout.addWidget(self.details)

    def _build_primary_key_controls(self, layout):
        self._build_image_identity_row(layout)
        self._build_primary_key_row(layout)

    def _build_image_identity_row(self, layout):
        file_row, self.key_row = QHBoxLayout(), QHBoxLayout()
        self.properties = _ElidedLabel()
        self.properties.setObjectName("imageProperties")
        self.properties.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.dimensions = QLabel()
        self.dimensions.setObjectName("imageDimensions")
        self.copy_name_button = QPushButton(tr("ui.image_copy_name"))
        self.copy_name_button.setObjectName("imageCopyName")
        file_row.addWidget(self.properties, 1)
        file_row.addWidget(self.dimensions)
        file_row.addWidget(self.copy_name_button)
        layout.addLayout(file_row)

    def _build_primary_key_row(self, layout):
        self.key_name = QLineEdit()
        self.key_name.setObjectName("imageKeyName")
        self.key_name.setReadOnly(True)
        self.key_row.addWidget(self.key_name, 1)
        self.copy_key_button = QPushButton(tr("ui.image_key_copy"))
        self.key_row.addWidget(self.copy_key_button)
        self.primary_key_button = QPushButton()
        self.primary_key_button.setObjectName("imagePrimaryKeyAction")
        self.key_row.addWidget(self.primary_key_button)
        layout.addLayout(self.key_row)

    def _build_alias_key_controls(self, layout):
        self.keys = None
        self.aliases_button = QPushButton(tr("ui.image_key_aliases_open"))
        self.aliases_button.setObjectName("imageKeyAliases")
        self.key_row.addWidget(self.aliases_button)

    def _build_actions(self, layout):
        self.import_progress = QLabel()
        self.import_progress.setObjectName("imageImportProgress")
        layout.addWidget(self.import_progress)
        actions = QHBoxLayout()
        self.add_button = QPushButton(tr("ui.image_manager_add"))
        self.folder_button = QPushButton(tr("ui.image_manager_folder"))
        self.remove_button = QPushButton(tr("ui.image_manager_remove"))
        for button in (self.add_button, self.folder_button, self.remove_button):
            actions.addWidget(button)
        layout.addLayout(actions)

    def _connect_manager_signals(self):
        self.images.itemSelectionChanged.connect(self._selection_changed)
        self.search.textChanged.connect(self._filter_changed)
        self.filter.currentIndexChanged.connect(self._filter_changed)
        self.images.verticalScrollBar().valueChanged.connect(self._queue_thumbnails)
        self.images.horizontalScrollBar().valueChanged.connect(self._queue_thumbnails)
        self.images.itemDoubleClicked.connect(lambda _item: self._select_image(self.images.currentItem()))
        self.add_button.clicked.connect(self._add_image)
        self.folder_button.clicked.connect(self._import_folder)
        self.remove_button.clicked.connect(self._remove_image)
        self.primary_key_button.clicked.connect(self._edit_selected_primary_key)
        self.aliases_button.clicked.connect(self._show_aliases)
        self.copy_name_button.clicked.connect(self._copy_name)
        self.copy_key_button.clicked.connect(self._copy_key)
        self._apply_filter()

    def _filter_changed(self, _value=None):
        selected, anchor, row = self._selection_anchor()
        self._apply_filter(selected, anchor, row, preserve=True)

    def refresh(self, project=None, *, keep_neighbor=False) -> None:
        selected, anchor, row = self._selection_anchor()
        if project is not None:
            self.project = project
        self._index_project_images()
        self._sync_image_items()
        self._apply_filter(selected if keep_neighbor else None, anchor, row if keep_neighbor else None, preserve=True)

    def _selection_anchor(self):
        item = self.images.currentItem()
        selected = item.data(Qt.ItemDataRole.UserRole) if item is not None and item.isSelected() else None
        row = self.images.currentRow()
        visible_row = sum(not self.images.item(index).isHidden() for index in range(row))
        anchor = self._first_visible_path()
        offset = self.images.visualItemRect(self._items[anchor]).top() if anchor is not None else 0
        return (selected, (anchor, offset), visible_row)

    def _first_visible_path(self):
        return next((self.images.item(row).data(Qt.ItemDataRole.UserRole)
                     for row in range(self.images.count())
                     if not self.images.item(row).isHidden() and self.images.visualItemRect(self.images.item(row)).intersects(self.images.viewport().rect())), None)

    def _index_project_images(self):
        previous = self._records
        self._records = {relative: [Path(relative).name, []] for relative in self.project.images}
        for name, definition in self.project.icons.items():
            if definition.path in self._records:
                self._records[definition.path][1].append(name)
        for record in self._records.values():
            record[1].sort(key=str.casefold)
        self._changed_records = {relative for relative, record in self._records.items()
                                 if previous.get(relative) != record}

    def _sync_image_items(self):
        if set(self._items) - self._records.keys():
            self._remove_missing_items()
        for relative in self.project.images:
            if relative not in self._items or relative in self._changed_records:
                self._sync_image_item(relative)

    def _remove_missing_items(self):
        self._generation += 1
        self._inflight.clear()
        self._pending.clear()
        for relative in self._items.keys() - self._records.keys():
            self.images.takeItem(self.images.row(self._items.pop(relative)))
            self._thumbnails.pop(relative, None)
            self._dimensions.pop(relative, None)
            self._failed.discard(relative)
        self._pending = deque(item for item in self._pending if item in self._records)

    def _sync_image_item(self, relative):
        item = self._items.get(relative)
        if item is None:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, relative)
            item.setIcon(QIcon(self._placeholder))
            item.setSizeHint(QSize(154, 126))
            self.images.addItem(item)
            self._items[relative] = item
        self._update_image_item(relative, item)

    def _update_image_item(self, relative, item):
        filename, names = self._records[relative]
        label = "{" + names[0] + "}" if names else tr("ui.image_unkeyed")
        item.setText(f"{filename}\n{label}")
        item.setToolTip(self._item_tooltip(relative))
        item.setHidden(not self._matches_filter(relative, names))
        if relative in self._thumbnails:
            item.setIcon(QIcon(self._thumbnails[relative]))

    def _item_tooltip(self, relative):
        size = self._dimensions.get(relative)
        return (tr("ui.image_dimensions", width=size[0], height=size[1]) if size else
                tr("ui.image_manager_read_error") if relative in self._failed else self._records[relative][0])

    def _update_image_browser_state(self) -> None:
        self.image_count.setText(tr("ui.image_count", count=self._visible_count))
        has_items = self._visible_count > 0
        self.images.setVisible(has_items)
        self.empty_state.setText(tr("ui.image_search_empty" if self.project.images else "ui.image_manager_empty"))
        self.empty_state.setVisible(not has_items)

    @staticmethod
    def _preview_pixmap(source: QPixmap) -> QPixmap:
        preview = QPixmap(112, 76)
        painter = QPainter(preview)
        tile = 10
        for y in range(0, preview.height(), tile):
            for x in range(0, preview.width(), tile):
                color = QColor("#DDE2E8" if (x // tile + y // tile) % 2 else "#F0F2F5")
                painter.fillRect(x, y, tile, tile, color)
        scaled = source.scaled(
            preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
        )
        painter.drawPixmap((preview.width() - scaled.width()) // 2, (preview.height() - scaled.height()) // 2, scaled)
        painter.end()
        return preview

    @staticmethod
    def _make_placeholder():
        pixmap = QPixmap(112, 76)
        pixmap.fill(QColor("#E6E8EB"))
        return pixmap

    def _apply_filter(self, selected=None, anchor=None, old_row=None, *, preserve=False) -> None:
        query = self.search.text().casefold().strip().strip("{} ")
        self._visible_count = self._filter_items(query)
        self._update_image_browser_state()
        if not preserve:
            self.images.verticalScrollBar().setValue(0)
        self._restore_selection(selected, anchor, old_row)
        self._queue_thumbnails()

    def _filter_items(self, query):
        visible = 0
        self.images.setUpdatesEnabled(False)
        try:
            for relative, item in self._items.items():
                shown = self._matches_filter(relative, self._records[relative][1], query)
                if item.isHidden() != (not shown):
                    item.setHidden(not shown)
                visible += shown
        finally:
            self.images.setUpdatesEnabled(True)
        return visible

    def _matches_filter(self, relative, names, query=None):
        mode = self.filter.currentData()
        if (mode == "keyed" and not names) or (mode == "unkeyed" and names):
            return False
        query = query if query is not None else self.search.text().casefold().strip().strip("{} ")
        return not query or query in Path(relative).name.casefold() or any(query in name.casefold() for name in names)

    def _restore_selection(self, selected, anchor, old_row):
        item = self._items.get(selected)
        if item is not None and not item.isHidden():
            if selected is not None:
                self.images.setCurrentItem(item)
            elif not item.isSelected():
                self._clear_image_selection()
        elif old_row is not None and selected:
            self._select_neighbor(old_row)
        else:
            self.images.clearSelection()
            self._clear_image_selection()
        path, original_offset = anchor or (None, 0)
        if path in self._items and not self._items[path].isHidden():
            offset = self.images.visualItemRect(self._items[path]).top()
            self.images.verticalScrollBar().setValue(self.images.verticalScrollBar().value() + offset - original_offset)

    def _select_neighbor(self, old_row):
        items = [self.images.item(row) for row in range(self.images.count()) if not self.images.item(row).isHidden()]
        if items:
            self.images.setCurrentItem(items[min(old_row, len(items) - 1)])
        else:
            self.images.setCurrentItem(None)
            self._clear_image_selection()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._queue_thumbnails()

    def _selection_changed(self) -> None:
        selected = self.images.selectedItems()
        self._select_image(selected[0] if selected else None)

    def _select_image(self, item) -> None:
        if item is None:
            self._clear_image_selection()
            return
        self._show_image_details(item.data(Qt.ItemDataRole.UserRole))

    def _clear_image_selection(self):
        self.properties.setFullText(tr("ui.image_no_selection"))
        self.dimensions.clear()
        self.key_name.clear()
        self.aliases_button.setEnabled(False)
        self.copy_name_button.setEnabled(False)
        self.copy_key_button.setEnabled(False)
        self.primary_key_button.setEnabled(False)
        self.remove_button.setEnabled(False)

    def _show_image_details(self, relative):
        path = self.root / relative
        names = self._records[relative][1]
        self.properties.setFullText(path.name)
        self._show_dimensions(relative)
        self.key_name.setText(names[0] if names else "")
        self.copy_name_button.setEnabled(True)
        self.copy_key_button.setEnabled(bool(names))
        self.primary_key_button.setText(tr("ui.image_key_rename" if names else "ui.image_key_add"))
        self.primary_key_button.setEnabled(relative in self._dimensions and relative not in self._failed)
        self.aliases_button.setEnabled(len(names) > 1)
        self.remove_button.setEnabled(True)
        if self.keys is not None:
            self._fill_aliases(names)

    def _fill_aliases(self, names):
        self.keys.clear()
        for name in names[1:]:
            key_item = QListWidgetItem(name)
            key_item.setData(Qt.ItemDataRole.UserRole, name)
            self.keys.addItem(key_item)

    def _show_dimensions(self, relative):
        size = self._dimensions.get(relative)
        message = tr("ui.image_manager_read_error") if relative in self._failed else tr("ui.image_loading")
        self.dimensions.setText(tr("ui.image_dimensions", width=size[0], height=size[1]) if size else message)
        self.primary_key_button.setEnabled(size is not None and relative not in self._failed)

    def _edit_selected_primary_key(self):
        item = self.images.currentItem()
        if item is not None:
            relative = item.data(Qt.ItemDataRole.UserRole)
            self._edit_primary_key(relative, editing=bool(self._records[relative][1]))

    def _show_aliases(self):
        relative = self._selected_relative()
        if relative is not None and len(self._records[relative][1]) > 1:
            self._open_alias_dialog(self._records[relative][1])

    def _open_alias_dialog(self, names):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("ui.image_key_aliases"))
        layout = QVBoxLayout(dialog)
        self.keys = QListWidget(dialog)
        self.keys.setObjectName("imageKeys")
        self.keys.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._fill_aliases(names)
        layout.addWidget(self.keys)
        self.keys.itemDoubleClicked.connect(self._edit_key)
        self.keys.customContextMenuRequested.connect(self._key_context_menu)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dialog)
        buttons.rejected.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()
        self.keys = None

    def _selected_relative(self):
        item = self.images.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _queue_thumbnails(self, _value=None):
        if not self._schedule_timer.isActive():
            self._schedule_timer.start(35)

    def _schedule_thumbnails(self):
        visible = self._visible_image_paths()
        self._pending = deque(path for path in visible
                              if self._inflight.get(path) != self._generation
                              and path not in self._thumbnails and path not in self._failed)
        self._start_thumbnail_tasks()

    def _visible_image_paths(self):
        rect, grid = self.images.viewport().rect(), self.images.gridSize()
        return tuple(dict.fromkeys(item.data(Qt.ItemDataRole.UserRole)
                                   for y in range(rect.top(), rect.bottom() + grid.height() * 2, grid.height())
                                   for x in range(0, rect.width(), grid.width())
                                   if (item := self.images.itemAt(x, y)) is not None and not item.isHidden()))

    def _start_thumbnail_tasks(self):
        while self._pending and self._active_thumbnails < 2:
            relative = self._pending.popleft()
            if relative not in self._records or self._inflight.get(relative) == self._generation:
                continue
            self._start_thumbnail_task(relative)

    def _start_thumbnail_task(self, relative):
        self._inflight[relative] = self._generation
        self._active_thumbnails += 1
        self._thumbnail_pool.start(_ThumbnailTask(
            self._thumbnail_owner, relative, self._generation, self._thumbnail_signals, self.root / relative,
        ))

    def _thumbnail_finished(self, result):
        owner, relative, generation, image, width, height, error = result
        if owner != self._thumbnail_owner:
            return
        self._active_thumbnails -= 1
        if self._inflight.get(relative) == generation:
            self._inflight.pop(relative)
        if generation != self._generation or relative not in self._records:
            self._start_thumbnail_tasks()
            return
        self._finish_thumbnail(relative, image, width, height, error)
        self._start_thumbnail_tasks()

    def _finish_thumbnail(self, relative, image, width, height, error):
        if image.isNull():
            self._failed.add(relative)
            self._items[relative].setToolTip(tr("ui.image_manager_read_error"))
            return
        preview = self._preview_pixmap(QPixmap.fromImage(image))
        self._dimensions[relative] = (width, height)
        self._cache_thumbnail(relative, preview)
        self._items[relative].setIcon(QIcon(preview))
        self._items[relative].setToolTip(self._item_tooltip(relative))
        if self._selected_relative() == relative:
            self._show_dimensions(relative)

    def _cache_thumbnail(self, relative, preview):
        self._thumbnails[relative] = preview
        self._thumbnails.move_to_end(relative)
        if len(self._thumbnails) > 128:
            expired, _pixmap = self._thumbnails.popitem(last=False)
            item = self._items.get(expired)
            if item is not None and not self.images.visualItemRect(item).intersects(self.images.viewport().rect()):
                item.setIcon(QIcon(self._placeholder))

    def _copy_name(self) -> None:
        selected = self.images.selectedItems()
        item = selected[0] if selected else None
        if item is not None:
            from PySide6.QtGui import QGuiApplication
            QGuiApplication.clipboard().setText(Path(item.data(Qt.ItemDataRole.UserRole)).name)

    def _copy_key(self) -> None:
        from PySide6.QtGui import QGuiApplication
        if self.key_name.text():
            QGuiApplication.clipboard().setText("{" + self.key_name.text() + "}")

    def _save_key(self) -> None:
        selected = self.images.selectedItems()
        item = selected[0] if selected else None
        if item is None:
            return
        relative = item.data(Qt.ItemDataRole.UserRole)
        self._edit_primary_key(relative, editing=False)

    def _rename_primary_key(self):
        selected = self.images.selectedItems()
        if selected:
            self._edit_primary_key(selected[0].data(Qt.ItemDataRole.UserRole), editing=True)

    def _edit_primary_key(self, relative, *, editing):
        if relative not in self._dimensions or relative in self._failed:
            return
        names = self._records[relative][1]
        original = self.key_name.text() if editing else ""
        dialog = ImageKeyDialog(
            Path(relative).stem if not names else original, self, editing=editing,
            existing_names=tuple(self.project.icons), original_name=original,
        )
        while dialog.exec() == QDialog.DialogCode.Accepted:
            if self._save_primary_key(relative, dialog, original, editing and bool(names)):
                return

    def _save_primary_key(self, relative, dialog, original, editing) -> bool:
        try:
            if editing:
                project = self.key_editor(original, dialog.name.text())
                self._update_local_key(original, dialog.name.text(), relative, project)
            else:
                project = self.key_creator(dialog.name.text(), relative)
                self._update_local_key(None, dialog.name.text(), relative, project)
            self.refresh(keep_neighbor=True)
            return True
        except Exception as exc:
            title = "ui.image_key_edit_title" if editing else "ui.image_key_add_title"
            QMessageBox.warning(self, tr(title), format_error(exc))
            return False

    def _update_local_key(self, original, name, relative, project):
        icons = dict(self.project.icons)
        if original is not None:
            icons.pop(original, None)
        icons[name] = project.icons[name] if project is not None else IconDefinition(path=relative)
        self.project = project or self.project.model_copy(update={"icons": icons})

    def _edit_key(self, item) -> None:
        original_name = item.data(Qt.ItemDataRole.UserRole)
        definition = self.project.icons.get(original_name)
        if definition is None:
            return
        dialog = ImageKeyDialog(
            original_name, self, editing=True, existing_names=tuple(self.project.icons),
            original_name=original_name,
        )
        while dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                self.key_editor(original_name, dialog.name.text())
                self._rename_alias_locally(original_name, dialog.name.text(), definition.path)
                self.refresh(keep_neighbor=True)
                return
            except Exception as exc:
                QMessageBox.warning(self, tr("ui.image_key_edit_title"), format_error(exc))

    def _rename_alias_locally(self, original, name, relative):
        icons = dict(self.project.icons)
        icons.pop(original, None)
        icons[name] = IconDefinition(path=relative)
        self.project = self.project.model_copy(update={"icons": icons})

    def _key_context_menu(self, position) -> None:
        item = self.keys.itemAt(position)
        if item is None:
            return
        self.keys.setCurrentItem(item)
        menu = QMenu(self.keys)
        copy = menu.addAction(tr("ui.image_key_copy_alias"))
        edit = menu.addAction(tr("ui.image_key_rename"))
        remove = menu.addAction(tr("ui.image_key_remove"))
        selected = menu.exec(self.keys.mapToGlobal(position))
        if selected == copy:
            from PySide6.QtGui import QGuiApplication
            QGuiApplication.clipboard().setText("{" + item.data(Qt.ItemDataRole.UserRole) + "}")
        elif selected == edit:
            self._edit_key(item)
        elif selected == remove:
            self._remove_key(item)

    def _remove_key(self, item) -> None:
        name = item.data(Qt.ItemDataRole.UserRole)
        answer = QMessageBox.question(
            self, tr("ui.image_key_remove_title"), tr("ui.image_key_remove_confirm", name=name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.key_remover(name)
            self.project = self.project.model_copy(update={"icons": {
                key: icon for key, icon in self.project.icons.items() if key != name
            }})
            self.refresh(keep_neighbor=True)
        except Exception as exc:
            QMessageBox.warning(self, tr("ui.image_key_remove_title"), format_error(exc))

    def _remove_image(self) -> None:
        selected = self.images.selectedItems()
        item = selected[0] if selected else None
        if item is None:
            return
        relative = item.data(Qt.ItemDataRole.UserRole)
        box = QMessageBox(QMessageBox.Icon.Warning, tr("ui.image_manager_remove_title"),
                          tr("ui.image_manager_remove_confirm", name=Path(relative).name),
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.setCheckBox(QCheckBox(tr("ui.image_manager_delete_file"), box))
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        try:
            self.unregisterer(relative, box.checkBox().isChecked())
            self.refresh()
        except Exception as exc:
            QMessageBox.warning(self, tr("ui.image_manager_remove_title"), format_error(exc))

    def _add_image(self) -> None:
        sources, _ = QFileDialog.getOpenFileNames(self, tr("ui.image_manager_add_title"), "", tr("ui.image_filter"))
        if not sources:
            return
        try:
            self.importer(tuple(map(Path, sources)))
            self.refresh()
        except Exception as exc:
            QMessageBox.warning(self, tr("ui.image_manager_add_title"), format_error(exc))

    def _import_folder(self) -> None:
        source = QFileDialog.getExistingDirectory(self, tr("ui.image_manager_choose_folder"))
        if source:
            self.folder_button.setEnabled(False)
            self.folderImportRequested.emit(Path(source))

    def set_import_progress(self, completed: int, total: int, message: str = "") -> None:
        self.import_progress.setText(message or tr("ui.import_progress", completed=completed, total=total))

    def finish_import(
        self, paths: tuple[str, ...] | None, error: Exception | None,
        error_message: str | None = None,
    ) -> None:
        self.folder_button.setEnabled(True)
        if error is not None:
            self.set_import_progress(0, 0, "")
            QMessageBox.warning(self, tr("ui.image_import_title"), error_message or format_error(error))
            return
        self.set_import_progress(len(paths or ()), len(paths or ()), tr("ui.image_import_complete", count=len(paths or ())))

class ImageAddDialog(QDialog):
    def __init__(self, root: Path, importer: Callable[[tuple[Path, ...]], tuple[str, ...]], parent=None, *, columns: tuple[str, ...] = (), images: tuple[str, ...] | None = None):
        super().__init__(parent)
        self.root = root
        self.importer = importer
        self.images = images
        self.setWindowTitle(tr("ui.image_new"))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.form = form
        self.name = QLineEdit(tr("ui.image"))
        self.name.setObjectName("newImageName")
        self.content_mode = QComboBox()
        self.content_mode.addItem(tr("ui.image_project_file"), "manual")
        self.content_mode.addItem(tr("ui.excel_column"), "column")
        self.content_mode.setEnabled(bool(columns))
        self.content_column = QComboBox()
        self.content_column.addItems(list(columns))
        self.source_row, choose = self._build_source_row()
        self.fit = QComboBox()
        self.fit.addItems(["contain", "cover", "stretch"])
        form.addRow(tr("ui.name"), self.name)
        form.addRow(tr("ui.source"), self.content_mode)
        form.addRow(tr("ui.image_resource"), self.source_row)
        form.addRow(tr("ui.column"), self.content_column)
        form.addRow(tr("ui.mode"), self.fit)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(buttons)
        choose.clicked.connect(self._choose)
        self.content_mode.currentIndexChanged.connect(self._sync_content_mode)
        self._sync_content_mode()
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

    def _build_source_row(self):
        source_row = QWidget()
        row = QHBoxLayout(source_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.source = QLineEdit()
        self.source.setObjectName("newImageSource")
        self.source.setReadOnly(True)
        choose = QPushButton(tr("ui.choose"))
        row.addWidget(self.source, 1)
        row.addWidget(choose)
        return source_row, choose

    def _choose(self) -> None:
        if self.content_mode.currentData() != "manual":
            return
        picker = ResourcePickerDialog(self.root, self.importer, self, images=self.images)
        if picker.exec() == QDialog.DialogCode.Accepted:
            self.source.setText(picker.selected_path)

    def _accept(self) -> None:
        if not self.name.text().strip():
            QMessageBox.information(self, tr("ui.image_new"), tr("ui.image_name_required"))
            return
        if self.content_mode.currentData() == "manual" and not self.source.text().strip():
            QMessageBox.information(self, tr("ui.image_new"), tr("ui.image_required"))
            return
        if self.content_mode.currentData() == "column" and not self.content_column.currentText():
            QMessageBox.information(self, tr("ui.image_new"), tr("ui.check_excel_column"))
            return
        self.accept()

    def _sync_content_mode(self, _index: int = 0) -> None:
        manual = self.content_mode.currentData() == "manual"
        self.source.setEnabled(manual)
        self.content_column.setEnabled(not manual)
        self.form.setRowVisible(self.source_row, manual)
        self.form.setRowVisible(self.content_column, not manual)


class HtmlAddDialog(QDialog):
    def __init__(self, root: Path, importer: Callable[[tuple[Path, ...]], tuple[str, ...]], parent=None, *, columns: tuple[str, ...] = (), images: tuple[str, ...] | None = None):
        super().__init__(parent)
        self.root = root
        self.importer = importer
        self.images = images
        self.setWindowTitle(tr("ui.html_new"))
        self.resize(620, 480)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(tr("ui.html_text"))
        self.name.setObjectName("newHtmlName")
        self.content_mode = QComboBox()
        self.content_mode.addItem(tr("ui.html_manual"), "manual")
        self.content_mode.addItem(tr("ui.excel_column"), "column")
        self.content_mode.setEnabled(bool(columns))
        self.content_column = QComboBox()
        self.content_column.addItems(list(columns))
        self.font, self.font_size = _html_font_controls(root)
        self.color = QLineEdit("#111111")
        self.color.setReadOnly(True)
        self.color.setObjectName("newHtmlColor")
        self.color_button = QPushButton(tr("ui.select_color"))
        self.color_button.setObjectName("newHtmlColorPicker")
        color_row = QHBoxLayout()
        color_row.addWidget(self.color, 1)
        color_row.addWidget(self.color_button)
        form.addRow(tr("ui.name"), self.name)
        form.addRow(tr("ui.source"), self.content_mode)
        form.addRow(tr("ui.column"), self.content_column)
        form.addRow(tr("ui.font"), self.font)
        form.addRow(tr("ui.size_pt"), self.font_size)
        form.addRow(tr("ui.color"), color_row)
        layout.addLayout(form)
        self.html = QPlainTextEdit(f"<p>{tr('ui.default_html')}</p>")
        self.html.setObjectName("newHtmlSource")
        layout.addWidget(self.html, 1)
        insert = QPushButton(tr("ui.insert_image"))
        layout.addWidget(insert)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(buttons)
        insert.clicked.connect(self._insert_image)
        self.color_button.clicked.connect(self._pick_color)
        self.content_mode.currentIndexChanged.connect(self._sync_content_mode)
        self._sync_content_mode()
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

    def _insert_image(self) -> None:
        if self.content_mode.currentData() != "manual":
            return
        picker = ResourcePickerDialog(self.root, self.importer, self, images=self.images)
        if picker.exec() != QDialog.DialogCode.Accepted:
            return
        width, accepted = QInputDialog.getInt(self, tr("ui.image_size"), tr("ui.width_px"), 16, 1, 4096)
        if not accepted:
            return
        height, accepted = QInputDialog.getInt(self, tr("ui.image_size"), tr("ui.height_px"), 16, 1, 4096)
        if not accepted:
            return
        align, accepted = QInputDialog.getItem(self, tr("ui.align"), tr("ui.position"), ["", "middle", "top", "bottom"], 0, False)
        if not accepted:
            return
        suffix = f' align="{align}"' if align else ""
        self.html.textCursor().insertText(
            f'<img src="{picker.selected_path}" width="{width}" height="{height}"{suffix} />'
        )

    def _accept(self) -> None:
        if not self.name.text().strip():
            QMessageBox.information(self, tr("ui.html_new"), tr("ui.image_name_required"))
            return
        if self.content_mode.currentData() == "column" and not self.content_column.currentText():
            QMessageBox.information(self, tr("ui.html_new"), tr("ui.check_excel_column"))
            return
        self.accept()

    def _pick_color(self) -> None:
        selected = QColorDialog.getColor(QColor(self.color.text()), self, tr("ui.select_text_color"))
        if selected.isValid():
            self.color.setText(selected.name(QColor.NameFormat.HexRgb).upper())

    def _sync_content_mode(self, _index: int = 0) -> None:
        manual = self.content_mode.currentData() == "manual"
        self.content_column.setEnabled(not manual)
        self.html.setEnabled(manual)


def _html_font_controls(root):
    font = QComboBox()
    font.setObjectName("newHtmlFont")
    for family in available_font_families(root):
        font.addItem(family, family)
        font.setItemData(font.count() - 1, QFont(family), Qt.ItemDataRole.FontRole)
    if font.findText("Arial") >= 0:
        font.setCurrentText("Arial")
    size = NumericSpinBox()
    size.setRange(0.1, 1000)
    size.setDecimals(1)
    size.setSingleStep(1.0)
    size.setValue(10)
    size.setObjectName("newHtmlFontSize")
    return font, size
