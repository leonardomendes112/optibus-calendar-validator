from __future__ import annotations

import os
from datetime import date, timedelta

import streamlit as st

from optibus_validator.csv_parser import (
    CsvParseError,
    extract_csv_status_options,
    parse_csv_upload,
)
from optibus_validator.optibus_api import OptibusApiError, OptibusClient
from optibus_validator.reporting import build_pdf_report
from optibus_validator.validator import (
    MATCH_MODE_EXACT,
    MATCH_MODE_SMART,
    validate_schedule_urls,
)


st.set_page_config(
    page_title="Optibus Calendar Validator",
    page_icon="Calendar",
    layout="wide",
)


def main() -> None:
    _initialize_state()

    st.title("Optibus Calendar Validator")
    st.caption(
        "Customer-ready validation for comparing Service Change Log schedules against the Optibus Calendar API."
    )

    st.markdown(
        """
        This app checks whether schedules listed in the CSV are reflected correctly in the Calendar API.
        It highlights missing schedules, extra schedules, service-day mismatches, and duplicate CSV project entries.
        """
    )

    with st.sidebar:
        st.header("Connection")
        defaults = load_default_credentials()
        base_url = st.text_input(
            "Base URL",
            value=defaults["base_url"],
            help="Example: https://tuk-london.optibus.co",
        ).strip()
        client_id = st.text_input("Client ID", value=defaults["client_id"]).strip()
        client_secret = st.text_input(
            "Client Secret",
            value=defaults["client_secret"],
            type="password",
        ).strip()
        match_mode = st.radio(
            "Match mode",
            options=[MATCH_MODE_SMART, MATCH_MODE_EXACT],
            format_func=format_match_mode,
            help=(
                "Smart mode matches exact URLs first, then schedule family variants, and only uses "
                "project fallback when family metadata is missing on one side."
            ),
        )

        st.divider()
        st.subheader("How To Read Results")
        st.markdown(
            """
            - `Matched Overall` shows the overall schedule match percentage across the date range.
            - `Warnings` usually mean family matches, fallback matches, or sense-check issues that need review.
            - `Failed` means schedules were missing from either the CSV or the Calendar API.
            """
        )

    uploaded_file = st.file_uploader(
        "Upload Service Change Log CSV",
        type=["csv"],
        help="Upload the customer CSV that contains Start, End, Optibus Link, and Status columns.",
    )

    if not uploaded_file:
        st.info("Upload a CSV file to begin.")
        _render_previous_results()
        return

    file_bytes = uploaded_file.getvalue()

    try:
        csv_status_options = extract_csv_status_options(file_bytes)
    except CsvParseError as exc:
        st.error(str(exc))
        return

    selected_csv_statuses = st.multiselect(
        "CSV statuses to include",
        options=csv_status_options,
        default=_default_csv_statuses(csv_status_options),
        help="Choose which CSV row statuses should be included in the validation.",
    )
    if not selected_csv_statuses:
        st.warning("Select at least one CSV status to continue.")
        _render_previous_results()
        return

    try:
        csv_entries = parse_csv_upload(
            file_bytes,
            allowed_statuses=selected_csv_statuses,
        )
    except CsvParseError as exc:
        st.error(str(exc))
        _render_previous_results()
        return

    csv_min_date = min(entry.start_date for entry in csv_entries)
    csv_max_date = max(entry.end_date for entry in csv_entries)
    default_end = min(csv_min_date + timedelta(days=6), csv_max_date)

    st.subheader("CSV Overview")
    overview_columns = st.columns(4)
    overview_columns[0].metric("Rows Included", len(csv_entries))
    overview_columns[1].metric(
        "Unique Schedule URLs",
        len({entry.url.normalized_url for entry in csv_entries}),
    )
    overview_columns[2].metric("Start", csv_min_date.isoformat())
    overview_columns[3].metric("End", csv_max_date.isoformat())

    date_columns = st.columns(2)
    start_date = date_columns[0].date_input(
        "Validation start date",
        value=csv_min_date,
        min_value=csv_min_date,
        max_value=csv_max_date,
    )
    end_date = date_columns[1].date_input(
        "Validation end date",
        value=default_end,
        min_value=csv_min_date,
        max_value=csv_max_date,
    )

    if end_date < start_date:
        st.error("The end date must be on or after the start date.")
        _render_previous_results()
        return

    if not base_url or not client_id or not client_secret:
        st.warning("Enter the Optibus base URL, client ID, and client secret to continue.")
        _render_previous_results()
        return

    try:
        with st.spinner("Loading calendars from Optibus..."):
            client = OptibusClient(
                base_url=base_url,
                client_id=client_id,
                client_secret=client_secret,
            )
            calendars = client.get_calendars()
    except OptibusApiError as exc:
        st.error(f"Could not load calendars: {exc}")
        _render_previous_results()
        return

    calendar_options = {
        item["id"]: build_calendar_label(item)
        for item in calendars
    }
    selected_calendar_ids = st.multiselect(
        "Calendars to query",
        options=list(calendar_options),
        default=list(calendar_options),
        format_func=lambda calendar_id: calendar_options[calendar_id],
        help="Leave all calendars selected to validate against everything visible to the API client.",
    )

    run_validation = st.button("Run validation", type="primary", use_container_width=True)
    if run_validation:
        try:
            with st.spinner("Fetching services and validating schedules..."):
                raw_api_services = client.get_calendar_services(
                    start_date=start_date,
                    end_date=end_date,
                    calendar_ids=selected_calendar_ids,
                )
                enriched_csv_entries = client.enrich_csv_entries(csv_entries)
                api_entries = client.parse_calendar_services(
                    payload=raw_api_services,
                    calendar_lookup=calendar_options,
                )
                enriched_api_entries = client.enrich_api_entries(api_entries)
                validation_result = validate_schedule_urls(
                    csv_entries=enriched_csv_entries,
                    api_entries=enriched_api_entries,
                    start_date=start_date,
                    end_date=end_date,
                    selected_calendar_ids=selected_calendar_ids,
                    selected_csv_statuses=selected_csv_statuses,
                    match_mode=match_mode,
                )
                st.session_state["validation_result"] = validation_result
                st.session_state["validation_pdf"] = build_pdf_report(validation_result)
        except OptibusApiError as exc:
            st.error(f"Validation failed: {exc}")

    _render_previous_results()


