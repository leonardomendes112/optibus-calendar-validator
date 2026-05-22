from __future__ import annotations

import textwrap
from collections import OrderedDict
from dataclasses import dataclass

from optibus_validator.models import ValidationResult


PAGE_WIDTH = 612
PAGE_HEIGHT = 792
MARGIN_X = 42
MARGIN_TOP = 48
MARGIN_BOTTOM = 40
CONTENT_WIDTH = PAGE_WIDTH - (MARGIN_X * 2)

COLOR_TEXT = (0.15, 0.18, 0.22)
COLOR_MUTED = (0.38, 0.43, 0.50)
COLOR_BORDER = (0.80, 0.84, 0.88)
COLOR_HEADER_FILL = (0.92, 0.95, 0.98)
COLOR_CARD_FILL = (0.96, 0.97, 0.99)
COLOR_FAIL = (0.81, 0.17, 0.20)
COLOR_WARNING = (0.78, 0.49, 0.11)
COLOR_PASS = (0.14, 0.50, 0.31)
COLOR_INFO = (0.19, 0.39, 0.71)


@dataclass(frozen=True)
class _MissingScheduleRow:
    project_name: str
    schedule_name: str
    csv_status: str
    optibus_status: str
    service_name: str
    url: str


@dataclass(frozen=True)
class _ApiOnlyScheduleRow:
    project_name: str
    schedule_name: str
    optibus_status: str
    service_name: str
    calendar_name: str
    url: str


def build_pdf_report(result: ValidationResult) -> bytes:
    renderer = _PdfRenderer()
    _build_report(renderer, result)
    return renderer.render()


