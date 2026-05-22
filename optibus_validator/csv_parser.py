from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from optibus_validator.models import CsvScheduleEntry
from optibus_validator.utils import normalize_url

SUPPORTED_DATE_FORMATS = (
    "%d/%m/%Y",
    "%d/%m/%y",
    "%Y-%m-%d",
    "%y-%m-%d",
    "%d-%m-%Y",
    "%d-%m-%y",
)


class CsvParseError(ValueError):
    """Raised when the uploaded CSV cannot be parsed."""


def parse_csv_upload(
    file_bytes: bytes,
    start_column: str = "Start",
    end_column: str = "End",
    url_column: str = "Optibus Link",
    status_column: str = "Status",
    allowed_statuses: tuple[str, ...] | list[str] | None = ("live", "pending"),
) -> list[CsvScheduleEntry]:
    reader = _build_reader(file_bytes)
    headers = reader.fieldnames or []

    missing_columns = [
        column
        for column in (start_column, end_column, url_column, status_column)
        if column not in headers
    ]
    if missing_columns:
        raise CsvParseError(
            f"Missing required columns: {', '.join(missing_columns)}"
        )

    entries: list[CsvScheduleEntry] = []
    allowed_status_values = (
        {status.casefold() for status in allowed_statuses}
        if allowed_statuses
        else None
    )
    for row_number, row in enumerate(reader, start=2):
        status_value = (row.get(status_column) or "").strip().casefold()
        if allowed_status_values is not None and status_value not in allowed_status_values:
            continue

        raw_url = (row.get(url_column) or "").strip()
        if not raw_url:
            continue

        start_value = (row.get(start_column) or "").strip()
        end_value = (row.get(end_column) or "").strip()
        if not start_value or not end_value:
            raise CsvParseError(
                f"Row {row_number} is missing a start or end date."
            )

        start_date = parse_date(start_value)
        end_date = parse_date(end_value)
        if end_date < start_date:
            raise CsvParseError(
                f"Row {row_number} has an end date before the start date."
            )

        entries.append(
            CsvScheduleEntry(
                row_number=row_number,
                start_date=start_date,
                end_date=end_date,
                url=normalize_url(raw_url),
                route=(row.get("Route") or "").strip() or None,
                depot=(row.get("Depot") or "").strip() or None,
                project_reference=(row.get("Project Reference") or "").strip() or None,
                csv_status=status_value.title(),
            )
        )

    if not entries:
        raise CsvParseError("No schedule URLs were found in the uploaded CSV.")

    return entries


def extract_csv_status_options(
    file_bytes: bytes,
    status_column: str = "Status",
) -> list[str]:
    reader = _build_reader(file_bytes)
    headers = reader.fieldnames or []
    if status_column not in headers:
        raise CsvParseError(f"Missing required columns: {status_column}")

    statuses: dict[str, str] = {}
    for row in reader:
        raw_status = (row.get(status_column) or "").strip()
        if not raw_status:
            continue
        statuses.setdefault(raw_status.casefold(), raw_status)
    return [statuses[key] for key in sorted(statuses)]


def parse_date(raw_value: str) -> date:
    for date_format in SUPPORTED_DATE_FORMATS:
        try:
            return datetime.strptime(raw_value, date_format).date()
        except ValueError:
            continue
    raise CsvParseError(f"Unsupported date value: {raw_value}")


def iter_dates(start_date: date, end_date: date):
    current_date = start_date
    while current_date <= end_date:
        yield current_date
        current_date += timedelta(days=1)


def _build_reader(file_bytes: bytes) -> csv.DictReader:
    text = file_bytes.decode("utf-8-sig")
    sample = text[:4096]
    dialect = csv.Sniffer().sniff(sample) if sample.strip() else csv.excel
    return csv.DictReader(io.StringIO(text), dialect=dialect)
