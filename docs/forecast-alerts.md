# Forecast bands and anomaly alerts

AYVID draws an expected path for every listing a workspace follows and tells the user
when a close leaves it. The code lives in `backend/services/forecast/`; nothing in it
can place an order.

## What it does

1. **Bands** (`bands.expected_path(ticker, horizon_days=20, as_of=None)`): for each of
   the next trading days, the 5th / 25th / 50th / 75th / 95th percentile of the close,
   using only bars on or before `as_of`. Each point also carries the cumulative log
   return from the last close. Metadata: backend, model name and version, context
   length, `as_of`, notes (e.g. "timesfm failed; baseline used").
2. **Anomalies** (`anomaly.py`): the close on day *t* is scored against a one-step band
   drawn from bars up to *t − 1*.
   * `OUTSIDE_BAND`: below p05 or above p95. Severity is a z-score in log space
     (p05 / p95 sit at 1.645), so 3 means "three band-sigmas from the median".
   * `VOLUME_SPIKE`: at least 3× the 20-session median volume and at least 3 robust
     (MAD) sigmas above it.
   * Shock propagation: when a followed listing breaches, its exposed companies
     (`live_case.exposure_for`: research-graph edges, then the curated exposure map)
     are checked for the same day: `BREACHED`, `INSIDE` or `NO_DATA`, with direction.
3. **Alerts** (`alerts.run_alerts`): for every instrument in a saved thesis (its
   instruments and the instruments its break conditions watch) or on a watchlist, in
   every workspace, run the check once and write one row per
   workspace / instrument / day / kind to `forecast_alerts`. Each row links the
   workspace's theses and lists the break conditions on the moved listing or a
   breached peer, with `pressure` = `TOWARD_BREAK`, `AWAY_FROM_BREAK` or `REVIEW`.
   New alerts at or above `AYVID_ALERT_NOTIFY_MIN_SEVERITY` also land in the existing
   in-app notifications (`kind = FORECAST_ALERT`) and, if configured, a webhook.

Re-running a day is a no-op: the alert id is a hash of
(workspace, instrument, day, kind) and the insert is `INSERT OR IGNORE`, so no second
notification or webhook fires.

## API (read-only, research auth conventions)

Both routes use the research router's API-key dependency, store, and
`X-Workspace-ID` / `X-User-ID` scoping.

* `GET /api/v1/research/forecast/{ticker}?horizon_days=20&as_of=YYYY-MM-DD`:
  `ticker` is an instrument id (`US:NASDAQ:NVDA`) or an unambiguous symbol. Returns
  422 for too little history or an ambiguous symbol, and 404 for an unknown one.
* `GET /api/v1/research/alerts?since=YYYY-MM-DD&limit=200`: the caller's workspace
  only. `since` defaults to 30 days ago.

## Backends

`AYVID_FORECAST_BACKEND` = `auto` (default) | `timesfm` | `bigquery` | `baseline`.
`auto` tries TimesFM, then BigQuery, then the baseline. A backend that is missing or
fails at run time falls back to the baseline, and the band's `notes` say so.

| Backend | What | Needs |
|---|---|---|
| `baseline` | Zero drift; EWMA (λ = 0.94) daily vol of log returns over the last 250 closes; Gaussian quantiles widening with √h. Pure Python. | nothing |
| `timesfm` | TimesFM 2.5, `google/timesfm-2.5-200m-pytorch` (Apache-2.0), loaded once per process on first use, CPU. Decile head → p25/p75 interpolated and p05/p95 extrapolated in log/z space. | `pip install -e ".[forecast]"` |
| `bigquery` | BigQuery `AI.FORECAST` with 90% and 50% prediction intervals → p05/p95 and p25/p75. | `pip install -e ".[forecast-bigquery]"`, `AYVID_FORECAST_BQ_PROJECT`, ADC credentials |

### Enabling TimesFM 2.5

```bash
pip install -e ".[forecast]"           # timesfm[torch]; pulls in torch (CPU wheels are fine)
# If the PyPI release predates the 2.5 API (no timesfm.TimesFM_2p5_200M_torch), install from source:
#   pip install "timesfm[torch] @ git+https://github.com/google-research/timesfm.git"
export AYVID_FORECAST_BACKEND=timesfm  # or leave "auto"
```

The first forecast downloads the 200M-parameter checkpoint from Hugging Face. torch
makes the image much larger, so budget extra disk and memory (start at 4 GiB for a
job). Tuning: `AYVID_TIMESFM_MAX_CONTEXT` (default
1024), `AYVID_TIMESFM_MAX_HORIZON` (256), and `AYVID_TIMESFM_TORCH_COMPILE=1` (slower
start, faster batches). If loading fails once, the process stops retrying and uses the
baseline.

