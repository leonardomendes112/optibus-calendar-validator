# Optibus Calendar Validator

Streamlit app to compare schedule URLs from a Service Change Log CSV against the Optibus Calendar API for a selected date range.

## What it does

- Uploads a CSV like `Service Change Log.csv`
- Expands each row from `Start` to `End` dates
- Fetches schedules from `GET /api/v2/calendar/services`
- Compares CSV schedule URLs against Optibus calendar URLs for each day
- Produces a human-readable PDF report with:
  - overall match percentage and daily match percentages
  - counts from CSV and API
  - matched schedules
  - schedules only in CSV
  - schedules only in API
  - skipped API items where the URL is `null`
  - a final table showing the names and statuses of schedules missing from the Calendar API
  - sense checks for calendar weekday mismatches and duplicate CSV project entries

## Important matching note

The sample API responses showed that Optibus can return different schedule URLs for different service-day variants inside the same project. Because of that, the app supports two modes:

- `Smart schedule family match`:
  exact URL match first, then fetches `GET /schedule/{scheduleId}` to compare by the documented `scheduleSet.optibusId` family identifier, and only then falls back to a same-project match when family metadata is unavailable on one side
- `Exact URL only`:
  strips query strings and trailing `/`, then compares the full normalized URL

Use `Exact URL only` when the URL itself is the strict source of truth.

## Expected CSV columns

- `Start`
- `End`
- `Optibus Link`

The sample file also includes `Route`, `Depot`, and `Project Reference`; these are parsed when available.

By default the validator includes `Live` and `Pending` CSV rows, but you can choose other statuses in the UI or with repeated `--include-status` flags in the CLI.

## Local setup

1. Install dependencies:

```bash
python3 -m pip install -r requirements.txt
```

2. Optionally set credentials as environment variables:

```bash
export OPTIBUS_BASE_URL="https://your-tenant.optibus.co"
export OPTIBUS_CLIENT_ID="your-client-id"
export OPTIBUS_CLIENT_SECRET="your-client-secret"
```

3. Run the Streamlit app locally:

```bash
streamlit run streamlit_app.py
```

4. Or run the local browser UI:

```bash
python3 local_web_app.py
```

Then open [http://127.0.0.1:8502](http://127.0.0.1:8502).

## Local CLI validation

If you want to validate without launching Streamlit, use the local CLI runner:

```bash
python3 local_validator.py \
  --csv "/path/to/Service Change Log.csv" \
  --start-date 2025-06-21 \
  --end-date 2025-06-27 \
  --include-status Live \
  --include-status Pending \
  --base-url "https://your-tenant.optibus.co" \
  --client-id "your-client-id" \
  --client-secret "your-client-secret" \
  --report-output report.pdf
```

To inspect available calendars first:

```bash
python3 local_validator.py \
  --csv "/path/to/Service Change Log.csv" \
  --start-date 2025-06-21 \
  --end-date 2025-06-27 \
  --show-calendars
```

You can also filter calendars by repeating `--calendar-id`.

## Local browser UI

The local browser UI uses Flask and the same validator engine as the Streamlit app. It is useful when you want a local preview of the upload flow, metrics, date filters, calendar picker, and daily detail panels before deploying to Streamlit.

## Streamlit deployment

For Streamlit Community Cloud, set these secrets:

- `OPTIBUS_BASE_URL`
- `OPTIBUS_CLIENT_ID`
- `OPTIBUS_CLIENT_SECRET`

The app reads from `st.secrets` first and environment variables second.

## Tests

Run the tests with:

```bash
python3 -m pytest
```