def _build_report(renderer: "_PdfRenderer", result: ValidationResult) -> None:
    totals = _summarize_result(result)
    findings = _build_findings(result, totals)
    review_rows = _build_review_rows(result)
    missing_rows = _collect_missing_schedule_rows(result)
    api_only_rows = _collect_api_only_rows(result)
    fallback_rows = _collect_match_rows(result, "project_fallback")
    family_rows = _collect_match_rows(result, "schedule_set")
    calendar_mismatch_rows = _collect_calendar_day_mismatch_rows(result)
    csv_duplicate_rows = _collect_csv_duplicate_rows(result)

    renderer.add_title("Optibus Calendar Validation Report")
    renderer.add_subtitle(
        f"{result.start_date.isoformat()} to {result.end_date.isoformat()}  |  "
        f"{_format_match_mode(result.match_mode)}"
    )
    renderer.add_paragraph(
        "This report compares schedule URLs from the CSV against the Optibus Calendar API, "
        "surfaces mismatches by date, and highlights the exceptions that need review."
    )

    renderer.add_section("Executive Summary")
    renderer.add_metric_cards(
        [
            ("Matched Overall", f"{totals['overall_match_percentage']:.1f}%", COLOR_INFO),
            ("Days Checked", str(totals["days_checked"]), COLOR_INFO),
            ("Passed", str(totals["passed_days"]), COLOR_PASS),
            ("Warnings", str(totals["warning_days"]), COLOR_WARNING),
            ("Failed", str(totals["failed_days"]), COLOR_FAIL),
            ("CSV-Only URLs", str(totals["csv_only_total"]), COLOR_WARNING),
            ("API-Only URLs", str(totals["api_only_total"]), COLOR_FAIL),
            ("Family Matches", str(totals["schedule_family_total"]), COLOR_INFO),
            ("Fallback Matches", str(totals["project_fallback_total"]), COLOR_WARNING),
        ],
        columns=4,
    )

    renderer.add_table(
        title="Validation Context",
        headers=["Field", "Value"],
        rows=[
            ["Selected Calendars", ", ".join(result.selected_calendar_ids) or "All calendars"],
            ["CSV Statuses Included", ", ".join(result.selected_csv_statuses) or "All statuses"],
            ["Match Mode", _format_match_mode(result.match_mode)],
            ["API Null URL Items Skipped", str(result.ignored_api_null_url_count)],
            ["Missing From Calendar API", str(len(missing_rows))],
            ["Only In Calendar API", str(len(api_only_rows))],
        ],
        column_widths=[0.34, 0.66],
    )

    renderer.add_table(
        title="Key Findings",
        headers=["Finding", "Value", "What It Means"],
        rows=findings,
        column_widths=[0.25, 0.12, 0.63],
    )

    renderer.add_section("Daily Validation Summary")
    renderer.add_table(
        title=None,
        headers=[
            "Date",
            "Match %",
            "CSV",
            "API",
            "Exact",
            "Family",
            "Fallback",
            "CSV Only",
            "API Only",
        ],
        rows=[
            [
                day.validation_date.isoformat(),
                f"{day.match_percentage:.1f}%",
                str(day.csv_count),
                str(day.api_count),
                str(day.exact_match_count),
                str(day.schedule_set_match_count),
                str(day.project_fallback_match_count),
                str(len(day.csv_only_urls)),
                str(len(day.api_only_urls)),
            ]
            for day in result.day_results
        ],
        column_widths=[0.14, 0.10, 0.08, 0.08, 0.08, 0.12, 0.12, 0.14, 0.14],
    )

    renderer.add_section("Dates Requiring Review")
    if review_rows:
        renderer.add_table(
            title=None,
            headers=["Date", "Match %", "Review Level", "Primary Findings", "Action"],
            rows=review_rows,
            column_widths=[0.12, 0.10, 0.12, 0.40, 0.26],
        )
    else:
        renderer.add_note("No warning or failure dates were found in the selected range.")

    renderer.add_section("Schedules Missing From Calendar API")
    if missing_rows:
        renderer.add_table(
            title=None,
            headers=[
                "Project Name",
                "Schedule Name",
                "CSV Status",
                "Optibus Status",
                "Service",
                "Schedule URL",
            ],
            rows=[
                [
                    row.project_name,
                    row.schedule_name,
                    row.csv_status,
                    row.optibus_status,
                    row.service_name,
                    row.url,
                ]
                for row in missing_rows
            ],
            column_widths=[0.18, 0.16, 0.10, 0.12, 0.14, 0.30],
            links=[
                [None, None, None, None, None, row.url]
                for row in missing_rows
            ],
        )
    else:
        renderer.add_note("No CSV schedules were left unmatched in the Calendar API.")

    renderer.add_section("Schedules Found Only In Calendar API")
    if api_only_rows:
        renderer.add_table(
            title=None,
            headers=[
                "Project Name",
                "Schedule Name",
                "Optibus Status",
                "Service",
                "Calendar",
                "Schedule URL",
            ],
            rows=[
                [
                    row.project_name,
                    row.schedule_name,
                    row.optibus_status,
                    row.service_name,
                    row.calendar_name,
                    row.url,
                ]
                for row in api_only_rows
            ],
            column_widths=[0.18, 0.16, 0.12, 0.14, 0.12, 0.28],
            links=[
                [None, None, None, None, None, row.url]
                for row in api_only_rows
            ],
        )
    else:
        renderer.add_note("No extra Calendar API schedules were found outside the CSV.")

    renderer.add_section("Match Diagnostics")
    renderer.add_table(
        title="Schedule Family Matches",
        headers=["Date", "CSV URL", "API URL"],
        rows=[
            [row[0], row[1], row[2]]
            for row in family_rows
        ] or [["None", "-", "-"]],
        column_widths=[0.14, 0.43, 0.43],
        links=[
            [None, row[1], row[2]]
            for row in family_rows
        ] if family_rows else None,
    )
    renderer.add_table(
        title="Project Fallback Matches To Review",
        headers=["Date", "CSV URL", "API URL"],
        rows=[
            [row[0], row[1], row[2]]
            for row in fallback_rows
        ] or [["None", "-", "-"]],
        column_widths=[0.14, 0.43, 0.43],
        links=[
            [None, row[1], row[2]]
            for row in fallback_rows
        ] if fallback_rows else None,
    )
    if fallback_rows:
        renderer.add_note(
            "Project fallback is now conservative. It is only used when schedule family "
            "metadata is missing on at least one side, so every fallback row should still be reviewed."
        )

    renderer.add_section("Sense Checks")
    if calendar_mismatch_rows:
        renderer.add_table(
            title="Calendar API Day-Of-Week Mismatches",
            headers=["Date", "Project Name", "Schedule Name", "Service", "Calendar Day", "Service Days", "Schedule URL"],
            rows=[
                [row[0], row[1], row[2], row[3], row[4], row[5], row[6]]
                for row in calendar_mismatch_rows
            ],
            column_widths=[0.10, 0.14, 0.14, 0.12, 0.10, 0.12, 0.28],
            links=[
                [None, None, None, None, None, None, row[6]]
                for row in calendar_mismatch_rows
            ],
        )
    else:
        renderer.add_note("No Calendar API day-of-week mismatches were detected.")

    if csv_duplicate_rows:
        renderer.add_table(
            title="CSV Duplicate Project Entries By Date",
            headers=["Date", "Schedules", "CSV Statuses", "Schedule URLs", "Unique URLs"],
            rows=csv_duplicate_rows,
            column_widths=[0.10, 0.24, 0.16, 0.36, 0.14],
        )
    else:
        renderer.add_note("No duplicate CSV project entries were detected for the same date.")


