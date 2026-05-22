from __future__ import annotations

import base64
from dataclasses import replace
from datetime import date
from typing import Any

import requests

from optibus_validator.models import ApiScheduleEntry, CsvScheduleEntry
from optibus_validator.utils import normalize_url


class OptibusApiError(RuntimeError):
    """Raised for Optibus API errors."""


class OptibusClient:
    def __init__(
        self,
        base_url: str,
        client_id: str,
        client_secret: str,
        timeout_seconds: int = 30,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.timeout_seconds = timeout_seconds
        self.session = requests.Session()
        self._access_token: str | None = None
        self._schedule_context_cache: dict[str, dict[str, Any] | None] = {}

    def get_access_token(self) -> str:
        if self._access_token:
            return self._access_token

        encoded_credentials = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode("utf-8")
        ).decode("ascii")
        response = self.session.post(
            f"{self.base_url}/api/v2/token",
            headers={"Authorization": f"Basic {encoded_credentials}"},
            timeout=self.timeout_seconds,
        )
        payload = self._parse_response(response)
        token = payload.get("access_token")
        if not token:
            raise OptibusApiError("Optibus did not return an access token.")

        self._access_token = str(token)
        return self._access_token

    def get_calendars(self) -> list[dict[str, Any]]:
        response = self.session.get(
            f"{self.base_url}/api/v2/calendar/calendars",
            headers=self._auth_headers(),
            timeout=self.timeout_seconds,
        )
        payload = self._parse_response(response)
        if not isinstance(payload, list):
            raise OptibusApiError("Unexpected calendars response format.")
        return payload

    def get_calendar_services(
        self,
        start_date: date,
        end_date: date,
        calendar_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        params: list[tuple[str, str]] = [
            ("startDate", start_date.isoformat()),
            ("endDate", end_date.isoformat()),
            ("calendarType", "schedules"),
        ]
        for calendar_id in calendar_ids or []:
            params.append(("calendarIds", calendar_id))

        response = self.session.get(
            f"{self.base_url}/api/v2/calendar/services",
            headers=self._auth_headers(),
            params=params,
            timeout=self.timeout_seconds,
        )
        payload = self._parse_response(response)
        if not isinstance(payload, list):
            raise OptibusApiError("Unexpected calendar services response format.")
        return payload

    def parse_calendar_services(
        self,
        payload: list[dict[str, Any]],
        calendar_lookup: dict[str, str],
    ) -> list[ApiScheduleEntry]:
        entries: list[ApiScheduleEntry] = []
        for item in payload:
            if item.get("type") != "schedule":
                continue

            dates = item.get("dates") or []
            for raw_date in dates:
                active_date = date.fromisoformat(raw_date)
                raw_url = item.get("url")
                url = normalize_url(raw_url) if isinstance(raw_url, str) and raw_url.strip() else None
                schedule_payload = item.get("schedule") or {}
                service_payload = item.get("service") or {}
                project_payload = item.get("project") or {}

                entries.append(
                    ApiScheduleEntry(
                        optibus_id=str(item.get("optibusId") or ""),
                        active_date=active_date,
                        calendar_id=str(item.get("calendarId") or ""),
                        calendar_name=calendar_lookup.get(str(item.get("calendarId") or "")),
                        url=url,
                        schedule_set_id=None,
                        schedule_set_name=None,
                        service_optibus_id=None,
                        service_days_of_week=None,
                        schedule_name=(schedule_payload.get("name") or "").strip() or None,
                        service_name=(service_payload.get("name") or "").strip() or None,
                        project_name=(project_payload.get("name") or "").strip() or None,
                        project_status=(project_payload.get("status") or "").strip() or None,
                        raw_payload=item,
                    )
                )
        return entries

    def enrich_csv_entries(
        self,
        entries: list[CsvScheduleEntry],
    ) -> list[CsvScheduleEntry]:
        schedule_ids = sorted(
            {
                entry.url.schedule_id
                for entry in entries
                if entry.url.schedule_id
            }
        )
        context_map = self.get_schedule_contexts(schedule_ids)

        enriched: list[CsvScheduleEntry] = []
        for entry in entries:
            context = context_map.get(entry.url.schedule_id or "")
            enriched.append(
                replace(
                    entry,
                    schedule_set_id=_text_or_none(context, "schedule_set_id"),
                    schedule_set_name=_text_or_none(context, "schedule_set_name"),
                    service_optibus_id=_text_or_none(context, "service_optibus_id"),
                    service_name=_text_or_none(context, "service_name"),
                    service_days_of_week=_days_of_week_or_none(context, "service_days_of_week"),
                    schedule_status=_text_or_none(context, "schedule_status"),
                )
            )
        return enriched

    def enrich_api_entries(
        self,
        entries: list[ApiScheduleEntry],
    ) -> list[ApiScheduleEntry]:
        schedule_ids = sorted(
            {
                entry.optibus_id
                for entry in entries
                if entry.optibus_id
            }
        )
        context_map = self.get_schedule_contexts(schedule_ids)

        enriched: list[ApiScheduleEntry] = []
        for entry in entries:
            context = context_map.get(entry.optibus_id)
            enriched.append(
                replace(
                    entry,
                    schedule_set_id=_text_or_none(context, "schedule_set_id"),
                    schedule_set_name=_text_or_none(context, "schedule_set_name"),
                    service_optibus_id=_text_or_none(context, "service_optibus_id"),
                    service_name=entry.service_name or _text_or_none(context, "service_name"),
                    service_days_of_week=_days_of_week_or_none(context, "service_days_of_week"),
                    schedule_status=_text_or_none(context, "schedule_status"),
                )
            )
        return enriched

    def get_schedule_contexts(
        self,
        schedule_ids: list[str],
    ) -> dict[str, dict[str, Any] | None]:
        contexts: dict[str, dict[str, Any] | None] = {}
        for schedule_id in schedule_ids:
            contexts[schedule_id] = self.get_schedule_context(schedule_id)
        return contexts

    def get_schedule_context(self, schedule_id: str) -> dict[str, Any] | None:
        if schedule_id in self._schedule_context_cache:
            return self._schedule_context_cache[schedule_id]

        response = self.session.get(
            f"{self.base_url}/api/v2/schedule/{schedule_id}",
            headers=self._auth_headers(),
            timeout=self.timeout_seconds,
        )
        if not response.ok:
            payload = _safe_json(response)
            message = ""
            if isinstance(payload, dict):
                message = str(payload.get("message") or payload.get("error") or "")
            if response.status_code == 404 or "Cannot find schedule" in message or "Schedule not found" in message:
                self._schedule_context_cache[schedule_id] = None
                return None
            if not message:
                message = f"Optibus request failed with status {response.status_code}."
            raise OptibusApiError(message)

        payload = self._parse_response(response)
        if not isinstance(payload, dict):
            raise OptibusApiError(
                f"Unexpected schedule response format for schedule {schedule_id}."
            )

        schedule_set = payload.get("scheduleSet") or {}
        service = payload.get("service") or {}
        context = {
            "schedule_set_id": (schedule_set.get("optibusId") or "").strip() or None,
            "schedule_set_name": (schedule_set.get("id") or "").strip() or None,
            "service_optibus_id": (service.get("optibusId") or "").strip() or None,
            "service_name": (service.get("name") or "").strip() or None,
            "schedule_status": (schedule_set.get("status") or "").strip() or None,
            "service_days_of_week": tuple(
                int(day)
                for day in (service.get("daysOfWeek") or [])
                if isinstance(day, int)
            ) or None,
        }
        self._schedule_context_cache[schedule_id] = context
        return context

    def _auth_headers(self) -> dict[str, str]:
        token = self.get_access_token()
        return {"Authorization": f"Bearer {token}"}

    @staticmethod
    def _parse_response(response: requests.Response) -> Any:
        try:
            payload = response.json()
        except ValueError as exc:
            raise OptibusApiError(
                f"Optibus returned a non-JSON response with status {response.status_code}."
            ) from exc

        if response.ok:
            return payload

        message = payload.get("message") if isinstance(payload, dict) else None
        if not message:
            message = f"Optibus request failed with status {response.status_code}."
        raise OptibusApiError(str(message))


def _text_or_none(payload: dict[str, Any] | None, key: str) -> str | None:
    if not payload:
        return None
    value = payload.get(key)
    if isinstance(value, str):
        value = value.strip()
    return value or None


def _safe_json(response: requests.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _days_of_week_or_none(
    payload: dict[str, Any] | None,
    key: str,
) -> tuple[int, ...] | None:
    if not payload:
        return None
    value = payload.get(key)
    if isinstance(value, tuple):
        return value or None
    if isinstance(value, list):
        days = tuple(day for day in value if isinstance(day, int))
        return days or None
    return None
