from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from optibus_validator.csv_parser import iter_dates
from optibus_validator.models import (
    ApiScheduleEntry,
    ApiOnlyScheduleDetail,
    CalendarDayMismatchDetail,
    CsvOnlyScheduleDetail,
    CsvProjectDuplicateDetail,
    CsvScheduleEntry,
    DayValidationResult,
    MatchPair,
    ValidationResult,
)

MATCH_MODE_EXACT = "exact_url"
MATCH_MODE_SMART = "smart_project_fallback"


def validate_schedule_urls(
    csv_entries: list[CsvScheduleEntry],
    api_entries: list[ApiScheduleEntry],
    start_date: date,
    end_date: date,
    selected_calendar_ids: list[str],
    selected_csv_statuses: list[str] | None = None,
    match_mode: str = MATCH_MODE_SMART,
) -> ValidationResult:
    csv_urls_by_day: dict[date, list[CsvScheduleEntry]] = defaultdict(list)
    api_entries_by_day: dict[date, list[ApiScheduleEntry]] = defaultdict(list)

    for csv_entry in csv_entries:
        effective_start = max(start_date, csv_entry.start_date)
        effective_end = min(end_date, csv_entry.end_date)
        if effective_end < effective_start:
            continue
        for active_date in iter_dates(effective_start, effective_end):
            csv_urls_by_day[active_date].append(csv_entry)

    ignored_api_null_url_count = 0
    for api_entry in api_entries:
        if not (start_date <= api_entry.active_date <= end_date):
            continue
        api_entries_by_day[api_entry.active_date].append(api_entry)
        if api_entry.url is None:
            ignored_api_null_url_count += 1

    day_results: list[DayValidationResult] = []
    for active_date in iter_dates(start_date, end_date):
        csv_day_entries = csv_urls_by_day.get(active_date, [])
        api_day_entries = api_entries_by_day.get(active_date, [])
        day_results.append(
            _build_day_result(
                active_date=active_date,
                csv_day_entries=csv_day_entries,
                api_day_entries=api_day_entries,
                match_mode=match_mode,
            )
        )

    return ValidationResult(
        start_date=start_date,
        end_date=end_date,
        match_mode=match_mode,
        day_results=day_results,
        selected_calendar_ids=selected_calendar_ids,
        selected_csv_statuses=selected_csv_statuses or [],
        ignored_api_null_url_count=ignored_api_null_url_count,
    )