def _format_match_mode(match_mode: str) -> str:
    if match_mode == "smart_project_fallback":
        return "Smart schedule family match"
    return "Exact URL only"


def _summarize_result(result: ValidationResult) -> dict[str, int]:
    denominator_total = sum(max(day.csv_count, day.api_count) for day in result.day_results)
    matched_total = sum(day.matched_count for day in result.day_results)
    return {
        "days_checked": len(result.day_results),
        "passed_days": sum(1 for day in result.day_results if day.status == "pass"),
        "warning_days": sum(1 for day in result.day_results if day.status == "warning"),
        "failed_days": sum(1 for day in result.day_results if day.status == "fail"),
        "csv_only_total": sum(len(day.csv_only_urls) for day in result.day_results),
        "api_only_total": sum(len(day.api_only_urls) for day in result.day_results),
        "schedule_family_total": sum(day.schedule_set_match_count for day in result.day_results),
        "project_fallback_total": sum(day.project_fallback_match_count for day in result.day_results),
        "overall_match_percentage": (
            (matched_total / denominator_total) * 100 if denominator_total else 100.0
        ),
    }


def _build_findings(result: ValidationResult, totals: dict[str, int]) -> list[list[str]]:
    missing_rows = _collect_missing_schedule_rows(result)
    api_only_rows = _collect_api_only_rows(result)
    return [
        [
            "Matched overall",
            f"{totals['overall_match_percentage']:.1f}%",
            "Matched schedules across the whole report using the larger of CSV or API schedule counts per day.",
        ],
        [
            "Dates with issues",
            str(totals["warning_days"] + totals["failed_days"]),
            "Dates that produced warnings or failures and should be reviewed first.",
        ],
        [
            "Missing schedules",
            str(len(missing_rows)),
            "Unique CSV schedules that were not found in the Calendar API after matching rules were applied.",
        ],
        [
            "Extra API schedules",
            str(len(api_only_rows)),
            "Unique Calendar API schedules that did not have a matching CSV schedule.",
        ],
        [
            "Schedule family matches",
            str(totals["schedule_family_total"]),
            "Matches made using Optibus schedule family metadata instead of exact URL equality.",
        ],
        [
            "Project fallback matches",
            str(totals["project_fallback_total"]),
            "Fallback matches where project-level matching was used because schedule family metadata was missing.",
        ],
        [
            "Null API URLs skipped",
            str(result.ignored_api_null_url_count),
            "Calendar API items excluded from URL matching because Optibus returned a null URL.",
        ],
        [
            "Calendar weekday warnings",
            str(len(_collect_calendar_day_mismatch_rows(result))),
            "Schedules whose configured service days do not include the calendar date they were returned for.",
        ],
        [
            "CSV duplicate project warnings",
            str(len(_collect_csv_duplicate_rows(result))),
            "Dates where more than one different CSV schedule URL was present for the same project.",
        ],
    ]


