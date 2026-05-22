from __future__ import annotations

import os
import secrets
import threading
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from optibus_validator.csv_parser import CsvParseError, parse_csv_upload
from optibus_validator.optibus_api import OptibusApiError, OptibusClient
from optibus_validator.reporting import build_pdf_report
from optibus_validator.validator import (
    MATCH_MODE_EXACT,
    MATCH_MODE_SMART,
    validate_schedule_urls,
)

app = Flask(__name__)
app.secret_key = os.getenv("LOCAL_WEB_APP_SECRET", "optibus-local-validator-dev")

REPORT_CACHE: dict[str, bytes] = {}
RESULT_CACHE: dict[str, dict] = {}
JOB_CACHE: dict[str, dict] = {}


@app.get("/")
def index():
    form = session.get("form_data") or default_form_data()
    calendars = session.get("calendar_options") or []
    result_id = session.get("result_id")
    result = RESULT_CACHE.get(result_id) if result_id else None
    active_job_id = session.get("active_job_id")
    active_job = JOB_CACHE.get(active_job_id) if active_job_id else None
    if active_job and active_job.get("status") in {"completed", "failed"}:
        return redirect(url_for("job_complete", job_id=active_job_id))
    message = session.pop("message", None)
    error = session.pop("error", None)
    return render_template(
        "index.html",
        form=form,
        calendars=calendars,
        result=result,
        active_job=active_job,
        message=message,
        error=error,
        match_modes=match_mode_options(),
        has_report=bool(session.get("report_id")),
    )


@app.post("/load-calendars")
def load_calendars():
    form = extract_form_data(request.form)
    session["form_data"] = form
    _clear_cached_result()
    session["report_id"] = None

    try:
        client = build_client(form)
        calendars = fetch_calendar_options(client)
        session["calendar_options"] = calendars
        session["message"] = f"Loaded {len(calendars)} calendars from Optibus."
    except (ValueError, OptibusApiError) as exc:
        session["error"] = str(exc)

    return redirect(url_for("index"))


@app.post("/validate")
def validate():
    form = extract_form_data(request.form)
    session["form_data"] = form
    _clear_cached_result()
    session["report_id"] = None

    csv_file = request.files.get("csv_file")
    if not csv_file or not csv_file.filename:
        session["error"] = "Upload a CSV file before running validation."
        return redirect(url_for("index"))

    csv_bytes = csv_file.read()
    job_id = secrets.token_urlsafe(12)
    JOB_CACHE[job_id] = {
        "id": job_id,
        "status": "queued",
        "progress": 0,
        "message": "Queued validation job.",
    }
    session["active_job_id"] = job_id

    worker = threading.Thread(
        target=_run_validation_job,
        args=(job_id, form, csv_bytes),
        daemon=True,
    )
    worker.start()
    return redirect(url_for("index"))


@app.get("/job-status/<job_id>")
def job_status(job_id: str):
    job = JOB_CACHE.get(job_id)
    if not job:
        return jsonify({"status": "missing", "message": "Job not found."}), 404

    payload = {
        "id": job["id"],
        "status": job["status"],
        "progress": job["progress"],
        "message": job["message"],
    }
    return jsonify(payload)


@app.get("/job-complete/<job_id>")
def job_complete(job_id: str):
    job = JOB_CACHE.get(job_id)
    if not job:
        session["error"] = "Validation job was not found."
        return redirect(url_for("index"))

    if job["status"] == "completed":
        session["report_id"] = job.get("report_id")
        session["result_id"] = job.get("result_id")
        if job.get("calendar_options") is not None:
            session["calendar_options"] = job["calendar_options"]
        session["message"] = "Validation completed successfully."
    elif job["status"] == "failed":
        session["error"] = job.get("error") or "Validation failed."
        if job.get("calendar_options") is not None:
            session["calendar_options"] = job["calendar_options"]
        _clear_cached_result()
        session["report_id"] = None
    else:
        session["message"] = "Validation is still running."

    if session.get("active_job_id") == job_id:
        session.pop("active_job_id", None)
    return redirect(url_for("index"))


