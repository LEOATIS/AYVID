"""Daily entry point for a scheduler (cron, Cloud Scheduler → Cloud Run job, systemd timer).

    python -m backend.services.forecast.run_daily [--as-of YYYY-MM-DD] [--backend auto]
                                                  [--no-refresh] [--no-notify] [--db PATH]

Tops up prices for every followed listing (when ``RESEARCH_LIVE_PRICES`` is on and
``--no-refresh`` is not given), runs the alert engine, and prints a JSON summary on
stdout. Exit code 0 on success (alerts or not), 1 on a fatal error. Safe to re-run:
alerts are idempotent per workspace / instrument / day / kind.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from backend.services.forecast.alerts import load_targets, run_alerts, webhook_from_env
from backend.services.forecast.bands import BACKEND_NAMES
from backend.services.research_store import ResearchStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.services.forecast.run_daily",
                                     description="Check followed listings against their forecast bands.")
    parser.add_argument("--as-of", help="check the latest bar on or before this date (default: latest bar)")
    parser.add_argument("--backend", choices=BACKEND_NAMES, default=None,
                        help="forecast backend (default: AYVID_FORECAST_BACKEND or auto)")
    parser.add_argument("--no-refresh", action="store_true", help="do not top up prices first")
    parser.add_argument("--no-notify", action="store_true", help="store alerts but skip in-app notifications")
    parser.add_argument("--no-webhook", action="store_true", help="ignore ALERT_WEBHOOK_URL")
    parser.add_argument("--db", help="research SQLite path (default: RESEARCH_DB_PATH)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    try:
        if args.db:
            store = ResearchStore(Path(args.db))
        else:
            from backend.services.forecast.data import open_store

            store = open_store()
        if not args.no_refresh:
            _refresh(store)
        summary = run_alerts(
            store, as_of=args.as_of, backend=args.backend,
            webhook=None if args.no_webhook else webhook_from_env(), notify=not args.no_notify,
        )
    except Exception as exc:
        logging.getLogger("ayvid.forecast.run_daily").exception("daily forecast run failed: %s", exc)
        return 1
    print(json.dumps(summary.to_dict(), indent=2, default=str))
    return 0


def _refresh(store: ResearchStore) -> None:
    from shared.config import settings

    if not settings.RESEARCH_LIVE_PRICES:
        return
    from backend.services.forecast.data import default_exposures
    from backend.services.research_prices import refresh_prices

    wanted = set(load_targets(store).follows)
    for iid in list(wanted):  # exposed peers too, so propagation sees today's bar
        try:
            wanted |= {p["instrument_id"] for p in default_exposures(store, store.get_instrument(iid))
                       if p.get("instrument_id")}
        except Exception as exc:
            logging.getLogger("ayvid.forecast.run_daily").warning("exposures for %s: %s", iid, exc)
    refresh_prices(store, [i for i in store.list_instruments() if i["instrument_id"] in wanted])


if __name__ == "__main__":
    sys.exit(main())
