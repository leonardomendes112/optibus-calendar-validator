from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass(frozen=True)
class UrlIdentity:
    raw_url: str
    normalized_url: str
    project_id: str | None
    schedule_id: str | None


@dataclass(frozen=True)
class CsvScheduleEntry:
    row_number: int
    start_date: date
    end_date: date
    url: UrlIdentity
    schedule_set_id: str | None = None
    schedule_set_name: str | None = None
    service_optibus_id: str | None = None
    service_name: str | None = None
    service_days_of_week: tuple[int, ...] | None = None
    route: str | None = None
    depot: str | None = None
    project_reference: str | None = None
    csv_status: str | None = None
    schedule_status: str | None = None


@dataclass(frozen=True)
class ApiScheduleEntry:
    optibus_id: str
    active_date: date
    calendar_id: str
    calendar_name: str | None
    url: UrlIdentity | None
    schedule_set_id: str | None
    schedule_set_name: str | None
    service_optibus_id: str | None
    service_days_of_week: tuple[int, ...] | None
    schedule_name: str | None
    service_name: str | None
    project_name: str | None
    project_status: str | None
    raw_payload: dict[str, Any]
    schedule_status: str | None = None


@dataclass(frozen=True)
class MatchPair:
    csv_url: str
    api_url: str
    match_type: str
    schedule_set_id: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class CsvOnlyScheduleDetail:
    url: str
    schedule_name: str | None = None
    project_name: str | None = None
    csv_status: str | None = None
    schedule_status: str | None = None
    service_name: str | None = None


@dataclass(frozen=True)
class ApiOnlyScheduleDetail:
    url: str
    schedule_name: str | None = None
    project_name: str | None = None
    schedule_status: str | None = None
    service_name: str | None = None
    calendar_name: str | None = None


@dataclass(frozen=True)
class CalendarDayMismatchDetail:
    schedule_name: str
    project_name: str
    service_name: str
    calendar_day: str
    service_days: str
    url: str


@dataclass(frozen=True)
class CsvProjectDuplicateDetail:
    schedule_names: str
    csv_statuses: str
    url_count: int
    schedule_urls: str


@dataclass
class DayValidationResult:
    validation_date: date
    csv_urls: list[str] = field(default_factory=list)
    api_urls: list[str] = field(default_factory=list)
    matched_urls: list[str] = field(default_factory=list)
    csv_only_urls: list[str] = field(default_factory=list)
    csv_only_details: list[CsvOnlyScheduleDetail] = field(default_factory=list)
    api_only_urls: list[str] = field(default_factory=list)
    api_only_details: list[ApiOnlyScheduleDetail] = field(default_factory=list)
    match_pairs: list[MatchPair] = field(default_factory=list)
    calendar_day_mismatches: list[CalendarDayMismatchDetail] = field(default_factory=list)
    csv_project_duplicates: list[CsvProjectDuplicateDetail] = field(default_factory=list)
    csv_count: int = 0
    api_count: int = 0
    matched_count: int = 0
    match_percentage: float = 0.0
    exact_match_count: int = 0
    schedule_set_match_count: int = 0
    project_fallback_match_count: int = 0
    api_null_url_count: int = 0
    csv_duplicate_count: int = 0
    status: str = "pass"


@dataclass
class ValidationResult:
    start_date: date
    end_date: date
    match_mode: str
    day_results: list[DayValidationResult]
    selected_calendar_ids: list[str]
    selected_csv_statuses: list[str]
    ignored_api_null_url_count: int