@app.get("/download-report")
def download_report():
    report_id = session.get("report_id")
    if not report_id or report_id not in REPORT_CACHE:
        return redirect(url_for("index"))

    report_bytes = REPORT_CACHE[report_id]
    report_path = Path("/tmp") / "optibus_calendar_validation_report.pdf"
    report_path.write_bytes(report_bytes)
    return send_file(
        report_path,
        as_attachment=True,
        download_name="optibus_calendar_validation_report.pdf",
        mimetype="application/pdf",
    )


def _clear_cached_result() -> None:
    result_id = session.pop("result_id", None)
    if result_id:
        RESULT_CACHE.pop(result_id, None)


def _run_validation_job(job_id: str, form: dict, csv_bytes: bytes) -> None:
    try:
        _update_job(job_id, "running", 5, "Connecting to Optibus and loading calendars.")
        client = build_client(form)
        calendars = fetch_calendar_options(client)
        calendar_lookup = {item["id"]: item["label"] for item in calendars}
        JOB_CACHE[job_id]["calendar_options"] = calendars

        _update_job(job_id, "running", 18, "Reading and validating the CSV file.")
        csv_entries = parse_csv_upload(
            csv_bytes,
            allowed_statuses=form["selected_csv_statuses"],
        )
        csv_min_date = min(entry.start_date for entry in csv_entries)
        csv_max_date = max(entry.end_date for entry in csv_entries)
        start_date = date.fromisoformat(form["start_date"])
        end_date = date.fromisoformat(form["end_date"])
        if end_date < start_date:
            raise ValueError("The end date must be on or after the start date.")
        if start_date < csv_min_date or end_date > csv_max_date:
            raise ValueError(
                f"Selected date range must stay within the CSV window {csv_min_date} to {csv_max_date}."
            )

        _update_job(job_id, "running", 32, "Fetching calendar services for the selected dates.")
        raw_api_services = client.get_calendar_services(
            start_date=start_date,
            end_date=end_date,
            calendar_ids=form["selected_calendar_ids"],
        )

        _update_job(job_id, "running", 52, "Resolving schedule family metadata for CSV URLs.")
        csv_entries = client.enrich_csv_entries(csv_entries)

        _update_job(job_id, "running", 68, "Parsing API schedules and resolving schedule families.")
        api_entries = client.parse_calendar_services(raw_api_services, calendar_lookup)
        api_entries = client.enrich_api_entries(api_entries)

        _update_job(job_id, "running", 84, "Comparing CSV schedules with Optibus calendar schedules.")
        validation_result = validate_schedule_urls(
            csv_entries=csv_entries,
            api_entries=api_entries,
            start_date=start_date,
            end_date=end_date,
            selected_calendar_ids=form["selected_calendar_ids"],
            selected_csv_statuses=form["selected_csv_statuses"],
            match_mode=form["match_mode"],
        )

        _update_job(job_id, "running", 95, "Building the human-readable validation report.")
        report_pdf = build_pdf_report(validation_result)
        report_id = secrets.token_urlsafe(12)
        result_id = secrets.token_urlsafe(12)
        REPORT_CACHE[report_id] = report_pdf
        RESULT_CACHE[result_id] = serialize_result(validation_result)

        JOB_CACHE[job_id].update(
            {
                "status": "completed",
                "progress": 100,
                "message": "Validation completed successfully.",
                "report_id": report_id,
                "result_id": result_id,
            }
        )
    except (ValueError, CsvParseError, OptibusApiError) as exc:
        JOB_CACHE[job_id].update(
            {
                "status": "failed",
                "progress": 100,
                "message": "Validation failed.",
                "error": str(exc),
            }
        )


def _update_job(job_id: str, status: str, progress: int, message: str) -> None:
    job = JOB_CACHE.get(job_id)
    if not job:
        return
    job.update(
        {
            "status": status,
            "progress": progress,
            "message": message,
        }
    )