def _build_day_result(
    active_date: date,
    csv_day_entries: list[CsvScheduleEntry],
    api_day_entries: list[ApiScheduleEntry],
    match_mode: str,
) -> DayValidationResult:
    csv_counter = Counter(entry.url.normalized_url for entry in csv_day_entries)
    api_counter = Counter(
        entry.url.normalized_url for entry in api_day_entries if entry.url is not None
    )

    csv_identity_map = {
        entry.url.normalized_url: entry.url
        for entry in csv_day_entries
    }
    api_identity_map = {
        entry.url.normalized_url: entry.url
        for entry in api_day_entries
        if entry.url is not None
    }

    exact_matches = sorted(set(csv_counter) & set(api_counter))
    match_pairs = [
        MatchPair(
            csv_url=url,
            api_url=url,
            match_type="exact",
            schedule_set_id=_find_csv_schedule_set_id(csv_day_entries, url),
            project_id=csv_identity_map[url].project_id,
        )
        for url in exact_matches
    ]

    remaining_csv = set(csv_counter) - set(exact_matches)
    remaining_api = set(api_counter) - set(exact_matches)
    schedule_set_matches: list[MatchPair] = []
    project_fallback_matches: list[MatchPair] = []

    if match_mode == MATCH_MODE_SMART:
        csv_by_schedule_set = _group_by_schedule_set(remaining_csv, csv_day_entries)
        api_by_schedule_set = _group_by_schedule_set(remaining_api, api_day_entries)
        for schedule_set_id in sorted(set(csv_by_schedule_set) & set(api_by_schedule_set)):
            csv_urls = csv_by_schedule_set[schedule_set_id]
            api_urls = api_by_schedule_set[schedule_set_id]
            if len(csv_urls) == 1 and len(api_urls) == 1:
                csv_url = csv_urls[0]
                api_url = api_urls[0]
                schedule_set_matches.append(
                    MatchPair(
                        csv_url=csv_url,
                        api_url=api_url,
                        match_type="schedule_set",
                        schedule_set_id=schedule_set_id,
                        project_id=csv_identity_map[csv_url].project_id,
                    )
                )
                remaining_csv.remove(csv_url)
                remaining_api.remove(api_url)

        csv_fallback_candidates = _filter_project_fallback_csv_urls(
            active_date,
            remaining_csv,
            csv_day_entries,
        )
        csv_by_project = _group_by_project(csv_fallback_candidates, csv_identity_map)
        api_by_project = _group_by_project(remaining_api, api_identity_map)
        for project_id in sorted(set(csv_by_project) & set(api_by_project)):
            csv_urls = csv_by_project[project_id]
            api_urls = api_by_project[project_id]
            if len(csv_urls) == 1 and len(api_urls) == 1:
                csv_url = csv_urls[0]
                api_url = api_urls[0]
                if not _can_use_project_fallback(
                    csv_url=csv_url,
                    api_url=api_url,
                    csv_day_entries=csv_day_entries,
                    api_day_entries=api_day_entries,
                ):
                    continue
                project_fallback_matches.append(
                    MatchPair(
                        csv_url=csv_url,
                        api_url=api_url,
                        match_type="project_fallback",
                        schedule_set_id=_find_csv_schedule_set_id(csv_day_entries, csv_url),
                        project_id=project_id,
                    )
                )
                remaining_csv.remove(csv_url)
                remaining_api.remove(api_url)

    match_pairs.extend(schedule_set_matches)
    match_pairs.extend(project_fallback_matches)
    matched_urls = sorted(
        {pair.csv_url for pair in match_pairs if pair.match_type == "exact"}
        | {pair.api_url for pair in schedule_set_matches}
        | {pair.api_url for pair in project_fallback_matches}
    )

    csv_only_urls = _filter_csv_only_urls(active_date, remaining_csv, csv_day_entries)
    csv_only_details = _build_csv_only_details(csv_only_urls, csv_day_entries)
    api_only_urls = sorted(remaining_api)
    api_only_details = _build_api_only_details(api_only_urls, api_day_entries)
    calendar_day_mismatches = _build_calendar_day_mismatches(active_date, api_day_entries)
    csv_project_duplicates = _build_csv_project_duplicates(active_date, csv_day_entries)
    api_null_url_count = sum(1 for entry in api_day_entries if entry.url is None)
    matched_count = len(exact_matches) + len(schedule_set_matches) + len(project_fallback_matches)
    comparison_denominator = max(len(csv_counter), len(api_counter))
    match_percentage = (
        (matched_count / comparison_denominator) * 100
        if comparison_denominator
        else 100.0
    )

    status = "pass"
    if csv_only_urls or api_only_urls:
        status = "fail"
    elif (
        schedule_set_matches
        or project_fallback_matches
        or api_null_url_count
        or calendar_day_mismatches
        or csv_project_duplicates
    ):
        status = "warning"

    return DayValidationResult(
        validation_date=active_date,
        csv_urls=sorted(csv_counter),
        api_urls=sorted(api_counter),
        matched_urls=matched_urls,
        csv_only_urls=csv_only_urls,
        csv_only_details=csv_only_details,
        api_only_urls=api_only_urls,
        api_only_details=api_only_details,
        match_pairs=match_pairs,
        calendar_day_mismatches=calendar_day_mismatches,
        csv_project_duplicates=csv_project_duplicates,
        csv_count=len(csv_counter),
        api_count=len(api_counter),
        matched_count=matched_count,
        match_percentage=match_percentage,
        exact_match_count=len(exact_matches),
        schedule_set_match_count=len(schedule_set_matches),
        project_fallback_match_count=len(project_fallback_matches),
        api_null_url_count=api_null_url_count,
        csv_duplicate_count=sum(count - 1 for count in csv_counter.values() if count > 1),
        status=status,
    )


