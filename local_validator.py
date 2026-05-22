from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from optibus_validator.csv_parser import CsvParseError, parse_csv_upload, parse_date
from optibus_validator.optibus_api import OptibusApiError, OptibusClient
from optibus_validator.reporting import build_pdf_report
from optibus_validator.validator import (
    MATCH_MODE_EXACT,
    MATCH_MODE_SMART,
    validate_schedule_urls,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compare schedule URLs from a Service Change Log CSV against the Optibus "
            "Calendar API for a selected date range."
        )
    )
    parser.add_argument(
        "--csv",
        required=True,
        help="Path to the Service Change Log CSV file.",
    )
    parser.add_argument(
        "--start-date",
        required=True,
        help="Validation start date in YYYY-MM-DD format.",
    )
    parser.add_argument(
        "--end-date",
        required=True,
        help="Validation end date in YYYY-MM-DD format.",
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("OPTIBUS_BASE_URL", ""),
        help="Optibus tenant base URL. Can also come from OPTIBUS_BASE_URL.",
    )
    parser.add_argument(
        "--client-id",
        default=os.getenv("OPTIBUS_CLIENT_ID", ""),
        help="Optibus client ID. Can also come from OPTIBUS_CLIENT_ID.",
    )
    parser.add_argument(
        "--client-secret",
        default=os.getenv("OPTIBUS_CLIENT_SECRET", ""),
        help="Optibus client secret. Can also come from OPTIBUS_CLIENT_SECRET.",
    )
    parser.add_argument(
        "--calendar-id",
        action="append",
        default=[],
        help=(
            "Calendar ID to include. Repeat this option to filter multiple calendars. "
            "If omitted, all calendars are included."
        ),
    )
    parser.add_argument(
        "--match-mode",
        choices=[MATCH_MODE_SMART, MATCH_MODE_EXACT],
        default=MATCH_MODE_SMART,
        help="Comparison mode to use.",
    )
    parser.add_argument(
        "--report-output",
        help="Optional path to save the PDF report.",
    )
    parser.add_argument(
        "--include-status",
        action="append",
        default=[],
        help=(
            "CSV status to include. Repeat to include multiple statuses. "
            "Defaults to Live and Pending."
        ),
    )
    parser.add_argument(
        "--show-calendars",
        action="store_true",
        help="Print the calendars visible to the API client before validation.",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if not args.base_url or not args.client_id or not args.client_secret:
        parser.error(
            "--base-url, --client-id, and --client-secret are required unless set via environment variables."
        )

    csv_path = Path(args.csv)
    if not csv_path.exists():
        parser.error(f"CSV file not found: {csv_path}")

    start_date = parse_date(args.start_date)
    end_date = parse_date(args.end_date)
    if end_date < start_date:
        parser.error("--end-date must be on or after --start-date.")

    try:
        selected_csv_statuses = args.include_status or ["Live", "Pending"]
        csv_entries = parse_csv_upload(
            csv_path.read_bytes(),
            allowed_statuses=selected_csv_statuses,
        )
    except CsvParseError as exc:
        print(f"CSV parse error: {exc}", file=sys.stderr)
        return 1

    client = OptibusClient(
        base_url=args.base_url,
        client_id=args.client_id,
        client_secret=args.client_secret,
    )

    try:
        calendars = client.get_calendars()
        calendar_lookup = {item["id"]: _calendar_label(item) for item in calendars}
        if args.show_calendars:
            print("Available calendars:")
            for calendar_id, label in calendar_lookup.items():
                print(f"- {calendar_id}: {label}")
            print()

        raw_api_services = client.get_calendar_services(
            start_date=start_date,
            end_date=end_date,
            calendar_ids=args.calendar_id,
        )
        csv_entries = client.enrich_csv_entries(csv_entries)
        api_entries = client.parse_calendar_services(
            payload=raw_api_services,
            calendar_lookup=calendar_lookup,
        )
        api_entries = client.enrich_api_entries(api_entries)
    except OptibusApiError as exc:
        print(f"Optibus API error: {exc}", file=sys.stderr)
        return 1

    result = validate_schedule_urls(
        csv_entries=csv_entries,
        api_entries=api_entries,
        start_date=start_date,
        end_date=end_date,
        selected_calendar_ids=args.calendar_id,
        selected_csv_statuses=selected_csv_statuses,
        match_mode=args.match_mode,
    )

    _print_summary(result)

    report_pdf = build_pdf_report(result)
    if args.report_output:
        report_path = Path(args.report_output)
        report_path.write_bytes(report_pdf)
        print(f"\nReport written to {report_path}")

    return 0


def _calendar_label(item: dict) -> str:
    description = item.get("description")
    if description:
        return f"{item['name']} ({description})"
    return str(item["name"])


def _print_summary(result) -> None:
    passed_days = sum(1 for day in result.day_results if day.status == "pass")
    warning_days = sum(1 for day in result.day_results if day.status == "warning")
    failed_days = sum(1 for day in result.day_results if day.status == "fail")

    print("Optibus Calendar Validation")
    print(f"- Date range: {result.start_date} to {result.end_date}")
    print(f"- Match mode: {result.match_mode}")
    print(
        f"- Calendars: {', '.join(result.selected_calendar_ids) if result.selected_calendar_ids else 'All calendars'}"
    )
    print(f"- Days checked: {len(result.day_results)}")
    print(f"- Passed: {passed_days}")
    print(f"- Warnings: {warning_days}")
    print(f"- Failed: {failed_days}")
    print(f"- API null URL items skipped: {result.ignored_api_null_url_count}")
    print()

    for day in result.day_results:
        print(
            f"{day.validation_date.isoformat()} | status={day.status} | "
            f"csv={day.csv_count} | api={day.api_count} | "
            f"exact={day.exact_match_count} | schedule_family={day.schedule_set_match_count} | "
            f"fallback={day.project_fallback_match_count} | "
            f"csv_only={len(day.csv_only_urls)} | api_only={len(day.api_only_urls)}"
        )


if __name__ == "__main__":
    raise SystemExit(main())