def _initialize_state() -> None:
    st.session_state.setdefault("validation_result", None)
    st.session_state.setdefault("validation_pdf", None)


def _render_previous_results() -> None:
    validation_result = st.session_state.get("validation_result")
    report_pdf = st.session_state.get("validation_pdf")
    if validation_result is None or report_pdf is None:
        return
    render_results(validation_result, report_pdf)


def load_default_credentials() -> dict[str, str]:
    return {
        "base_url": _secret_or_env("OPTIBUS_BASE_URL"),
        "client_id": _secret_or_env("OPTIBUS_CLIENT_ID"),
        "client_secret": _secret_or_env("OPTIBUS_CLIENT_SECRET"),
    }


def _secret_or_env(key: str) -> str:
    if key in st.secrets:
        return str(st.secrets[key])
    return os.getenv(key, "")


def _default_csv_statuses(options: list[str]) -> list[str]:
    preferred = [status for status in ["Live", "Pending"] if status in options]
    return preferred or options


def format_match_mode(match_mode: str) -> str:
    return {
        MATCH_MODE_SMART: "Smart schedule family match",
        MATCH_MODE_EXACT: "Exact URL only",
    }[match_mode]


def build_calendar_label(item: dict) -> str:
    description = item.get("description")
    if description:
        return f"{item['name']} ({description})"
    return str(item["name"])


