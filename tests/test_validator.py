from __future__ import annotations

import unittest
from datetime import date

from optibus_validator.csv_parser import extract_csv_status_options, parse_csv_upload, parse_date
from optibus_validator.models import ApiScheduleEntry, CsvScheduleEntry
from optibus_validator.reporting import build_pdf_report
from optibus_validator.utils import normalize_url
from optibus_validator.validator import (
    MATCH_MODE_EXACT,
    MATCH_MODE_SMART,
    validate_schedule_urls,
)


def make_csv_entry(
    row_number: int,
    start_date: date,
    end_date: date,
    raw_url: str,
    schedule_set_id: str | None = None,
    service_days_of_week: tuple[int, ...] | None = None,
    csv_status: str | None = None,
    schedule_status: str | None = None,
    schedule_set_name: str | None = None,
    service_name: str | None = None,
) -> CsvScheduleEntry:
    return CsvScheduleEntry(
        row_number=row_number,
        start_date=start_date,
        end_date=end_date,
        url=normalize_url(raw_url),
        schedule_set_id=schedule_set_id,
        service_days_of_week=service_days_of_week,
        csv_status=csv_status,
        schedule_status=schedule_status,
        schedule_set_name=schedule_set_name,
        service_name=service_name,
    )


def make_api_entry(
    active_date: date,
    raw_url: str | None,
    calendar_id: str = "1",
    optibus_id: str = "optibus-id",
    schedule_set_id: str | None = None,
    service_days_of_week: tuple[int, ...] | None = None,
    schedule_status: str | None = None,
) -> ApiScheduleEntry:
    return ApiScheduleEntry(
        optibus_id=optibus_id,
        active_date=active_date,
        calendar_id=calendar_id,
        calendar_name="Operational",
        url=normalize_url(raw_url) if raw_url else None,
        schedule_set_id=schedule_set_id,
        schedule_set_name=None,
        service_optibus_id=None,
        service_days_of_week=service_days_of_week,
        schedule_name=None,
        service_name=None,
        project_name=None,
        project_status=None,
        raw_payload={},
        schedule_status=schedule_status,
    )


