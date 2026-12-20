from pathlib import Path
from types import SimpleNamespace
from typing import cast

from PySide6.QtGui import QColor, QImage, QPainter

from componentpress.application.contracts import BuildInputSnapshot
from componentpress.build.imposition import ImpositionPlan, calculate_imposition, cut_grid_lines
from componentpress.build.input_snapshot import BuildInstance
from componentpress.build.pdf_writer import _draw_placement
from componentpress.domain.component import ComponentDefinition, SizeMM
from componentpress.domain.project import PrintSettings
from componentpress.domain.schema import SCHEMA_VERSION
from componentpress.rendering.exporter import ensure_gui_application


def _instances(*specs: tuple[str, float, float, int]) -> tuple[BuildInstance, ...]:
    """specs: (component_id, width, height, copies)."""
    return tuple(
        BuildInstance(index, name, name, name, None, copies,
                      ComponentDefinition(schema_version=SCHEMA_VERSION, id=name, name=name,
                                          size_mm=SizeMM(width=width, height=height)),
                      Path(name), f"{name}.png")
        for index, (name, width, height, copies) in enumerate(specs)
    )


def _ids(plan: ImpositionPlan) -> list[list[str]]:
    return [[item.component_id for item in page.placements] for page in plan.pages]


def test_landscape_component_rotates_into_matching_portrait_group() -> None:
    plan = calculate_imposition(_instances(("wide", 88, 60, 1), ("tall", 60, 88, 1)), PrintSettings())
    assert _ids(plan) == [["wide", "tall"]]
    wide, tall = plan.pages[0].placements
    assert (wide.rotated, tall.rotated) == (True, False)
    assert (wide.width_mm, wide.height_mm) == (60, 88)
    assert len(plan.pages[0].bands) == 1


def test_lone_landscape_component_keeps_its_orientation() -> None:
    placement = calculate_imposition(_instances(("wide", 88, 60, 1)), PrintSettings()).pages[0].placements[0]
    assert (placement.rotated, placement.width_mm, placement.height_mm) == (False, 88, 60)


def test_page_where_a_group_ends_is_filled_with_the_next_size() -> None:
    plan = calculate_imposition(_instances(("card", 63, 88, 10), ("token", 38, 38, 3)), PrintSettings())
    assert _ids(plan) == [["card"] * 9, ["card", "token", "token", "token"]]
    assert [item.y_mm for item in plan.pages[1].placements[1:]] == [96, 96, 96]


def test_page_full_of_an_unfinished_group_is_not_mixed() -> None:
    plan = calculate_imposition(_instances(("card", 63, 88, 12), ("chip", 10, 10, 1)), PrintSettings())
    assert _ids(plan) == [["card"] * 9, ["card"] * 3 + ["chip"]]


def test_group_too_tall_for_the_rest_is_skipped_and_starts_the_next_page() -> None:
    plan = calculate_imposition(
        _instances(("card", 63, 88, 10), ("board", 200, 200, 1), ("token", 38, 38, 1)), PrintSettings())
    assert _ids(plan) == [["card"] * 9, ["card", "token"], ["board"]]


def test_cut_lines_stay_inside_their_band() -> None:
    plan = calculate_imposition(_instances(("card", 63, 88, 10), ("token", 38, 38, 3)), PrintSettings())
    page = plan.pages[1]
    vertical, horizontal = cut_grid_lines(page, 3, plan.paper_height_mm)
    card_xs = {5, 68, 71, 134, 137, 200}
    assert {(top, bottom) for x, top, bottom in vertical if x in card_xs - {5}} == {(0, 93)}
    assert {(top, bottom) for x, top, bottom in vertical if x in {43, 46}} == {(96, 297)}
    assert {5, 93, 96, 134} <= set(horizontal)


def test_touching_bands_share_one_boundary_line() -> None:
    plan = calculate_imposition(_instances(("card", 70, 88, 1), ("token", 50, 50, 1)), PrintSettings(gap_mm=0))
    _, horizontal = cut_grid_lines(plan.pages[0], 0, plan.paper_height_mm)
    assert horizontal.count(93) == 1


def test_rotated_placement_draws_landscape_png_clockwise(tmp_path: Path) -> None:
    ensure_gui_application()
    source = QImage(4, 2, QImage.Format.Format_ARGB32)
    source.fill(QColor("blue"))
    for y in range(2):
        for x in range(2):
            source.setPixelColor(x, y, QColor("red"))
    (tmp_path / "images").mkdir()
    assert source.save(str(tmp_path / "images" / "wide.png"))
    plan = calculate_imposition(_instances(("wide", 4, 2, 1), ("tall", 2, 4, 1)), PrintSettings(gap_mm=0))
    placement = plan.pages[0].placements[0]
    snapshot = SimpleNamespace(staging_directory=tmp_path,
                               instances=(SimpleNamespace(png_name="wide.png"), SimpleNamespace(png_name="tall.png")))
    target = QImage(20, 20, QImage.Format.Format_ARGB32)
    target.fill(QColor("white"))
    painter = QPainter(target)
    _draw_placement(painter, cast(BuildInputSnapshot, snapshot), placement, 1.0)
    painter.end()
    # Placement occupies x 5..7, y 5..9; clockwise turn puts the left (red) half on top.
    assert target.pixelColor(6, 6) == QColor("red")
    assert target.pixelColor(6, 8) == QColor("blue")
