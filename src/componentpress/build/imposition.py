"""Pure print-sheet calculation in millimetres."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
import math

from componentpress.application.contracts import BuildInstance
from componentpress.domain.diagnostics import Diagnostic, ProjectError
from componentpress.domain.project import PrintSettings

_EPSILON = 1e-9


@dataclass(frozen=True)
class Placement:
    instance_index: int
    copy_index: int
    component_id: str
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    rotated: bool = False


@dataclass(frozen=True)
class ImpositionBand:
    """Horizontal strip of equal cells; a page stacks bands from top to bottom."""
    x_mm: float
    y_mm: float
    cell_width_mm: float
    cell_height_mm: float
    columns: int
    rows: int

    def bottom_mm(self, gap_mm: float) -> float:
        return self.y_mm + self.rows * self.cell_height_mm + (self.rows - 1) * gap_mm


@dataclass(frozen=True)
class ImpositionPage:
    index: int
    placements: tuple[Placement, ...]
    bands: tuple[ImpositionBand, ...] = ()


@dataclass(frozen=True)
class ImpositionPlan:
    paper_width_mm: float
    paper_height_mm: float
    pages: tuple[ImpositionPage, ...]


@dataclass
class _Group:
    width: float
    height: float
    columns: int
    queue: deque[tuple[BuildInstance, int, bool]] = field(default_factory=deque)


def cut_grid_lines(
    page: ImpositionPage, gap_mm: float, paper_height_mm: float,
) -> tuple[tuple[tuple[float, float, float], ...], tuple[float, ...]]:
    """Return vertical cut segments (x, top, bottom) per band and full-width horizontal cut ys."""
    vertical: set[tuple[float, float, float]] = set()
    horizontal: set[float] = set()
    for number, band in enumerate(page.bands):
        top = 0.0 if number == 0 else band.y_mm
        bottom = paper_height_mm if number == len(page.bands) - 1 else band.bottom_mm(gap_mm)
        for column in range(band.columns):
            left = band.x_mm + column * (band.cell_width_mm + gap_mm)
            vertical.update((round(x, 9), round(top, 9), round(bottom, 9)) for x in (left, left + band.cell_width_mm))
        for row in range(band.rows):
            y = band.y_mm + row * (band.cell_height_mm + gap_mm)
            horizontal.update((round(y, 9), round(y + band.cell_height_mm, 9)))
    return tuple(sorted(vertical)), tuple(sorted(horizontal))


def paper_size_mm(settings: PrintSettings) -> tuple[float, float]:
    width, height = (210.0, 297.0) if settings.paper == "A4" else (215.9, 279.4)
    return (height, width) if settings.orientation == "landscape" else (width, height)


def calculate_imposition(instances: tuple[BuildInstance, ...], settings: PrintSettings) -> ImpositionPlan:
    paper_width, paper_height = paper_size_mm(settings)
    groups = _groups(instances, settings, paper_width, paper_height)
    pages: list[ImpositionPage] = []
    while any(group.queue for group in groups):
        pages.append(_fill_page(len(pages), groups, settings, paper_height))
    return ImpositionPlan(paper_width, paper_height, tuple(pages))


def _groups(
    instances: tuple[BuildInstance, ...], settings: PrintSettings, paper_width: float, paper_height: float,
) -> list[_Group]:
    """Group copies by cell size; a landscape size joins its exact portrait twin rotated by 90°."""
    sizes = {(item.component.size_mm.width, item.component.size_mm.height) for item in instances}
    groups: dict[tuple[float, float], _Group] = {}
    for instance in instances:
        width, height = instance.component.size_mm.width, instance.component.size_mm.height
        rotated = width > height and (height, width) in sizes
        key = (height, width) if rotated else (width, height)
        if key not in groups:
            groups[key] = _Group(*key, _columns(instance, key, settings, paper_width, paper_height))
        groups[key].queue.extend((instance, copy, rotated) for copy in range(instance.copies))
    return list(groups.values())


def _columns(
    instance: BuildInstance, size: tuple[float, float], settings: PrintSettings, paper_width: float, paper_height: float,
) -> int:
    width, height = size
    usable_width = paper_width - settings.margin_left_mm - settings.margin_right_mm
    usable_height = paper_height - settings.margin_top_mm - settings.margin_bottom_mm
    columns = math.floor((usable_width + settings.gap_mm) / (width + settings.gap_mm))
    rows = math.floor((usable_height + settings.gap_mm) / (height + settings.gap_mm))
    if columns < 1 or rows < 1:
        raise ProjectError(Diagnostic(
            "COMPONENT_DOES_NOT_FIT",
            f"компонент {instance.component_id!r} размером {width:g}×{height:g} мм не помещается на странице",
            instance.document_path,
        ))
    return columns


def _fill_page(index: int, groups: list[_Group], settings: PrintSettings, paper_height: float) -> ImpositionPage:
    """Start with the earliest unfinished group; once it ends, fill the rest with later groups in order."""
    limit = paper_height - settings.margin_bottom_mm
    bands: list[ImpositionBand] = []
    placements: list[Placement] = []
    y = settings.margin_top_mm
    for group in [group for group in groups if group.queue]:
        capacity = _rows_fit(group.height, y, limit, settings.gap_mm)
        if capacity < 1:
            continue
        bands.append(_place_band(group, y, capacity, settings, placements))
        if group.queue:
            break
        y = bands[-1].bottom_mm(settings.gap_mm) + settings.gap_mm
    # The last band keeps its full grid so cut lines run through empty cells, as before.
    bands[-1] = replace(bands[-1], rows=_rows_fit(bands[-1].cell_height_mm, bands[-1].y_mm, limit, settings.gap_mm))
    return ImpositionPage(index, tuple(placements), tuple(bands))


def _rows_fit(height: float, y: float, limit: float, gap: float) -> int:
    return math.floor((limit - y + gap) / (height + gap) + _EPSILON)


def _place_band(
    group: _Group, y: float, row_capacity: int, settings: PrintSettings, placements: list[Placement],
) -> ImpositionBand:
    count = min(len(group.queue), row_capacity * group.columns)
    for slot in range(count):
        instance, copy_index, rotated = group.queue.popleft()
        row, column = divmod(slot, group.columns)
        placements.append(Placement(
            instance.index, copy_index, instance.component_id,
            settings.margin_left_mm + column * (group.width + settings.gap_mm),
            y + row * (group.height + settings.gap_mm),
            group.width, group.height, rotated,
        ))
    return ImpositionBand(settings.margin_left_mm, y, group.width, group.height, group.columns,
                          math.ceil(count / group.columns))