def build_client(form: dict) -> OptibusClient:
    base_url = form["base_url"].strip()
    client_id = form["client_id"].strip()
    client_secret = form["client_secret"].strip()
    if not base_url or not client_id or not client_secret:
        raise ValueError("Base URL, client ID, and client secret are all required.")

    return OptibusClient(
        base_url=base_url,
        client_id=client_id,
        client_secret=client_secret,
    )


def fetch_calendar_options(client: OptibusClient) -> list[dict[str, str]]:
    calendars = client.get_calendars()
    return [
        {
            "id": str(item["id"]),
            "label": calendar_label(item),
        }
        for item in calendars
    ]


def calendar_label(item: dict) -> str:
    description = item.get("description")
    if description:
        return f"{item['name']} ({description})"
    return str(item["name"])


def extract_form_data(form) -> dict:
    current = {
        **default_form_data(),
        **(session.get("form_data") or {}),
    }
    selected_calendar_ids = form.getlist("selected_calendar_ids")
    return {
        "base_url": (form.get("base_url") or current["base_url"]).strip(),
        "client_id": (form.get("client_id") or current["client_id"]).strip(),
        "client_secret": (form.get("client_secret") or current["client_secret"]).strip(),
        "start_date": form.get("start_date") or current["start_date"],
        "end_date": form.get("end_date") or current["end_date"],
        "match_mode": form.get("match_mode") or current["match_mode"],
        "selected_calendar_ids": selected_calendar_ids or current["selected_calendar_ids"],
        "selected_csv_statuses": _parse_csv_statuses(
            form.get("csv_statuses") or current["csv_statuses"]
        ),
        "csv_statuses": form.get("csv_statuses") or current["csv_statuses"],
    }


def default_form_data() -> dict:
    today = date.today()
    next_week = today + timedelta(days=6)
    return {
        "base_url": os.getenv("OPTIBUS_BASE_URL", ""),
        "client_id": os.getenv("OPTIBUS_CLIENT_ID", ""),
        "client_secret": os.getenv("OPTIBUS_CLIENT_SECRET", ""),
        "start_date": today.isoformat(),
        "end_date": next_week.isoformat(),
        "match_mode": MATCH_MODE_SMART,
        "selected_calendar_ids": [],
        "selected_csv_statuses": ["Live", "Pending"],
        "csv_statuses": "Live, Pending",
    }


def match_mode_options() -> list[dict[str, str]]:
    return [
        {
            "value": MATCH_MODE_SMART,
            "label": "Smart schedule family match",
            "description": "Matches exact URLs first, then uses the documented Optibus schedule family from /schedule/{scheduleId}, and only falls back to project variants if needed.",
        },
        {
            "value": MATCH_MODE_EXACT,
            "label": "Exact URL only",
            "description": "Matches only the normalized full URL, after removing query strings and trailing slashes.",
        },
    ]


def serialize_result(result) -> dict:
    passed_days = sum(1 for day in result.day_results if day.status == "pass")
    warning_days = sum(1 for day in result.day_results if day.status == "warning")
    failed_days = sum(1 for day in result.day_results if day.status == "fail")

    day_results = []
    for day in result.day_results:
        payload = asdict(day)
        payload["validation_date"] = day.validation_date.isoformat()
        day_results.append(payload)

    return {
        "start_date": result.start_date.isoformat(),
        "end_date": result.end_date.isoformat(),
        "match_mode": result.match_mode,
        "selected_calendar_ids": result.selected_calendar_ids,
        "selected_csv_statuses": result.selected_csv_statuses,
        "ignored_api_null_url_count": result.ignored_api_null_url_count,
        "summary": {
            "days_checked": len(result.day_results),
            "passed": passed_days,
            "warnings": warning_days,
            "failed": failed_days,
        },
        "day_results": day_results,
    }


def _parse_csv_statuses(raw_value: str | list[str]) -> list[str]:
    if isinstance(raw_value, list):
        values = raw_value
    else:
        values = [part.strip() for part in str(raw_value).split(",")]
    statuses = [value for value in values if value]
    return statuses or ["Live", "Pending"]


if __name__ == "__main__":
    port = int(os.getenv("LOCAL_WEB_APP_PORT", "8502"))
    app.run(host="127.0.0.1", port=port, debug=True)