class ValidatorTests(unittest.TestCase):
    def test_parse_csv_filters_to_live_and_pending_status(self):
        csv_bytes = (
            "Start,End,Optibus Link,Status\n"
            "10/5/25,11/5/25,https://example.optibus.co/project/a/schedules/one/gantt,Live\n"
            "10/5/25,11/5/25,https://example.optibus.co/project/a/schedules/two/gantt,Pending\n"
            "10/5/25,11/5/25,https://example.optibus.co/project/a/schedules/three/gantt,Archive\n"
        ).encode("utf-8")

        entries = parse_csv_upload(csv_bytes)

        self.assertEqual(len(entries), 2)
        self.assertEqual(
            [entry.url.normalized_url for entry in entries],
            [
                "https://example.optibus.co/project/a/schedules/one/gantt",
                "https://example.optibus.co/project/a/schedules/two/gantt",
            ],
        )
        self.assertEqual([entry.csv_status for entry in entries], ["Live", "Pending"])

    def test_parse_date_supports_two_digit_years(self):
        self.assertEqual(parse_date("10/5/25"), date(2025, 5, 10))

    def test_extract_csv_status_options_returns_unique_statuses(self):
        csv_bytes = (
            "Start,End,Optibus Link,Status\n"
            "10/5/25,11/5/25,https://example.optibus.co/project/a/schedules/one/gantt,Live\n"
            "10/5/25,11/5/25,https://example.optibus.co/project/a/schedules/two/gantt,Pending\n"
            "10/5/25,11/5/25,https://example.optibus.co/project/a/schedules/three/gantt,Draft\n"
            "10/5/25,11/5/25,https://example.optibus.co/project/a/schedules/four/gantt,live\n"
        ).encode("utf-8")

        statuses = extract_csv_status_options(csv_bytes)

        self.assertEqual(statuses, ["Draft", "Live", "Pending"])

    def test_normalize_url_strips_query_and_trailing_slash(self):
        identity = normalize_url(
            "https://TUK-LONDON.optibus.co/project/56p1kqc/schedules/18m8qhfXHk/gantt/?type=duties"
        )
        self.assertEqual(
            identity.normalized_url,
            "https://tuk-london.optibus.co/project/56p1kqc/schedules/18m8qhfXHk/gantt",
        )
        self.assertEqual(identity.project_id, "56p1kqc")
        self.assertEqual(identity.schedule_id, "18m8qhfXHk")

    def test_exact_match_mode_flags_different_schedule_ids(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2025, 6, 21),
                end_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/18m8qhfXHk/gantt?type=duties",
            )
        ]
        api_entries = [
            make_api_entry(
                active_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/pSYoHdK5EV/gantt",
            )
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=api_entries,
            start_date=date(2025, 6, 21),
            end_date=date(2025, 6, 21),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_EXACT,
        )

        day = result.day_results[0]
        self.assertEqual(day.status, "fail")
        self.assertEqual(day.exact_match_count, 0)
        self.assertEqual(day.project_fallback_match_count, 0)
        self.assertEqual(len(day.csv_only_urls), 1)
        self.assertEqual(len(day.api_only_urls), 1)

    def test_exact_mode_flags_schedule_set_siblings_with_different_urls(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2026, 5, 11),
                end_date=date(2026, 5, 11),
                raw_url="https://tuk-london.optibus.co/project/60cndp4/schedules/SbAnVDSAlm/gantt?type=duties",
                schedule_set_id="yNpYRWk7K",
                service_days_of_week=(7,),
            )
        ]
        api_entries = [
            make_api_entry(
                active_date=date(2026, 5, 11),
                raw_url="https://tuk-london.optibus.co/project/60cndp4/schedules/B9PuxwHSgI/gantt",
                optibus_id="B9PuxwHSgI",
                schedule_set_id="yNpYRWk7K",
                service_days_of_week=(2, 3, 4, 5, 6),
            )
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=api_entries,
            start_date=date(2026, 5, 11),
            end_date=date(2026, 5, 11),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_EXACT,
        )
        day = result.day_results[0]
        self.assertEqual(day.status, "fail")
        self.assertEqual(day.exact_match_count, 0)
        self.assertEqual(day.schedule_set_match_count, 0)
        self.assertEqual(day.csv_count, 1)
        self.assertEqual(day.api_count, 1)
        self.assertFalse(day.csv_only_urls)
        self.assertEqual(len(day.api_only_urls), 1)

    def test_csv_only_schedule_is_ignored_on_non_operating_day(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2026, 5, 9),
                end_date=date(2026, 5, 11),
                raw_url="https://tuk-london.optibus.co/project/5vl2fkm/schedules/tdnGialfgF/gantt",
                service_days_of_week=(2, 3, 4, 5, 6),
            )
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=[],
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 10),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_SMART,
        )

        day = result.day_results[0]
        self.assertEqual(day.status, "pass")
        self.assertEqual(day.csv_count, 1)
        self.assertFalse(day.csv_only_urls)
        self.assertFalse(day.api_only_urls)

    def test_smart_mode_can_match_same_project_variant(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2025, 6, 21),
                end_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/18m8qhfXHk/gantt",
                schedule_set_id="schedule-set-1",
            )
        ]
        api_entries = [
            make_api_entry(
                active_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/pSYoHdK5EV/gantt",
                optibus_id="pSYoHdK5EV",
                schedule_set_id="schedule-set-1",
            )
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=api_entries,
            start_date=date(2025, 6, 21),
            end_date=date(2025, 6, 21),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_SMART,
        )

        day = result.day_results[0]
        self.assertEqual(day.status, "warning")
        self.assertEqual(day.exact_match_count, 0)
        self.assertEqual(day.schedule_set_match_count, 1)
        self.assertEqual(day.project_fallback_match_count, 0)
        self.assertFalse(day.csv_only_urls)
        self.assertFalse(day.api_only_urls)

    def test_project_fallback_only_runs_when_schedule_family_data_is_missing(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2025, 6, 21),
                end_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/csv-one/gantt",
                schedule_set_id="csv-family",
            )
        ]
        api_entries = [
            make_api_entry(
                active_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/api-one/gantt",
                optibus_id="api-one",
                schedule_set_id="api-family",
            )
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=api_entries,
            start_date=date(2025, 6, 21),
            end_date=date(2025, 6, 21),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_SMART,
        )

        day = result.day_results[0]
        self.assertEqual(day.schedule_set_match_count, 0)
        self.assertEqual(day.project_fallback_match_count, 0)
        self.assertEqual(day.status, "fail")
        self.assertEqual(len(day.api_only_urls), 1)

    def test_project_fallback_can_match_when_schedule_family_data_is_missing(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2025, 6, 21),
                end_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/csv-one/gantt",
                service_days_of_week=(7,),
            )
        ]
        api_entries = [
            make_api_entry(
                active_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/api-one/gantt",
                optibus_id="api-one",
                schedule_set_id=None,
            )
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=api_entries,
            start_date=date(2025, 6, 21),
            end_date=date(2025, 6, 21),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_SMART,
        )

        day = result.day_results[0]
        self.assertEqual(day.schedule_set_match_count, 0)
        self.assertEqual(day.project_fallback_match_count, 1)
        self.assertEqual(day.status, "warning")
        self.assertFalse(day.csv_only_urls)
        self.assertFalse(day.api_only_urls)

    def test_smart_mode_matches_schedule_set_siblings_across_service_days(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2026, 5, 11),
                end_date=date(2026, 5, 11),
                raw_url="https://tuk-london.optibus.co/project/60cndp4/schedules/SbAnVDSAlm/gantt?type=duties",
                schedule_set_id="yNpYRWk7K",
                service_days_of_week=(7,),
            )
        ]
        api_entries = [
            make_api_entry(
                active_date=date(2026, 5, 11),
                raw_url="https://tuk-london.optibus.co/project/60cndp4/schedules/B9PuxwHSgI/gantt",
                optibus_id="B9PuxwHSgI",
                schedule_set_id="yNpYRWk7K",
                service_days_of_week=(2, 3, 4, 5, 6),
            )
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=api_entries,
            start_date=date(2026, 5, 11),
            end_date=date(2026, 5, 11),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_SMART,
        )

        day = result.day_results[0]
        self.assertEqual(day.status, "warning")
        self.assertEqual(day.exact_match_count, 0)
        self.assertEqual(day.schedule_set_match_count, 1)
        self.assertEqual(day.project_fallback_match_count, 0)
        self.assertFalse(day.csv_only_urls)
        self.assertFalse(day.api_only_urls)

    def test_api_null_url_items_are_reported(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2025, 6, 21),
                end_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/18m8qhfXHk/gantt",
            )
        ]
        api_entries = [make_api_entry(active_date=date(2025, 6, 21), raw_url=None)]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=api_entries,
            start_date=date(2025, 6, 21),
            end_date=date(2025, 6, 21),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_EXACT,
        )

        day = result.day_results[0]
        self.assertEqual(day.api_null_url_count, 1)
        self.assertEqual(result.ignored_api_null_url_count, 1)

    def test_calendar_day_mismatch_is_reported(self):
        api_entries = [
            make_api_entry(
                active_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/api-one/gantt",
                service_days_of_week=(2, 3, 4, 5, 6),
            )
        ]

        result = validate_schedule_urls(
            csv_entries=[],
            api_entries=api_entries,
            start_date=date(2025, 6, 21),
            end_date=date(2025, 6, 21),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_SMART,
        )

        day = result.day_results[0]
        self.assertEqual(len(day.calendar_day_mismatches), 1)
        self.assertEqual(day.status, "fail")
        self.assertEqual(day.calendar_day_mismatches[0].calendar_day, "Sat")
        self.assertEqual(day.calendar_day_mismatches[0].service_days, "Mon, Tue, Wed, Thu, Fri")

    def test_csv_duplicate_project_entries_are_reported(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2025, 6, 21),
                end_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/one/gantt",
                csv_status="Live",
                schedule_set_name="BCS10001",
            ),
            make_csv_entry(
                row_number=3,
                start_date=date(2025, 6, 21),
                end_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/two/gantt",
                csv_status="Pending",
                schedule_set_name="BCS10002",
            ),
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=[],
            start_date=date(2025, 6, 21),
            end_date=date(2025, 6, 21),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_SMART,
        )

        day = result.day_results[0]
        self.assertEqual(len(day.csv_project_duplicates), 1)
        self.assertEqual(day.csv_project_duplicates[0].url_count, 2)
        self.assertIn(
            "https://tuk-london.optibus.co/project/56p1kqc/schedules/one/gantt",
            day.csv_project_duplicates[0].schedule_urls,
        )

    def test_pdf_report_includes_missing_schedule_table(self):
        csv_entries = [
            make_csv_entry(
                row_number=2,
                start_date=date(2025, 6, 21),
                end_date=date(2025, 6, 21),
                raw_url="https://tuk-london.optibus.co/project/56p1kqc/schedules/missing-one/gantt",
                csv_status="Live",
                schedule_status="locked",
                schedule_set_name="BCS30126",
                service_name="Mon - Fri",
            )
        ]

        result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=[],
            start_date=date(2025, 6, 21),
            end_date=date(2025, 6, 21),
            selected_calendar_ids=["1"],
            match_mode=MATCH_MODE_SMART,
        )

        report_pdf = build_pdf_report(result)

        self.assertTrue(report_pdf.startswith(b"%PDF-"))
        self.assertIn(b"Schedules Missing From Calendar API", report_pdf)
        self.assertIn(b"BCS30126", report_pdf)
        self.assertIn(b"Live", report_pdf)
        self.assertIn(b"locked", report_pdf)
        self.assertIn(
            b"https://tuk-london.optibus.co/project/56p1kqc/schedules/missing-one/gantt",
            report_pdf,
        )


if __name__ == "__main__":
    unittest.main()