def _group_by_project(
    urls: set[str],
    identity_map,
) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for url in urls:
        project_id = identity_map[url].project_id
        if project_id:
            grouped[project_id].append(url)
    return grouped


def _group_by_schedule_set(
    urls: set[str],
    entries,
) -> dict[str, list[str]]:
    grouped_sets: dict[str, set[str]] = defaultdict(set)
    for entry in entries:
        if entry.url is None:
            continue
        normalized_url = entry.url.normalized_url
        if normalized_url not in urls:
            continue
        schedule_set_id = getattr(entry, "schedule_set_id", None)
        if schedule_set_id:
            grouped_sets[schedule_set_id].add(normalized_url)
    return {key: sorted(value) for key, value in grouped_sets.items()}


def _find_csv_schedule_set_id(
    entries: list[CsvScheduleEntry],
    normalized_url: str,
) -> str | None:
    for entry in entries:
        if entry.url.normalized_url == normalized_url:
            return entry.schedule_set_id
    return None


def _find_schedule_set_ids(entries, normalized_url: str) -> set[str]:
    schedule_set_ids: set[str] = set()
    for entry in entries:
        if entry.url is None:
            continue
        if entry.url.normalized_url != normalized_url:
            continue
        schedule_set_id = getattr(entry, "schedule_set_id", None)
        if schedule_set_id:
            schedule_set_ids.add(schedule_set_id)
    return schedule_set_ids


def _can_use_project_fallback(
    csv_url: str,
    api_url: str,
    csv_day_entries: list[CsvScheduleEntry],
    api_day_entries: list[ApiScheduleEntry],
) -> bool:
    csv_schedule_set_ids = _find_schedule_set_ids(csv_day_entries, csv_url)
    api_schedule_set_ids = _find_schedule_set_ids(api_day_entries, api_url)
    return not (csv_schedule_set_ids and api_schedule_set_ids)


def _filter_project_fallback_csv_urls(
    active_date: date,
    remaining_csv: set[str],
    csv_day_entries: list[CsvScheduleEntry],
) -> set[str]:
    candidate_urls: set[str] = set()
    for url in remaining_csv:
        matching_entries = [
            entry for entry in csv_day_entries if entry.url.normalized_url == url
        ]
        if any(_csv_entry_applies_on_date(active_date, entry) for entry in matching_entries):
            candidate_urls.add(url)
    return candidate_urls


def _filter_csv_only_urls(
    active_date: date,
    remaining_csv: set[str],
    csv_day_entries: list[CsvScheduleEntry],
) -> list[str]:
    filtered_urls: list[str] = []
    for url in sorted(remaining_csv):
        matching_entries = [
            entry for entry in csv_day_entries if entry.url.normalized_url == url
        ]
        if any(_csv_entry_applies_on_date(active_date, entry) for entry in matching_entries):
            filtered_urls.append(url)
    return filtered_urls


def _build_csv_only_details(
    csv_only_urls: list[str],
    csv_day_entries: list[CsvScheduleEntry],
) -> list[CsvOnlyScheduleDetail]:
    details: list[CsvOnlyScheduleDetail] = []
    for url in csv_only_urls:
        entry = next(
            (candidate for candidate in csv_day_entries if candidate.url.normalized_url == url),
            None,
        )
        if entry is None:
            continue
        details.append(
            CsvOnlyScheduleDetail(
                url=url,
                schedule_name=entry.schedule_set_name or entry.url.schedule_id,
                project_name=entry.project_reference,
                csv_status=entry.csv_status,
                schedule_status=entry.schedule_status,
                service_name=entry.service_name,
            )
        )
    return details