def _build_review_rows(result: ValidationResult) -> list[list[str]]:
    rows: list[list[str]] = []
    for day in result.day_results:
        if day.status == "pass":
            continue

        findings: list[str] = []
        if day.csv_only_urls:
            findings.append(f"{len(day.csv_only_urls)} CSV-only")
        if day.api_only_urls:
            findings.append(f"{len(day.api_only_urls)} API-only")
        if day.schedule_set_match_count:
            findings.append(f"{day.schedule_set_match_count} family match")
        if day.project_fallback_match_count:
            findings.append(f"{day.project_fallback_match_count} fallback match")
        if day.api_null_url_count:
            findings.append(f"{day.api_null_url_count} null API URL skipped")
        if day.calendar_day_mismatches:
            findings.append(f"{len(day.calendar_day_mismatches)} weekday mismatch")
        if day.csv_project_duplicates:
            findings.append(f"{len(day.csv_project_duplicates)} CSV duplicate project")

        action = "Investigate unmatched schedules."
        if day.status == "warning" and day.project_fallback_match_count:
            action = "Verify fallback matches are true equivalents."
        elif day.status == "warning" and day.schedule_set_match_count:
            action = "Review family matches and confirm they are expected variants."
        elif day.calendar_day_mismatches:
            action = "Check whether the service day mismatch is intentional."
        elif day.csv_project_duplicates:
            action = "Check the CSV date ranges and schedule statuses for duplicates."

        rows.append(
            [
                day.validation_date.isoformat(),
                f"{day.match_percentage:.1f}%",
                day.status.upper(),
                ", ".join(findings) or "Review details",
                action,
            ]
        )
    return rows


def _collect_missing_schedule_rows(result: ValidationResult) -> list[_MissingScheduleRow]:
    unique_rows: OrderedDict[str, _MissingScheduleRow] = OrderedDict()
    for day in result.day_results:
        for detail in day.csv_only_details:
            unique_rows.setdefault(
                detail.url,
                _MissingScheduleRow(
                    project_name=detail.project_name or "Unknown",
                    schedule_name=detail.schedule_name or "Unknown",
                    csv_status=detail.csv_status or "Unknown",
                    optibus_status=detail.schedule_status or "Unknown",
                    service_name=detail.service_name or "Unknown",
                    url=detail.url,
                ),
            )
    return list(unique_rows.values())


def _collect_api_only_rows(result: ValidationResult) -> list[_ApiOnlyScheduleRow]:
    unique_rows: OrderedDict[str, _ApiOnlyScheduleRow] = OrderedDict()
    for day in result.day_results:
        for detail in day.api_only_details:
            unique_rows.setdefault(
                detail.url,
                _ApiOnlyScheduleRow(
                    project_name=detail.project_name or "Unknown",
                    schedule_name=detail.schedule_name or "Unknown",
                    optibus_status=detail.schedule_status or "Unknown",
                    service_name=detail.service_name or "Unknown",
                    calendar_name=detail.calendar_name or "Unknown",
                    url=detail.url,
                ),
            )
    return list(unique_rows.values())