def render_results(validation_result, report_pdf: bytes) -> None:
    summary = summarize_validation_result(validation_result)

    st.divider()
    st.subheader("Validation Summary")

    summary_columns = st.columns(4)
    summary_columns[0].metric("Matched Overall", f"{summary['overall_match_percentage']:.1f}%")
    summary_columns[1].metric("Days Checked", summary["days_checked"])
    summary_columns[2].metric("Warnings", summary["warning_days"])
    summary_columns[3].metric("Failed", summary["failed_days"])

    secondary_columns = st.columns(4)
    secondary_columns[0].metric("Missing In Calendar API", summary["missing_count"])
    secondary_columns[1].metric("Only In Calendar API", summary["api_only_count"])
    secondary_columns[2].metric("Calendar Day Mismatches", summary["calendar_day_mismatches"])
    secondary_columns[3].metric("CSV Duplicate Project Warnings", summary["csv_duplicate_warnings"])

    st.download_button(
        "Download PDF Report",
        data=report_pdf,
        file_name="optibus_calendar_validation_report.pdf",
        mime="application/pdf",
    )

    summary_rows = [
        {
            "Date": day.validation_date.isoformat(),
            "Match %": f"{day.match_percentage:.1f}%",
            "Review Level": day.status.upper(),
            "CSV URLs": day.csv_count,
            "API URLs": day.api_count,
            "Exact Matches": day.exact_match_count,
            "Family Matches": day.schedule_set_match_count,
            "Fallback Matches": day.project_fallback_match_count,
            "CSV Only": len(day.csv_only_urls),
            "API Only": len(day.api_only_urls),
            "Weekday Warnings": len(day.calendar_day_mismatches),
            "CSV Duplicate Warnings": len(day.csv_project_duplicates),
        }
        for day in validation_result.day_results
    ]

    findings_rows = build_findings_rows(validation_result)

    summary_tab, missing_tab, api_only_tab, checks_tab, daily_tab = st.tabs(
        [
            "Summary",
            "Missing From Calendar API",
            "Only In Calendar API",
            "Sense Checks",
            "Daily Details",
        ]
    )

    with summary_tab:
        st.markdown("**Daily Summary**")
        st.dataframe(summary_rows, use_container_width=True, hide_index=True)
        st.markdown("**Key Findings**")
        st.dataframe(findings_rows, use_container_width=True, hide_index=True)

    with missing_tab:
        missing_rows = build_missing_rows(validation_result)
        if missing_rows:
            st.dataframe(
                missing_rows,
                use_container_width=True,
                hide_index=True,
                column_config={"Schedule URL": st.column_config.LinkColumn("Schedule URL")},
            )
        else:
            st.success("No CSV schedules were missing from the Calendar API.")

    with api_only_tab:
        api_only_rows = build_api_only_rows(validation_result)
        if api_only_rows:
            st.dataframe(
                api_only_rows,
                use_container_width=True,
                hide_index=True,
                column_config={"Schedule URL": st.column_config.LinkColumn("Schedule URL")},
            )
        else:
            st.success("No extra Calendar API schedules were found.")

    with checks_tab:
        weekday_rows = build_calendar_mismatch_rows(validation_result)
        duplicate_rows = build_csv_duplicate_rows(validation_result)

        st.markdown("**Calendar API Day-Of-Week Mismatches**")
        if weekday_rows:
            st.dataframe(
                weekday_rows,
                use_container_width=True,
                hide_index=True,
                column_config={"Schedule URL": st.column_config.LinkColumn("Schedule URL")},
            )
        else:
            st.success("No calendar day-of-week mismatches were detected.")

        st.markdown("**CSV Duplicate Project Entries**")
        if duplicate_rows:
            st.dataframe(
                duplicate_rows,
                use_container_width=True,
                hide_index=True,
                column_config={"Schedule URLs": st.column_config.TextColumn("Schedule URLs", width="large")},
            )
        else:
            st.success("No duplicate CSV project entries were detected.")

    with daily_tab:
        for day in validation_result.day_results:
            with st.expander(
                f"{day.validation_date.isoformat()} | {day.match_percentage:.1f}% matched | {day.status.upper()}",
                expanded=False,
            ):
                metrics_columns = st.columns(5)
                metrics_columns[0].metric("CSV URLs", day.csv_count)
                metrics_columns[1].metric("API URLs", day.api_count)
                metrics_columns[2].metric("Exact Matches", day.exact_match_count)
                metrics_columns[3].metric("Family Matches", day.schedule_set_match_count)
                metrics_columns[4].metric("Fallback Matches", day.project_fallback_match_count)

                if day.csv_only_details:
                    st.markdown("**CSV Only Schedules**")
                    st.dataframe(
                        [
                            {
                                "Project Name": item.project_name or "Unknown",
                                "Schedule Name": item.schedule_name or "Unknown",
                                "CSV Status": item.csv_status or "Unknown",
                                "Optibus Status": item.schedule_status or "Unknown",
                                "Service": item.service_name or "Unknown",
                                "Schedule URL": item.url,
                            }
                            for item in day.csv_only_details
                        ],
                        use_container_width=True,
                        hide_index=True,
                        column_config={"Schedule URL": st.column_config.LinkColumn("Schedule URL")},
                    )

                if day.api_only_details:
                    st.markdown("**Calendar API Only Schedules**")
                    st.dataframe(
                        [
                            {
                                "Project Name": item.project_name or "Unknown",
                                "Schedule Name": item.schedule_name or "Unknown",
                                "Optibus Status": item.schedule_status or "Unknown",
                                "Service": item.service_name or "Unknown",
                                "Calendar": item.calendar_name or "Unknown",
                                "Schedule URL": item.url,
                            }
                            for item in day.api_only_details
                        ],
                        use_container_width=True,
                        hide_index=True,
                        column_config={"Schedule URL": st.column_config.LinkColumn("Schedule URL")},
                    )

                if day.calendar_day_mismatches:
                    st.markdown("**Day-Of-Week Mismatches**")
                    st.dataframe(
                        [
                            {
                                "Project Name": item.project_name,
                                "Schedule Name": item.schedule_name,
                                "Service": item.service_name,
                                "Calendar Day": item.calendar_day,
                                "Service Days": item.service_days,
                                "Schedule URL": item.url,
                            }
                            for item in day.calendar_day_mismatches
                        ],
                        use_container_width=True,
                        hide_index=True,
                        column_config={"Schedule URL": st.column_config.LinkColumn("Schedule URL")},
                    )

                if day.csv_project_duplicates:
                    st.markdown("**CSV Duplicate Project Entries**")
                    st.dataframe(
                        [
                            {
                                "Schedules": item.schedule_names,
                                "CSV Statuses": item.csv_statuses,
                                "Schedule URLs": item.schedule_urls,
                                "Unique URLs": item.url_count,
                            }
                            for item in day.csv_project_duplicates
                        ],
                        use_container_width=True,
                        hide_index=True,
                    )