def _build_api_only_details(
    api_only_urls: list[str],
    api_day_entries: list[ApiScheduleEntry],
) -> list[ApiOnlyScheduleDetail]:
    details: list[ApiOnlyScheduleDetail] = []
    for url in api_only_urls:
        entry = next(
            (
                candidate
                for candidate in api_day_entries
                if candidate.url is not None and candidate.url.normalized_url == url
            ),
            None,
        )
        if entry is None:
            continue
        details.append(
            ApiOnlyScheduleDetail(
                url=url,
                schedule_name=entry.schedule_set_name or entry.schedule_name or entry.optibus_id,
                project_name=entry.project_name,
                schedule_status=entry.schedule_status or entry.project_status,
                service_name=entry.service_name,
                calendar_name=entry.calendar_name,
            )
        )
    return details


def _build_calendar_day_mismatches(
    active_date: date,
    api_day_entries: list[ApiScheduleEntry],
) -> list[CalendarDayMismatchDetail]:
    active_day = _to_optibus_day_of_week(active_date)
    mismatches: list[CalendarDayMismatchDetail] = []
    for entry in api_day_entries:
        if entry.url is None or not entry.service_days_of_week:
            continue
        if active_day in entry.service_days_of_week:
            continue
        mismatches.append(
            CalendarDayMismatchDetail(
                schedule_name=entry.schedule_set_name or entry.schedule_name or entry.optibus_id,
                project_name=entry.project_name or "Unknown",
                service_name=entry.service_name or "Unknown",
                calendar_day=_format_days_of_week((active_day,)),
                service_days=_format_days_of_week(entry.service_days_of_week),
                url=entry.url.normalized_url,
            )
        )
    return mismatches


def _build_csv_project_duplicates(
    active_date: date,
    csv_day_entries: list[CsvScheduleEntry],
) -> list[CsvProjectDuplicateDetail]:
    grouped_entries: dict[str, list[CsvScheduleEntry]] = defaultdict(list)
    for entry in csv_day_entries:
        if not _csv_entry_applies_on_date(active_date, entry):
            continue
        project_id = entry.url.project_id
        if not project_id:
            continue
        grouped_entries[project_id].append(entry)

    duplicates: list[CsvProjectDuplicateDetail] = []
    for project_id, entries in sorted(grouped_entries.items()):
        unique_urls = {entry.url.normalized_url for entry in entries}
        if len(unique_urls) <= 1:
            continue
        schedule_names = sorted(
            {
                entry.schedule_set_name or entry.url.schedule_id or entry.url.normalized_url
                for entry in entries
            }
        )
        statuses = sorted({entry.csv_status or "Unknown" for entry in entries})
        duplicates.append(
            CsvProjectDuplicateDetail(
                schedule_names=", ".join(schedule_names),
                csv_statuses=", ".join(statuses),
                url_count=len(unique_urls),
                schedule_urls=", ".join(sorted(unique_urls)),
            )
        )
    return duplicates


def _csv_entry_applies_on_date(active_date: date, csv_entry: CsvScheduleEntry) -> bool:
    if not csv_entry.service_days_of_week:
        return True
    return _to_optibus_day_of_week(active_date) in csv_entry.service_days_of_week


def _to_optibus_day_of_week(active_date: date) -> int:
    return (active_date.isoweekday() % 7) + 1


def _format_days_of_week(days: tuple[int, ...]) -> str:
    labels = {
        1: "Sun",
        2: "Mon",
        3: "Tue",
        4: "Wed",
        5: "Thu",
        6: "Fri",
        7: "Sat",
    }
    return ", ".join(labels.get(day, str(day)) for day in days)
