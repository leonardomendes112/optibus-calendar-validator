from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

from optibus_validator.models import UrlIdentity


def normalize_url(raw_url: str) -> UrlIdentity:
    raw_url = raw_url.strip()
    parts = urlsplit(raw_url)
    normalized_path = parts.path.rstrip("/") or "/"
    normalized_url = urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            normalized_path,
            "",
            "",
        )
    )

    project_id = None
    schedule_id = None
    path_parts = [part for part in normalized_path.split("/") if part]
    for index, part in enumerate(path_parts):
        if part == "project" and index + 1 < len(path_parts):
            project_id = path_parts[index + 1]
        if part == "schedules" and index + 1 < len(path_parts):
            schedule_id = path_parts[index + 1]

    return UrlIdentity(
        raw_url=raw_url,
        normalized_url=normalized_url,
        project_id=project_id,
        schedule_id=schedule_id,
    )