**TimesFM 3.0 is not used.** Its weights are non-commercial. The commercial route is
BigQuery: set `AYVID_FORECAST_BACKEND=bigquery` and `AYVID_FORECAST_BQ_MODEL` to the
model name BigQuery documents (validated as `TimesFM <version>`; unset uses
BigQuery's default). Optional: `AYVID_FORECAST_BQ_LOCATION`,
`AYVID_FORECAST_BQ_MAX_CONTEXT` (1024). Trading days are re-indexed onto consecutive
days before the query, so weekends never look like gaps.

## Running it daily

```bash
python -m backend.services.forecast.run_daily            # top up prices, check, alert
python -m backend.services.forecast.run_daily --as-of 2026-11-23 --no-notify   # replay a day
```

The command prints a JSON summary: instruments, checked, skipped (stale, no bars,
too little history), anomalies, written, already present, notified, webhooks. It exits
1 only on a fatal error. Without `--as-of`, a listing whose newest bar is older than
`AYVID_ALERT_MAX_AGE_DAYS` (default 5) is skipped as stale, so a frozen snapshot
never produces "today" alerts.

**Run it where the research database lives.** The research store is SQLite
(`RESEARCH_DB_PATH`, default `data_store/ayvid_research.db`), and today it sits on
the API container's own disk, which is ephemeral on Cloud Run. A job with its own
disk would write alerts that the API never reads. Pick one:

* **Same host as the API**, when the API runs on a machine with a persistent
  `data_store/` (for example a VM with the bind mount `infra/compute.tf` uses for the
  execution stack): a cron or systemd timer after the US close, such as
  `30 22 * * 1-5 docker exec <api-container> python -m backend.services.forecast.run_daily`.
  22:30 UTC is after the 16:00 ET close all year.
* **A Cloud Run job + Cloud Scheduler**, only once the API's database is on a volume
  both can mount (Cloud Storage FUSE or Filestore). SQLite on GCS FUSE is not safe for
  concurrent writers, so keep a single writer. A sketch, deliberately left out of
  `infra/` (nobody applies it):

```hcl
# resource "google_cloud_run_v2_job" "forecast_alerts" {
#   name     = "ayvid-forecast-alerts"
#   location = var.region
#   template {
#     template {
#       service_account = var.service_account_email
#       max_retries     = 1
#       timeout         = "1800s"
#       containers {
#         image   = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.ayvid_docker.repository_id}/ayvid-backend:${var.image_tag}"
#         command = ["python", "-m", "backend.services.forecast.run_daily"]
#         resources { limits = { cpu = "2", memory = "4Gi" } }   # TimesFM on CPU
#         env {
#           name  = "AYVID_FORECAST_BACKEND"
#           value = "auto"
#         }
#         # + the volume_mounts that hold RESEARCH_DB_PATH, shared with the API
#       }
#     }
#   }
# }
#
# resource "google_cloud_scheduler_job" "forecast_alerts_daily" {
#   name      = "ayvid-forecast-alerts-daily"
#   region    = var.region
#   schedule  = "30 22 * * 1-5"
#   time_zone = "Etc/UTC"
#   http_target {
#     http_method = "POST"
#     uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/ayvid-forecast-alerts:run"
#     oauth_token { service_account_email = var.service_account_email }
#   }
# }
```

For exchanges outside the US, add a second schedule after their close. The run checks
each listing's own latest bar, so one run a day after the last close you care about
is enough.

## Webhook (off by default)

Set `ALERT_WEBHOOK_URL` (https only) to receive each new alert at or above the
notification threshold as `POST {"type": "ayvid.forecast_alert", "alert": {...}}`.
With `ALERT_WEBHOOK_SECRET` set, the body is signed:
`X-AYVID-Signature: sha256=<hex HMAC-SHA256 of the raw body>`. Delivery is
best-effort with a 5 s timeout and no retry; the alert is already stored either way.
`--no-webhook` turns it off for a run.

## Storage

`forecast_alerts` is created with `CREATE TABLE IF NOT EXISTS` on first use (by the
job or the alerts route). Existing databases upgrade in place, and
`research_store.MIGRATIONS` is untouched. Columns: `alert_id`, `workspace_id`,
`instrument_id`, `ticker`, `day`, `kind`, `direction`, `severity`, `realized`, `band`
(JSON: as_of, last_close, p05…p95), `detail` (JSON), `peers` (JSON), `thesis_ids`
(JSON), `touched_conditions` (JSON), `model` (JSON), `created_at`. Unique on
(workspace_id, instrument_id, day, kind).

## Known limits

* By construction, a calibrated 90% band is breached on about 1 day in 10. On NVDA's
  local history the baseline breached 14 of 147 sessions. Every breach is stored, but
  only those at or above `AYVID_ALERT_NOTIFY_MIN_SEVERITY` (default 2.0) notify or
  hit the webhook.
* Future days are weekdays; exchange holidays are not modelled. The check itself
  always compares a listing's next actual bar with the one-step band, so holidays
  don't cause false alerts.
* Bands use the close as `research_prices.merged_bars` serves it. Until split
  adjustment lands there, a split day reads as a crash.
