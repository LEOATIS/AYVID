"""Expected-path forecast bands and anomaly-triggered alerts for the research workspace.

* :mod:`.bands`   — ``expected_path(ticker, horizon_days)`` → quantile bands per future
  trading day, from TimesFM 2.5 (optional extra), BigQuery ``AI.FORECAST`` (optional),
  or a dependency-free EWMA baseline.
* :mod:`.anomaly` — did the realized close leave yesterday's band? Volume spikes, and
  whether the exposed companies moved with it.
* :mod:`.alerts`  — the daily engine over saved theses and watchlists, idempotent per
  workspace / instrument / day / kind, stored in ``forecast_alerts``.
* :mod:`.run_daily` — ``python -m backend.services.forecast.run_daily`` for a scheduler.

Nothing here can place an order; it only reads prices and writes alert rows.
"""