def _collect_match_rows(result: ValidationResult, match_type: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for day in result.day_results:
        for pair in day.match_pairs:
            if pair.match_type != match_type:
                continue
            if match_type == "schedule_set":
                rows.append(
                    [
                        day.validation_date.isoformat(),
                        pair.csv_url,
                        pair.api_url,
                    ]
                )
            else:
                rows.append(
                    [
                        day.validation_date.isoformat(),
                        pair.csv_url,
                        pair.api_url,
                    ]
                )
    return rows


def _collect_calendar_day_mismatch_rows(result: ValidationResult) -> list[list[str]]:
    rows: list[list[str]] = []
    for day in result.day_results:
        for detail in day.calendar_day_mismatches:
            rows.append(
                [
                    day.validation_date.isoformat(),
                    detail.project_name,
                    detail.schedule_name,
                    detail.service_name,
                    detail.calendar_day,
                    detail.service_days,
                    detail.url,
                ]
            )
    return rows


def _collect_csv_duplicate_rows(result: ValidationResult) -> list[list[str]]:
    rows: list[list[str]] = []
    for day in result.day_results:
        for detail in day.csv_project_duplicates:
            rows.append(
                [
                    day.validation_date.isoformat(),
                    detail.schedule_names,
                    detail.csv_statuses,
                    detail.schedule_urls,
                    str(detail.url_count),
                ]
            )
    return rows


class _PdfRenderer:
    def __init__(self) -> None:
        self.pages: list[list[str]] = [[]]
        self.page_annotations: list[list[tuple[float, float, float, float, str]]] = [[]]
        self.current_page = 0
        self.cursor_y = PAGE_HEIGHT - MARGIN_TOP

    def add_title(self, text: str) -> None:
        self._ensure_space(34)
        self._draw_text(MARGIN_X, self.cursor_y, text, "F2", 20, COLOR_TEXT)
        self.cursor_y -= 26

    def add_subtitle(self, text: str) -> None:
        self._ensure_space(20)
        self._draw_text(MARGIN_X, self.cursor_y, text, "F1", 10, COLOR_MUTED)
        self.cursor_y -= 18

    def add_section(self, text: str) -> None:
        self.cursor_y -= 6
        self._ensure_space(30)
        self._draw_text(MARGIN_X, self.cursor_y, text, "F2", 14, COLOR_TEXT)
        self._draw_line(MARGIN_X, self.cursor_y - 6, PAGE_WIDTH - MARGIN_X, self.cursor_y - 6, COLOR_BORDER, 1)
        self.cursor_y -= 18

    def add_paragraph(self, text: str) -> None:
        height = self._measure_paragraph(text, CONTENT_WIDTH, 10, 14)
        self._ensure_space(height + 4)
        self._draw_paragraph(MARGIN_X, self.cursor_y, CONTENT_WIDTH, text, "F1", 10, 14, COLOR_TEXT)
        self.cursor_y -= height + 4

    def add_note(self, text: str) -> None:
        height = self._measure_paragraph(text, CONTENT_WIDTH - 20, 9, 13)
        self._ensure_space(height + 18)
        top = self.cursor_y
        box_height = height + 14
        self._draw_rect(MARGIN_X, top - box_height, CONTENT_WIDTH, box_height, fill=COLOR_CARD_FILL, stroke=COLOR_BORDER)
        self._draw_paragraph(MARGIN_X + 10, top - 9, CONTENT_WIDTH - 20, text, "F1", 9, 13, COLOR_TEXT)
        self.cursor_y -= box_height + 8

    def add_metric_cards(self, metrics: list[tuple[str, str, tuple[float, float, float]]], columns: int) -> None:
        gap = 10
        card_width = (CONTENT_WIDTH - (gap * (columns - 1))) / columns
        row_count = (len(metrics) + columns - 1) // columns
        total_height = row_count * 62 + (row_count - 1) * gap
        self._ensure_space(total_height + 8)

        for index, (label, value, accent_color) in enumerate(metrics):
            row = index // columns
            column = index % columns
            x = MARGIN_X + column * (card_width + gap)
            top = self.cursor_y - row * (62 + gap)
            self._draw_rect(x, top - 62, card_width, 62, fill=COLOR_CARD_FILL, stroke=COLOR_BORDER)
            self._draw_rect(x, top - 62, 6, 62, fill=accent_color, stroke=None)
            self._draw_text(x + 14, top - 22, label, "F1", 9, COLOR_MUTED)
            self._draw_text(x + 14, top - 44, value, "F2", 18, COLOR_TEXT)

        self.cursor_y -= total_height + 10

    def add_table(
        self,
        title: str | None,
        headers: list[str],
        rows: list[list[str]],
        column_widths: list[float],
        links: list[list[str | None]] | None = None,
    ) -> None:
        if title:
            self._ensure_space(18)
            self._draw_text(MARGIN_X, self.cursor_y, title, "F2", 11, COLOR_TEXT)
            self.cursor_y -= 14

        absolute_widths = [CONTENT_WIDTH * width for width in column_widths]
        table = _PdfTable(headers=headers, rows=rows, widths=absolute_widths, links=links)
        self._draw_table(table)
        self.cursor_y -= 8

    def render(self) -> bytes:
        objects: list[bytes] = []

        def add_object(data: bytes) -> int:
            objects.append(data)
            return len(objects)

        font_regular_id = add_object(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
        font_bold_id = add_object(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
        page_annotation_object_ids: list[list[int]] = []
        for annotations in self.page_annotations:
            annotation_ids: list[int] = []
            for x1, y1, x2, y2, url in annotations:
                annotation_ids.append(
                    add_object(
                        (
                            f"<< /Type /Annot /Subtype /Link /Rect [{x1:.2f} {y1:.2f} {x2:.2f} {y2:.2f}] "
                            f"/Border [0 0 0] /A << /S /URI /URI ({_escape_pdf_text(url)}) >> >>"
                        ).encode("latin-1")
                    )
                )
            page_annotation_object_ids.append(annotation_ids)
        page_object_ids: list[int] = []

        for page_index, commands in enumerate(self.pages, start=1):
            footer_commands = list(commands)
            footer_commands.extend(self._build_footer_commands(page_index))
            content_stream = "\n".join(footer_commands).encode("latin-1", errors="replace")
            content_object_id = add_object(
                f"<< /Length {len(content_stream)} >>\nstream\n".encode("latin-1")
                + content_stream
                + b"\nendstream"
            )
            annot_ids = page_annotation_object_ids[page_index - 1]
            annots = f"/Annots [{' '.join(f'{annot_id} 0 R' for annot_id in annot_ids)}] " if annot_ids else ""
            page_object_id = add_object(
                (
                    f"<< /Type /Page /Parent {{pages_id}} 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
                    f"/Resources << /Font << /F1 {font_regular_id} 0 R /F2 {font_bold_id} 0 R >> >> "
                    f"{annots}/Contents {content_object_id} 0 R >>"
                ).encode("latin-1")
            )
            page_object_ids.append(page_object_id)

        kids = " ".join(f"{page_id} 0 R" for page_id in page_object_ids)
        pages_object_id = add_object(
            f"<< /Type /Pages /Kids [{kids}] /Count {len(page_object_ids)} >>".encode("latin-1")
        )
        catalog_object_id = add_object(
            f"<< /Type /Catalog /Pages {pages_object_id} 0 R >>".encode("latin-1")
        )

        updated_objects: list[bytes] = []
        for payload in objects:
            if b"{pages_id}" in payload:
                payload = payload.replace(b"{pages_id}", str(pages_object_id).encode("ascii"))
            updated_objects.append(payload)

        pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for object_id, payload in enumerate(updated_objects, start=1):
            offsets.append(len(pdf))
            pdf.extend(f"{object_id} 0 obj\n".encode("ascii"))
            pdf.extend(payload)
            pdf.extend(b"\nendobj\n")

        xref_offset = len(pdf)
        pdf.extend(f"xref\n0 {len(updated_objects) + 1}\n".encode("ascii"))
        pdf.extend(b"0000000000 65535 f \n")
        for offset in offsets[1:]:
            pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
        pdf.extend(
            (
                f"trailer\n<< /Size {len(updated_objects) + 1} /Root {catalog_object_id} 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF"
            ).encode("ascii")
        )
        return bytes(pdf)

    def _draw_table(self, table: "_PdfTable") -> None:
        header_height = table.header_height()
        row_index = 0
        while row_index < len(table.rows):
            self._ensure_space(header_height + 16)
            if self.cursor_y - header_height < MARGIN_BOTTOM:
                self._new_page()

            top = self.cursor_y
            self._draw_table_row(
                top=top,
                height=header_height,
                values=table.header_lines,
                links=None,
                widths=table.widths,
                fills=[COLOR_HEADER_FILL] * len(table.widths),
                font="F2",
                font_size=9,
                text_color=COLOR_TEXT,
            )
            self.cursor_y -= header_height

            while row_index < len(table.rows):
                row_height = table.row_height(row_index)
                if self.cursor_y - row_height < MARGIN_BOTTOM:
                    self._new_page()
                    break

                fill = (1.0, 1.0, 1.0) if row_index % 2 == 0 else (0.98, 0.99, 1.0)
                self._draw_table_row(
                    top=self.cursor_y,
                    height=row_height,
                    values=table.row_lines(row_index),
                    links=table.row_links(row_index),
                    widths=table.widths,
                    fills=[fill] * len(table.widths),
                    font="F1",
                    font_size=8.5,
                    text_color=COLOR_TEXT,
                )
                self.cursor_y -= row_height
                row_index += 1

    def _draw_table_row(
        self,
        top: float,
        height: float,
        values: list[list[str]],
        links: list[str | None] | None,
        widths: list[float],
        fills: list[tuple[float, float, float]],
        font: str,
        font_size: float,
        text_color: tuple[float, float, float],
    ) -> None:
        x = MARGIN_X
        padding_x = 6
        padding_y = 6
        line_height = font_size + 2
        for cell_index, (lines, width, fill) in enumerate(zip(values, widths, fills)):
            self._draw_rect(x, top - height, width, height, fill=fill, stroke=COLOR_BORDER)
            text_y = top - padding_y - font_size
            for index, line in enumerate(lines):
                self._draw_text(
                    x + padding_x,
                    text_y - index * line_height,
                    line,
                    font,
                    font_size,
                    text_color,
                )
            if links and cell_index < len(links) and links[cell_index]:
                self._add_link(x, top - height, x + width, top, links[cell_index] or "")
            x += width

    def _measure_paragraph(self, text: str, width: float, font_size: float, line_height: float) -> float:
        lines = _wrap_text(text, width, font_size)
        return len(lines) * line_height

    def _draw_paragraph(
        self,
        x: float,
        top_y: float,
        width: float,
        text: str,
        font: str,
        font_size: float,
        line_height: float,
        color: tuple[float, float, float],
    ) -> None:
        for index, line in enumerate(_wrap_text(text, width, font_size)):
            self._draw_text(x, top_y - index * line_height, line, font, font_size, color)

    def _draw_text(
        self,
        x: float,
        y: float,
        text: str,
        font: str,
        font_size: float,
        color: tuple[float, float, float],
    ) -> None:
        r, g, b = color
        self.pages[self.current_page].append(
            f"BT /{font} {font_size} Tf {r:.3f} {g:.3f} {b:.3f} rg 1 0 0 1 {x:.2f} {y:.2f} Tm ({_escape_pdf_text(text)}) Tj ET"
        )

    def _draw_rect(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        fill: tuple[float, float, float] | None,
        stroke: tuple[float, float, float] | None,
    ) -> None:
        if fill and stroke:
            fr, fg, fb = fill
            sr, sg, sb = stroke
            command = (
                f"{fr:.3f} {fg:.3f} {fb:.3f} rg "
                f"{sr:.3f} {sg:.3f} {sb:.3f} RG "
                f"{x:.2f} {y:.2f} {width:.2f} {height:.2f} re B"
            )
        elif fill:
            fr, fg, fb = fill
            command = (
                f"{fr:.3f} {fg:.3f} {fb:.3f} rg "
                f"{x:.2f} {y:.2f} {width:.2f} {height:.2f} re f"
            )
        elif stroke:
            sr, sg, sb = stroke
            command = (
                f"{sr:.3f} {sg:.3f} {sb:.3f} RG "
                f"{x:.2f} {y:.2f} {width:.2f} {height:.2f} re S"
            )
        else:
            return
        self.pages[self.current_page].append(command)

    def _draw_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: tuple[float, float, float],
        width: float,
    ) -> None:
        r, g, b = color
        self.pages[self.current_page].append(
            f"{width:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S"
        )

    def _ensure_space(self, height: float) -> None:
        if self.cursor_y - height < MARGIN_BOTTOM:
            self._new_page()

    def _new_page(self) -> None:
        self.pages.append([])
        self.page_annotations.append([])
        self.current_page += 1
        self.cursor_y = PAGE_HEIGHT - MARGIN_TOP

    def _add_link(self, x1: float, y1: float, x2: float, y2: float, url: str) -> None:
        self.page_annotations[self.current_page].append((x1, y1, x2, y2, url))

    def _build_footer_commands(self, page_number: int) -> list[str]:
        footer_text = f"Page {page_number}"
        return [
            f"0.80 0.84 0.88 RG {MARGIN_X:.2f} {MARGIN_BOTTOM - 10:.2f} m {PAGE_WIDTH - MARGIN_X:.2f} {MARGIN_BOTTOM - 10:.2f} l S",
            (
                f"BT /F1 8 Tf {COLOR_MUTED[0]:.3f} {COLOR_MUTED[1]:.3f} {COLOR_MUTED[2]:.3f} rg "
                f"1 0 0 1 {PAGE_WIDTH - MARGIN_X - 30:.2f} {MARGIN_BOTTOM - 24:.2f} Tm "
                f"({_escape_pdf_text(footer_text)}) Tj ET"
            ),
        ]


class _PdfTable:
    def __init__(
        self,
        headers: list[str],
        rows: list[list[str]],
        widths: list[float],
        links: list[list[str | None]] | None = None,
    ) -> None:
        self.headers = headers
        self.rows = rows
        self.widths = widths
        self.links = links or [[None for _ in headers] for _ in rows]
        self.header_lines = [
            _wrap_text(header, width - 12, 9)
            for header, width in zip(headers, widths)
        ]
        self._row_lines = [
            [
                _wrap_text(str(value), width - 12, 8.5)
                for value, width in zip(row, widths)
            ]
            for row in rows
        ]

    def header_height(self) -> float:
        return self._height_for_lines(self.header_lines, 9)

    def row_height(self, index: int) -> float:
        return self._height_for_lines(self._row_lines[index], 8.5)

    def row_lines(self, index: int) -> list[list[str]]:
        return self._row_lines[index]

    def row_links(self, index: int) -> list[str | None]:
        return self.links[index]

    @staticmethod
    def _height_for_lines(lines_by_cell: list[list[str]], font_size: float) -> float:
        max_lines = max((len(lines) for lines in lines_by_cell), default=1)
        return max(24, 12 + max_lines * (font_size + 2))


def _wrap_text(text: str, width: float, font_size: float) -> list[str]:
    safe_text = text or "-"
    approx_char_width = max(1, int(width / max(font_size * 0.52, 1)))
    return textwrap.wrap(safe_text, width=approx_char_width, break_long_words=True, break_on_hyphens=False) or ["-"]


def _escape_pdf_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
