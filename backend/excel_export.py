"""Configurable Excel rendering for generated section timetables.

This module intentionally contains only timetable grid and workbook formatting.
Institution-specific headings, logos, signatures, and other document metadata
are not part of the template configuration.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


@dataclass(frozen=True)
class ExcelTemplateConfig:
    title: str = "TIMETABLE"
    sheet_name_prefix: str = "Section - "
    title_fill: str = "1F4E78"
    header_fill: str = "D9EAF7"
    session_fill: str = "EAF3F8"
    border_color: str = "5B6573"
    title_font_size: int = 14
    body_font_size: int = 9
    day_column_width: float = 13
    period_column_width: float = 15
    catalog_column_widths: tuple[float, ...] = (28, 14, 18, 14, 28)
    freeze_cell: str = "B5"
    landscape: bool = True
    fit_to_width: int = 1
    fit_to_height: int = 0


DEFAULT_CONFIG = ExcelTemplateConfig()
_THIN = Side(style="thin", color=DEFAULT_CONFIG.border_color)


def _text(value) -> str:
    return "" if value is None else str(value)


def _subject_short_name(entry: dict) -> str:
    acronym = _text(entry.get("subject_acronym")).strip()
    sub_acronym = _text(entry.get("subject_sub_acronym")).strip()
    code = _text(entry.get("subject_code")).strip()
    if acronym and sub_acronym:
        return f"{acronym} / {sub_acronym}"
    return acronym or sub_acronym or code or _text(entry.get("subject_name"))


def export_timetable_xlsx(
    entries: Iterable[dict],
    periods: Iterable[dict],
    output_path: str,
    config: ExcelTemplateConfig = DEFAULT_CONFIG,
) -> str:
    """Create one formatted worksheet per section and return the file path."""
    rows = list(entries)
    period_rows = list(periods)
    period_numbers = sorted({int(p["period_number"]) for p in period_rows})
    period_labels = {
        int(p["period_number"]): f"P{p['period_number']}\n{p['start_time']}-{p['end_time']}"
        for p in period_rows
    }
    days = []
    for row in period_rows:
        if row["day"] not in days:
            days.append(row["day"])

    grouped = {}
    for row in rows:
        grouped.setdefault(row.get("section_label") or "Timetable", []).append(row)

    workbook = Workbook()
    workbook.remove(workbook.active)
    for section_label, section_entries in grouped.items():
        sheet_name = f"{config.sheet_name_prefix}{section_label}"[:31]
        sheet = workbook.create_sheet(sheet_name)
        last_grid_col = len(period_numbers) + 1
        sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_grid_col)
        title = sheet.cell(1, 1, config.title)
        title.font = Font(bold=True, size=config.title_font_size, color="FFFFFF")
        title.fill = PatternFill("solid", fgColor=config.title_fill)
        title.alignment = Alignment(horizontal="center", vertical="center")
        sheet.row_dimensions[1].height = 25

        sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last_grid_col)
        section_cell = sheet.cell(2, 1, f"Section: {section_label}")
        section_cell.font = Font(bold=True, size=config.body_font_size + 1)
        section_cell.alignment = Alignment(horizontal="center")

        sheet.cell(4, 1, "DAY")
        for col, period_number in enumerate(period_numbers, start=2):
            sheet.cell(4, col, period_labels.get(period_number, f"P{period_number}"))
        for cell in sheet[4][:last_grid_col]:
            cell.font = Font(bold=True, size=config.body_font_size)
            cell.fill = PatternFill("solid", fgColor=config.header_fill)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = Border(top=_THIN, bottom=_THIN, left=_THIN, right=_THIN)
        sheet.row_dimensions[4].height = 32

        day_row = {day: row_number for row_number, day in enumerate(days, start=5)}
        for day, row_number in day_row.items():
            day_cell = sheet.cell(row_number, 1, day)
            day_cell.font = Font(bold=True, size=config.body_font_size)
            day_cell.alignment = Alignment(horizontal="center", vertical="center")
            for col in range(1, last_grid_col + 1):
                sheet.cell(row_number, col).border = Border(top=_THIN, bottom=_THIN, left=_THIN, right=_THIN)

        for entry in section_entries:
            if entry.get("day") not in day_row:
                continue
            start = int(entry["start_period"])
            end = int(entry["end_period"])
            if start not in period_numbers or end not in period_numbers:
                continue
            row_number = day_row[entry["day"]]
            start_col = period_numbers.index(start) + 2
            end_col = period_numbers.index(end) + 2
            if end_col > start_col:
                sheet.merge_cells(start_row=row_number, start_column=start_col,
                                  end_row=row_number, end_column=end_col)
            cell = sheet.cell(row_number, start_col)
            faculty = _text(entry.get("faculty_name"))
            cell.value = f"{_subject_short_name(entry)}\n{faculty}".strip()
            cell.font = Font(size=config.body_font_size)
            cell.fill = PatternFill("solid", fgColor=config.session_fill)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            for col in range(start_col, end_col + 1):
                sheet.cell(row_number, col).border = Border(top=_THIN, bottom=_THIN, left=_THIN, right=_THIN)

        catalog_start = max(day_row.values(), default=4) + 3
        catalog_headers = ["Subject Name", "Acronym", "Sub-acronym", "Subject Code", "Faculty"]
        for col, header in enumerate(catalog_headers, start=1):
            cell = sheet.cell(catalog_start, col, header)
            cell.font = Font(bold=True, size=config.body_font_size)
            cell.fill = PatternFill("solid", fgColor=config.header_fill)
            cell.alignment = Alignment(horizontal="center", wrap_text=True)
            cell.border = Border(top=_THIN, bottom=_THIN, left=_THIN, right=_THIN)
        catalog_seen = set()
        catalog_row = catalog_start + 1
        for entry in section_entries:
            key = (entry.get("subject_id"), entry.get("faculty_name"))
            if key in catalog_seen:
                continue
            catalog_seen.add(key)
            values = [entry.get("subject_name"), entry.get("subject_acronym"),
                      entry.get("subject_sub_acronym"), entry.get("subject_code"),
                      entry.get("faculty_name")]
            for col, value in enumerate(values, start=1):
                cell = sheet.cell(catalog_row, col, _text(value))
                cell.font = Font(size=config.body_font_size)
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cell.border = Border(top=_THIN, bottom=_THIN, left=_THIN, right=_THIN)
            catalog_row += 1

        sheet.column_dimensions["A"].width = config.day_column_width
        for col in range(2, last_grid_col + 1):
            sheet.column_dimensions[get_column_letter(col)].width = config.period_column_width
        for col, width in enumerate(config.catalog_column_widths, start=1):
            sheet.column_dimensions[get_column_letter(col)].width = width
        sheet.freeze_panes = config.freeze_cell
        sheet.sheet_view.showGridLines = False
        sheet.page_setup.orientation = "landscape" if config.landscape else "portrait"
        sheet.page_setup.fitToWidth = config.fit_to_width
        sheet.page_setup.fitToHeight = config.fit_to_height
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.print_options.horizontalCentered = True
        sheet.page_margins.left = 0.25
        sheet.page_margins.right = 0.25
        sheet.page_margins.top = 0.4
        sheet.page_margins.bottom = 0.4
        sheet.print_area = f"A1:{get_column_letter(max(last_grid_col, 5))}{catalog_row - 1}"

    if not workbook.worksheets:
        workbook.create_sheet("Timetable")
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(destination)
    return str(destination)