def summarize_validation_result(validation_result) -> dict[str, float | int]:
    denominator_total = sum(max(day.csv_count, day.api_count) for day in validation_result.day_results)
    matched_total = sum(day.matched_count for day in validation_result.day_results)
    return {
        "overall_match_percentage": (
            (matched_total / denominator_total) * 100 if denominator_total else 100.0
        ),
        "days_checked": len(validation_result.day_results),
        "warning_days": sum(1 for day in validation_result.day_results if day.status == "warning"),
        "failed_days": sum(1 for day in validation_result.day_results if day.status == "fail"),
        "missing_count": sum(len(day.csv_only_details) for day in validation_result.day_results),
        "api_only_count": sum(len(day.api_only_details) for day in validation_result.day_results),
        "calendar_day_mismatches": sum(len(day.calendar_day_mismatches) for day in validation_result.day_results),
        "csv_duplicate_warnings": sum(len(day.csv_project_duplicates) for day in validation_result.day_results),
    }


def build_findings_rows(validation_result) -> list[dict[str, str]]:
    summary = summarize_validation_result(validation_result)
    return [
        {
            "Finding": "Matched overall",
            "Value": f"{summary['overall_match_percentage']:.1f}%",
            "What it means": "Overall schedule match rate across the selected date range.",
        },
        {
            "Finding": "Missing schedules",
            "Value": str(summary["missing_count"]),
            "What it means": "Schedules present in the CSV but not found in the Calendar API.",
        },
        {
            "Finding": "Extra API schedules",
            "Value": str(summary["api_only_count"]),
            "What it means": "Schedules returned by the Calendar API that were not in the CSV.",
        },
        {
            "Finding": "Calendar day mismatches",
            "Value": str(summary["calendar_day_mismatches"]),
            "What it means": "Schedules whose configured service days do not include the day they appear on in the calendar.",
        },
        {
            "Finding": "CSV duplicate project warnings",
            "Value": str(summary["csv_duplicate_warnings"]),
            "What it means": "Dates where more than one different schedule URL appears for the same project in the CSV.",
        },
    ]


def build_missing_rows(validation_result) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for day in validation_result.day_results:
        for item in day.csv_only_details:
            if item.url in seen_urls:
                continue
            seen_urls.add(item.url)
            rows.append(
                {
                    "Project Name": item.project_name or "Unknown",
                    "Schedule Name": item.schedule_name or "Unknown",
                    "CSV Status": item.csv_status or "Unknown",
                    "Optibus Status": item.schedule_status or "Unknown",
                    "Service": item.service_name or "Unknown",
                    "Schedule URL": item.url,
                }
            )
    return rows


def build_api_only_rows(validation_result) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for day in validation_result.day_results:
        for item in day.api_only_details:
            if item.url in seen_urls:
                continue
            seen_urls.add(item.url)
            rows.append(
                {
                    "Project Name": item.project_name or "Unknown",
                    "Schedule Name": item.schedule_name or "Unknown",
                    "Optibus Status": item.schedule_status or "Unknown",
                    "Service": item.service_name or "Unknown",
                    "Calendar": item.calendar_name or "Unknown",
                    "Schedule URL": item.url,
                }
            )
    return rows


def build_calendar_mismatch_rows(validation_result) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for day in validation_result.day_results:
        for item in day.calendar_day_mismatches:
            rows.append(
                {
                    "Date": day.validation_date.isoformat(),
                    "Project Name": item.project_name,
                    "Schedule Name": item.schedule_name,
                    "Service": item.service_name,
                    "Calendar Day": item.calendar_day,
                    "Service Days": item.service_days,
                    "Schedule URL": item.url,
                }
            )
    return rows


def build_csv_duplicate_rows(validation_result) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for day in validation_result.day_results:
        for item in day.csv_project_duplicates:
            rows.append(
                {
                    "Date": day.validation_date.isoformat(),
                    "Schedules": item.schedule_names,
                    "CSV Statuses": item.csv_statuses,
                    "Schedule URLs": item.schedule_urls,
                    "Unique URLs": str(item.url_count),
                }
            )
    return rows


if __name__ == "__main__":
    main()
